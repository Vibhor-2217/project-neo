"""Web search and plain page fetching (no browser needed), both polite: robots.txt, rate limits, public addresses only.

Search uses DuckDuckGo's light HTML page; if it answers with its robot check instead of results, or is unreachable, the search says so
instead of pretending. Fetching a page here reads its text only; no scripts run.
"""

import re
import urllib.parse
import urllib.request
from typing import Callable

from neo.web.extract import read_html
from neo.web.policy import USER_AGENT, PrivateAddressError, RateLimiter, RobotsCache, WebError, check_url, domain_of, safe_opener

SEARCH_URL = "https://html.duckduckgo.com/html/?q="
MAX_PAGE_BYTES = 600_000


def parse_results(html: str, limit: int = 8) -> list[tuple[str, str, str]]:
    """[(title, address, snippet)] from DuckDuckGo's HTML result page."""
    results = []
    blocks = re.split(r'<div class="(?:result results_links|links_main)[^"]*"', html)
    for block in blocks[1:] if len(blocks) > 1 else [html]:
        link = re.search(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        href = link.group(1)
        if "uddg=" in href:                                         # DuckDuckGo wraps the real address
            href = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlsplit(href.replace("&amp;", "&")).query).get("uddg", [""])[0])
        elif href.startswith("//"):
            href = "https:" + href
        if not href.startswith("http"):
            continue
        snippet = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
        clean = lambda s: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", s or "")).replace("&amp;", "&").replace("&#x27;", "'").strip()
        results.append((clean(link.group(2)), href, clean(snippet.group(1) if snippet else "")))
        if len(results) >= limit:
            break
    return results


class WebFetcher:
    def __init__(self, rate: RateLimiter | None = None, robots: RobotsCache | None = None, opener: Callable | None = None,
                 allow_local: bool = False, audit=None):
        self.rate, self.robots, self.allow_local, self.audit = rate or RateLimiter(), robots or RobotsCache(allow_local=allow_local), allow_local, audit
        self.opener = opener or self._open

    def _open(self, request: urllib.request.Request) -> tuple[str, bytes, str]:
        with safe_opener(self.allow_local).open(request, timeout=15) as response:
            return response.geturl(), response.read(MAX_PAGE_BYTES), response.headers.get("Content-Type", "")

    def _get(self, url: str, check_robots: bool = True) -> tuple[str, bytes, str]:
        url = check_url(url, self.allow_local)
        if check_robots and not self.robots.allowed(url):
            raise WebError(f"{domain_of(url)} asks robots not to read that page, so I won't")
        self.rate.wait(domain_of(url))
        if self.audit:
            self.audit.record("web_fetch", url=url)
        try:
            final, body, kind = self.opener(urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*;q=0.5"}))
        except PrivateAddressError as exc:
            raise WebError(str(exc)) from exc
        except OSError as exc:
            if isinstance(getattr(exc, "reason", None), PrivateAddressError):       # urllib wraps it in URLError
                raise WebError(str(exc.reason)) from exc
            raise WebError(f"I couldn't reach {domain_of(url)} ({str(exc)[:80]})") from exc
        check_url(final, self.allow_local)                          # a redirect must not lead somewhere forbidden
        return final, body, kind

    def fetch(self, url: str) -> tuple[str, str]:
        """(title, readable text) of a page."""
        final, body, kind = self._get(url)
        if "html" not in kind.lower() and "text" not in kind.lower():
            raise WebError(f"that is not a web page I can read ({kind or 'unknown type'})")
        info = read_html(body.decode("utf-8", errors="replace"))
        return info["title"], info["text"]

    def search(self, query: str) -> list[tuple[str, str, str]]:
        query = re.sub(r"\s+", " ", query).strip()[:200]
        if not query:
            raise WebError("what should I search for?")
        final, body, _ = self._get(SEARCH_URL + urllib.parse.quote_plus(query))
        results = parse_results(body.decode("utf-8", errors="replace"))
        if not results:
            raise WebError("the search site did not give me results (it may be asking for a robot check). Try again later")
        return results
