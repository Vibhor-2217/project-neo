"""Which addresses NEO may visit, how often, whether the site allows robots, and when a page needs a human."""

import http.client
import ipaddress
import re
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass
from typing import Callable

USER_AGENT = "NEO-assistant/1.0 (personal assistant; respects robots.txt)"
MIN_GAP_S = 2.0                    # at least this long between two requests to the same site
MAX_PER_MINUTE = 30                # and at most this many requests overall per minute


class WebError(Exception):
    """A web action was refused or failed. The message says why in plain words."""


# ---- addresses --------------------------------------------------------------------------------------------------------------------

def _is_private_host(host: str) -> bool:
    host = host.strip("[]").lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal", ".lan", ".home", ".localhost")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified


def check_url(url: str, allow_local: bool = False, resolve: Callable[[str], list[str]] | None = None) -> str:
    """Return the cleaned address, or raise WebError. `allow_local` exists only so tests can use a server on this computer."""
    url = url.strip()
    bare_scheme = re.match(r"^([a-z][a-z0-9+.-]*):(?!//|\d)", url, re.I)          # javascript:..., data:..., about:blank, mailto:...
    if bare_scheme:
        raise WebError(f"I only open web addresses (http or https), not {bare_scheme.group(1).lower()}:")
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "https://" + url
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https"):
        raise WebError(f"I only open web addresses (http or https), not {parts.scheme}:")
    if not parts.hostname:
        raise WebError("that is not a web address")
    if parts.username or parts.password:
        raise WebError("I won't open an address that has a password in it")
    if not allow_local:
        if _is_private_host(parts.hostname):
            raise WebError("I won't open addresses on this computer or on your home network")
        try:
            addresses = resolve(parts.hostname) if resolve else [info[4][0] for info in socket.getaddrinfo(parts.hostname, None)]
        except OSError:
            addresses = []                                      # an unknown name just fails later, with the browser's own message
        if any(_is_private_host(a) for a in addresses):
            raise WebError("that name points at this computer or your home network, so I won't open it")
    return urllib.parse.urlunsplit(parts)


def domain_of(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")


# ---- connections that cannot be steered to this computer or the home network ---------------------------------------------------------
# check_url() looks a name up before a request, but the connection looks it up again (a rebinding DNS server can answer differently)
# and urllib follows redirects by itself. So the address actually connected to is checked before anything is sent, and every redirect
# is checked before it is followed.

class PrivateAddressError(OSError):
    """The connection reached (or a redirect pointed at) this computer or the home network."""


def _guard_peer(sock) -> None:
    peer = sock.getpeername()[0]
    if _is_private_host(peer.split("%", 1)[0]):
        sock.close()
        raise PrivateAddressError("that address leads to this computer or your home network, so I won't open it")


class _GuardedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _guard_peer(self.sock)                   # for HTTPS this runs before the TLS handshake: nothing reaches a private address


class _GuardedHTTPSConnection(http.client.HTTPSConnection, _GuardedHTTPConnection):
    pass


class _GuardedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_GuardedHTTPConnection, req)


class _GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_GuardedHTTPSConnection, req, context=self._context)


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_local: bool, check: Callable[[str], object] | None = None):
        self.allow_local, self.check = allow_local, check

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            check_url(newurl, self.allow_local)
        except WebError as exc:
            raise PrivateAddressError(str(exc)) from exc
        if self.check is not None:
            self.check(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def safe_opener(allow_local: bool = False, context: ssl.SSLContext | None = None,
                check: Callable[[str], object] | None = None) -> urllib.request.OpenerDirector:
    """An opener that checks every redirect first and refuses to talk to a private address. `check`: an extra rule per redirect."""
    handlers = [_CheckedRedirect(allow_local, check)]
    if not allow_local:
        handlers += [_GuardedHTTPHandler(), _GuardedHTTPSHandler(context=context)]
    elif context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


# ---- how fast ---------------------------------------------------------------------------------------------------------------------

class RateLimiter:
    def __init__(self, min_gap: float = MIN_GAP_S, per_minute: int = MAX_PER_MINUTE, clock=time.monotonic, sleep=time.sleep):
        self.min_gap, self.per_minute, self.clock, self.sleep = min_gap, per_minute, clock, sleep
        self._last: dict[str, float] = {}
        self._recent: list[float] = []
        self._lock = threading.Lock()

    def wait(self, domain: str) -> float:
        """Block until a request to `domain` is polite. Returns how long it waited."""
        with self._lock:
            now = self.clock()
            self._recent = [t for t in self._recent if now - t < 60]
            wait = max(0.0, self._last.get(domain, -1e9) + self.min_gap - now)
            if len(self._recent) >= self.per_minute:
                wait = max(wait, 60 - (now - self._recent[0]))
            if wait > 0:
                self.sleep(wait)
            now = self.clock()
            self._last[domain] = now
            self._recent.append(now)
            return wait


# ---- robots.txt -------------------------------------------------------------------------------------------------------------------

def _fetch_robots(origin: str, allow_local: bool = False) -> str | None:
    request = urllib.request.Request(origin + "/robots.txt", headers={"User-Agent": USER_AGENT})
    try:
        with safe_opener(allow_local).open(request, timeout=8) as response:
            return response.read(200_000).decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        return "" if exc.code in (401, 403, 404, 410) else None        # no robots file: everything allowed (the usual convention)
    except OSError:
        return None


class RobotsCache:
    def __init__(self, fetch: Callable[[str], str | None] | None = None, allow_local: bool = False):
        self.fetch = fetch or (lambda origin: _fetch_robots(origin, allow_local))
        self._parsers: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    def allowed(self, url: str) -> bool:
        parts = urllib.parse.urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._parsers:
            text = self.fetch(origin)
            if text is None:
                self._parsers[origin] = None                     # could not read it: be careful and allow only the front page
            else:
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(text.splitlines())
                self._parsers[origin] = parser
        parser = self._parsers[origin]
        if parser is None:
            return parts.path in ("", "/")
        return parser.can_fetch(USER_AGENT, url) and parser.can_fetch("*", url)


# ---- pages that need a person ---------------------------------------------------------------------------------------------------------

@dataclass
class PageFacts:
    url: str
    title: str = ""
    text: str = ""
    has_password_field: bool = False
    iframe_sources: tuple = ()
    input_names: tuple = ()


_CAPTCHA = re.compile(r"recaptcha|hcaptcha|turnstile|captcha|arkoselabs|funcaptcha|geetest", re.I)
_OAUTH_URL = re.compile(r"accounts\.google\.com/(?:o/oauth2|signin|v3/signin)|login\.microsoftonline\.com|/oauth2?/authorize|/oauth/consent|appleid\.apple\.com/auth|github\.com/login/oauth|/consent\b", re.I)
_LOGIN_URL = re.compile(r"/(?:log-?in|sign-?in|sso|auth|account/login|session/new|users/sign_in)\b", re.I)
_MFA_TEXT = re.compile(r"verification code|one-time (?:password|code)|enter the (?:6|six)-digit|two-step|2-step|two-factor|authenticator app|we sent (?:you )?a (?:code|text)|\botp\b", re.I)
_CONSENT_TEXT = re.compile(r"wants to access your|allow .{0,40} to access|grant (?:access|permission)|authorize .{0,40} to|permissions? requested", re.I)


def needs_human(page: PageFacts) -> str | None:
    """Why this page must be handled by you, or None. Checked after every navigation and before every click or fill."""
    blob = " ".join([page.url, page.title, page.text[:3000], " ".join(page.iframe_sources), " ".join(page.input_names)])
    if _CAPTCHA.search(blob):
        return "a CAPTCHA"
    if _OAUTH_URL.search(page.url) or _CONSENT_TEXT.search(page.text[:3000]):
        return "an 'allow access' page"
    if _MFA_TEXT.search(page.text[:3000]) and re.search(r"code|otp", " ".join(page.input_names), re.I):
        return "a verification code"
    if page.has_password_field or (_LOGIN_URL.search(page.url) and re.search(r"sign in|log in|login|password", page.title + page.text[:800], re.I)):
        return "a sign-in page"
    return None
