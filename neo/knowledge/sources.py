"""Where fresh knowledge comes from. Each function makes one or two requests through SafeFetcher (trusted, checked, logged)."""

from __future__ import annotations

import html
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

from neo.knowledge.safe_web import SafeFetcher, clean_query


@dataclass
class Fact:
    topic: str
    text: str
    source: str
    url: str = ""
    published: str = ""        # ISO date of the article, when known


def recent_topic_news(facts: list[Fact], topic: str, today: date) -> list[Fact]:
    """For a named news request, require a recent date and the requested words in provider material."""
    terms = set(re.findall(r"\w+", topic.casefold())) - {"the", "of", "a", "an", "and", "in", "on"}
    earliest = (today - timedelta(days=7)).isoformat()
    return [fact for fact in facts if earliest <= fact.published <= today.isoformat()
            and terms <= set(re.findall(r"\w+", fact.text.casefold()))]


def wikipedia(fetcher: SafeFetcher, query: str) -> list[Fact]:
    """The summary of the best-matching Wikipedia article."""
    q = clean_query(query)
    if not q:
        return []
    found = fetcher.json("https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=1&srsearch="
                         + urllib.parse.quote(q))
    hits = found.get("query", {}).get("search", [])
    if not hits:
        return []
    title = hits[0]["title"]
    page = fetcher.json("https://en.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title.replace(" ", "_")))
    extract = " ".join(str(page.get("extract") or "").split())
    if not extract:
        return []
    return [Fact(f"{title} | {q}", extract[:1200], "Wikipedia", f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}")]


def news(fetcher: SafeFetcher, query: str = "", limit: int = 5, *, world: bool = False) -> list[Fact]:
    """Recent headlines from Google News (India edition), about `query` or the top stories."""
    q = clean_query(query)
    url = ("https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q=" + urllib.parse.quote(q + " when:7d")
           if q else "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en")
    if world:
        url = "https://news.google.com/rss/headlines/section/topic/WORLD?hl=en-IN&gl=IN&ceid=IN:en"
    root = ET.fromstring(fetcher.text(url))
    facts = []
    for item in root.iter("item"):
        title = html.unescape(item.findtext("title") or "").strip()
        source = (item.findtext("source") or "").strip()
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3]
        when = item.findtext("pubDate") or ""
        try:
            published = parsedate_to_datetime(when).date().isoformat()
        except (TypeError, ValueError):
            published = ""
        if title:
            facts.append(Fact(q or "top news", title, source or "Google News", (item.findtext("link") or "").strip(), published))
        if len(facts) >= limit:
            break
    return facts


def _strip_html(text: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def _publisher_link(link: str) -> str:
    """Bing wraps the publisher's address in its click-tracking link: the real one is in url=."""
    found = re.search(r"[?&]url=([^&]+)", link or "")
    real = urllib.parse.unquote(found.group(1)) if found else (link or "")
    return real if real.startswith("https://") else ""


def bing_news(fetcher: SafeFetcher, query: str = "", limit: int = 6) -> list[Fact]:
    """Recent stories with a one-line summary each (Bing News RSS): headline, what it says, the outlet and its address."""
    q = clean_query(query)
    url = "https://www.bing.com/news/search?format=rss&mkt=en-IN&q=" + urllib.parse.quote(q or "top stories")
    root = ET.fromstring(fetcher.text(url))
    facts = []
    for item in root.iter("item"):
        title = _strip_html(item.findtext("title") or "")
        summary = _strip_html(item.findtext("description") or "")
        if not title:
            continue
        link = _publisher_link(item.findtext("link") or "")
        source = urllib.parse.urlparse(link).hostname or "Bing News"
        source = re.sub(r"^www\.", "", source)
        when = item.findtext("pubDate") or ""
        try:
            published = parsedate_to_datetime(when).date().isoformat()
        except (TypeError, ValueError):
            published = ""
        text = title + (". " + summary if summary and summary[:40] not in title else "")
        facts.append(Fact(q or "top news", text[:600], source, link, published))
        if len(facts) >= limit:
            break
    return facts


def article_text(fetcher: SafeFetcher, url: str, limit: int = 6000) -> str:
    """The readable paragraphs of a news article (any site that passes the safety rules: https, no malware list, text only)."""
    if not url:
        return ""
    page = fetcher.text(url, trusted_only=False)
    page = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header|form|aside)[^>]*>.*?</\1>", " ", page)
    paragraphs = [_strip_html(p) for p in re.findall(r"(?is)<p[^>]*>(.*?)</p>", page)]
    paragraphs = [p for p in paragraphs if len(p) > 60 and not re.search(r"cookie|subscribe|sign up|newsletter|advertis|javascript", p, re.I)]
    return "\n".join(paragraphs)[:limit]


def arxiv(fetcher: SafeFetcher, query: str, limit: int = 5) -> list[Fact]:
    """The newest research papers on a topic (arXiv API): title and the first lines of the abstract."""
    q = clean_query(query)
    url = ("https://export.arxiv.org/api/query?sortBy=submittedDate&sortOrder=descending&max_results=" + str(limit)
           + "&search_query=" + urllib.parse.quote(f'all:"{q}"'))
    root = ET.fromstring(fetcher.text(url))
    ns = {"a": "http://www.w3.org/2005/Atom"}
    facts = []
    for entry in root.findall("a:entry", ns):
        title = " ".join((entry.findtext("a:title", "", ns) or "").split())
        abstract = " ".join((entry.findtext("a:summary", "", ns) or "").split())
        link = (entry.findtext("a:id", "", ns) or "").replace("http://", "https://")
        published = (entry.findtext("a:published", "", ns) or "")[:10]
        if title:
            facts.append(Fact(q, f"New research: {title}. {abstract[:350]}", "arXiv", link, published))
    return facts


@dataclass
class Quote:
    symbol: str
    name: str
    price: float
    previous: float
    currency: str
    exchange: str
    at: str

    @property
    def change(self) -> float:
        return self.price - self.previous

    @property
    def percent(self) -> float:
        return (self.change / self.previous * 100) if self.previous else 0.0

    def sentence(self) -> str:
        way = "up" if self.change > 0 else "down" if self.change < 0 else "flat"
        move = f"{way} {abs(self.percent):.2f} percent" if way != "flat" else "unchanged"
        return (f"{self.name} ({self.symbol}) is at {self.price:,.2f} {self.currency}, {move} from the previous close of "
                f"{self.previous:,.2f}, on {self.exchange} as of {self.at}.")


_KNOWN_SYMBOLS = {"nvidia": "NVDA", "apple": "AAPL", "microsoft": "MSFT", "google": "GOOGL", "alphabet": "GOOGL", "amazon": "AMZN",
                  "tesla": "TSLA", "meta": "META", "facebook": "META", "netflix": "NFLX", "amd": "AMD", "intel": "INTC",
                  "reliance": "RELIANCE.NS", "tcs": "TCS.NS", "infosys": "INFY.NS", "hdfc bank": "HDFCBANK.NS", "wipro": "WIPRO.NS",
                  "sensex": "^BSESN", "nifty": "^NSEI", "nifty 50": "^NSEI", "bitcoin": "BTC-USD", "ethereum": "ETH-USD",
                  "s&p 500": "^GSPC", "nasdaq": "^IXIC", "dow jones": "^DJI", "gold": "GC=F", "amdocs": "DOX"}


def stock_quote(fetcher: SafeFetcher, name: str) -> Quote:
    """The latest price for a company, index or coin, by name or ticker (Yahoo Finance)."""
    key = " ".join(name.lower().replace("'s", "").split())
    key = re.sub(r"\b(?:stocks?|shares?|share price|price|corporation|corp|inc|ltd|limited)\b", " ", key).strip()
    symbol = _KNOWN_SYMBOLS.get(key)
    if symbol is None:
        found = fetcher.json("https://query1.finance.yahoo.com/v1/finance/search?quotesCount=1&newsCount=0&q=" + urllib.parse.quote(clean_query(key)))
        quotes = found.get("quotes") or []
        if not quotes:
            raise LookupError(f"I couldn't find a stock called {name}")
        symbol = quotes[0]["symbol"]
    chart = fetcher.json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=5d&interval=1d")
    result = (chart.get("chart", {}).get("result") or [None])[0]
    if not result:
        raise LookupError(f"there is no price for {symbol} right now")
    meta = result["meta"]
    at = datetime.fromtimestamp(int(meta.get("regularMarketTime") or 0)).strftime("%d %b %I:%M %p") if meta.get("regularMarketTime") else "now"
    return Quote(symbol, str(meta.get("longName") or meta.get("shortName") or name.title()), float(meta["regularMarketPrice"]),
                 float(meta.get("chartPreviousClose") or meta.get("previousClose") or meta["regularMarketPrice"]),
                 str(meta.get("currency") or ""), str(meta.get("fullExchangeName") or meta.get("exchangeName") or ""), at)
