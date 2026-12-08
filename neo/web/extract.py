"""Turning a web page into its readable text and facts, with only the standard library. No script on the page is ever run here."""

import re
from html.parser import HTMLParser

SKIP = {"script", "style", "noscript", "svg", "head", "template", "iframe", "nav", "footer", "aside", "form", "button", "select"}
BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "blockquote", "pre", "table"}


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self.links: list[tuple[str, str]] = []
        self._skip = 0
        self._in_title = False
        self._href = ""
        self._link_text: list[str] = []
        self.main_parts: list[str] = []
        self._main = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag in ("main", "article") or attrs.get("role") == "main":
            self._main += 1
        if tag in SKIP:
            self._skip += 1
        if tag == "a" and attrs.get("href"):
            self._href, self._link_text = attrs["href"], []
        if tag in BLOCK:
            self.parts.append("\n")
            if self._main:
                self.main_parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in SKIP and self._skip:
            self._skip -= 1
        if tag in ("main", "article") and self._main:
            self._main -= 1
        if tag == "a" and self._href:
            self.links.append((" ".join("".join(self._link_text).split()), self._href))
            self._href = ""
        if tag in BLOCK:
            self.parts.append("\n")
            if self._main:
                self.main_parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._skip:
            return
        self.parts.append(data)
        if self._main:
            self.main_parts.append(data)
        if self._href:
            self._link_text.append(data)


def _tidy(parts: list[str]) -> str:
    text = "".join(parts)
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def read_html(html: str) -> dict:
    """{"title", "text", "links"}: the main article text if the page marks one, otherwise all the readable text."""
    reader = _Reader()
    try:
        reader.feed(html)
    except Exception:
        pass
    main = _tidy(reader.main_parts)
    text = main if len(main) > 200 else _tidy(reader.parts)
    return {"title": " ".join(reader.title.split()), "text": text, "links": reader.links}


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if len(p.strip()) > 25]


PRICE = re.compile(r"(?:₹|rs\.?\s?|inr\s?|\$|usd\s?|€|£)\s?\d[\d,]*(?:\.\d{1,2})?", re.I)
STOCK_OUT = re.compile(r"out of stock|sold out|currently unavailable|not available|unavailable|notify me when|temporarily out", re.I)
STOCK_IN = re.compile(r"in stock|add to cart|add to bag|buy now|available now|ships (?:in|within)", re.I)


def find_prices(text: str, limit: int = 5) -> list[str]:
    return list(dict.fromkeys(m.group(0).strip() for m in PRICE.finditer(text)))[:limit]


def availability(text: str) -> str:
    """"in stock", "out of stock" or "unknown". Out-of-stock wording wins, because shops show 'add to cart' next to it in menus."""
    if STOCK_OUT.search(text):
        return "out of stock"
    return "in stock" if STOCK_IN.search(text) else "unknown"
