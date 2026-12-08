"""Safe fetching for NEO's knowledge: what may be read from the internet, and how.

Rules, all enforced here for every request the knowledge module makes:
  1. HTTPS only, certificates checked (certifi, neo/core/tls.py). No plain http, no IP-address hosts.
  2. Learning on its own (the background refresh) and answering questions read only TRUSTED sources: encyclopaedias, major
     news, science and government sites, and the finance and search APIs listed below.
  3. Any host on the malware blocklist is refused. The list is URLhaus (abuse.ch), a public feed of hosts spreading malware,
     downloaded at most once a day (data/knowledge/blocklist.txt); built-in rules (risky domain endings, lookalike and
     download-site names) apply even before it is downloaded.
  4. Redirects are checked by the same rules before they are followed.
  5. Only text is read (HTML, JSON, RSS/XML, plain text), at most 2 MB. Nothing is saved as a file, opened or run, and
     scripts on pages are never executed (pages are parsed as text, never rendered).
  6. What is sent is only the words of the question, with anything that looks personal (emails, phone numbers, long numbers)
     removed. Every connection is recorded in the privacy ledger (neo/ledger.py) by its socket hooks.
"""

from __future__ import annotations

import ipaddress
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from neo.core import tls

MAX_BYTES = 2 * 1024 * 1024
TRUSTED = (
    "wikipedia.org", "wikimedia.org", "wikidata.org", "news.google.com", "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk",
    "thehindu.com", "indianexpress.com", "hindustantimes.com", "ndtv.com", "livemint.com", "economictimes.indiatimes.com",
    "timesofindia.indiatimes.com", "theguardian.com", "nytimes.com", "techcrunch.com", "theverge.com", "arstechnica.com",
    "wired.com", "nature.com", "science.org", "sciencedaily.com", "nasa.gov", "who.int", "gov.in", "nic.in", "un.org",
    "query1.finance.yahoo.com", "query2.finance.yahoo.com", "api.duckduckgo.com", "api.open-meteo.com",
    "github.com", "api.github.com", "bing.com", "arxiv.org", "export.arxiv.org", "huggingface.co", "docs.python.org", "developer.mozilla.org", "britannica.com", "urlhaus.abuse.ch",
)
_RISKY_TLDS = (".zip", ".mov", ".top", ".xyz", ".tk", ".ml", ".ga", ".cf", ".gq", ".click", ".country", ".kim", ".work", ".rest",
               ".loan", ".download", ".racing", ".review", ".stream", ".gdn", ".bid", ".win", ".date", ".party")
_LOOKALIKE = re.compile(r"(?:paypa1|g00gle|micr0soft|faceb00k|amaz0n|app1e|-login\.|secure-?update|free-?download|crack|keygen|warez|"
                        r"\.exe(?:$|[/?])|torrent)", re.I)
_PERSONAL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|\+?\d[\d\s-]{8,}\d|\b\d{6,}\b")
URLHAUS = "https://urlhaus.abuse.ch/downloads/hostfile/"


class UnsafeSource(Exception):
    """The address breaks one of the rules above."""


class FetchError(Exception):
    """The page could not be read (offline, timeout, not text)."""


def clean_query(text: str) -> str:
    """The words of a question with anything personal removed, before it is sent anywhere."""
    return " ".join(_PERSONAL.sub(" ", text).split())[:120]


def host_of(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower().rstrip(".")


def is_trusted(host: str) -> bool:
    return any(host == t or host.endswith("." + t) for t in TRUSTED)


class Blocklist:
    """Malware hosts from URLhaus, refreshed at most daily; built-in rules only until the first download."""

    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None
        self._hosts: set[str] | None = None

    def hosts(self) -> set[str]:
        if self._hosts is None:
            self._hosts = set()
            if self.path is not None and self.path.exists():
                for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and not line.startswith("#"):
                        self._hosts.add(parts[1].lower())
        return self._hosts

    def stale(self) -> bool:
        return self.path is None or not self.path.exists() or time.time() - self.path.stat().st_mtime > 86400

    def refresh(self, fetch_text) -> int:
        """Download the list (one request to urlhaus.abuse.ch). Returns how many hosts it has."""
        if self.path is None:
            return 0
        text = fetch_text(URLHAUS)
        if "localhost" not in text[:5000] and "127.0.0.1" not in text[:5000]:
            return len(self.hosts())                  # not the hosts file we expect: keep the old list
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text, encoding="utf-8")
        self._hosts = None
        return len(self.hosts())

    def blocks(self, host: str) -> bool:
        return host in self.hosts()


def check_url(url: str, blocklist: Blocklist | None = None, trusted_only: bool = True) -> str:
    """The URL if it may be read; UnsafeSource with the reason otherwise."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise UnsafeSource("only secure (https) pages are read")
    host = host_of(url)
    if not host or "." not in host:
        raise UnsafeSource("that address has no proper host name")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UnsafeSource("addresses that are bare IP numbers are not read")
    if host.endswith(_RISKY_TLDS) and not is_trusted(host):
        raise UnsafeSource(f"{host} uses a domain ending that is common for malware")
    if _LOOKALIKE.search(host + parsed.path):
        raise UnsafeSource(f"{host} looks like a fake or download site")
    if blocklist is not None and blocklist.blocks(host):
        raise UnsafeSource(f"{host} is on the malware blocklist")
    if trusted_only and not is_trusted(host):
        raise UnsafeSource(f"{host} is not one of the trusted sources NEO learns from")
    return url


class SafeFetcher:
    def __init__(self, blocklist: Blocklist | None = None, timeout: float = 6.0, transport=None):
        self.blocklist = blocklist
        self.timeout = timeout
        self._transport = transport            # tests: url -> text, so they never reach the internet

    def text(self, url: str, trusted_only: bool = True) -> str:
        check_url(url, self.blocklist, trusted_only)
        if self._transport is not None:
            return self._transport(url)
        from neo.web.policy import safe_opener          # every redirect checked first; never connects to a private address
        opener = safe_opener(context=tls.context(), check=lambda new: check_url(new, self.blocklist, trusted_only))
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (NEO local assistant)",
                                                       "Accept": "text/html,application/json,application/rss+xml,text/xml;q=0.9,*/*;q=0.1"})
        try:
            with opener.open(request, timeout=self.timeout) as response:
                kind = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if kind and not (kind.startswith("text/") or kind in ("application/json", "application/rss+xml", "application/xml",
                                                                       "application/atom+xml", "application/octet-stream")):
                    raise FetchError(f"that address sends {kind}, not text, so it is not read")
                data = response.read(MAX_BYTES + 1)
        except (UnsafeSource, FetchError):
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FetchError(f"couldn't reach {host_of(url)}") from exc
        return data[:MAX_BYTES].decode("utf-8", errors="ignore")

    def json(self, url: str, trusted_only: bool = True) -> dict:
        try:
            return json.loads(self.text(url, trusted_only))
        except ValueError as exc:
            raise FetchError("the answer was not readable") from exc
