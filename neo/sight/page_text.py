"""The text of the web page you are looking at, read through Windows UI Automation (no screenshot, no model, no VRAM).

The browser window nearest the top of the screen is used (so "summarise this page" works even when you typed it into NEO's own
console). Its page is the Document element; the names of the text, heading, link and list items inside it are the page's words, in
reading order. Time and size are capped, because a long page can have thousands of items.

Reads: the browser window's accessibility tree (what the browser already shows). Writes: nothing. Network: none.
"""

import time
from typing import Callable

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe"}
_TEXT_KINDS = {"Text", "Hyperlink", "ListItem", "Header", "HeaderItem", "Heading", "DataItem", "Document"}


class PageError(Exception):
    """No browser page could be read."""


def front_browser(windows: list | None = None):
    """The browser window highest on the screen that is not minimised, or None."""
    if windows is None:
        from neo.winos.windows import list_windows
        windows = list_windows()
    return next((w for w in windows if (w.process or "").lower() in BROWSERS and not w.minimized), None)


def _page_title(title: str, process: str) -> str:
    for suffix in (" - Google Chrome", " - Microsoft​ Edge", " - Microsoft Edge", " — Mozilla Firefox", " - Mozilla Firefox", " - Brave",
                   " - Opera", " - Vivaldi"):
        if title.endswith(suffix):
            return title[: -len(suffix)]
    return title


def read_page(hwnd: int, max_chars: int = 20000, max_items: int = 2500, max_seconds: float = 4.0) -> str:
    """The words on the page in that browser window, in order, without repeats of the same line."""
    from pywinauto import Desktop
    from pywinauto.uia_defines import NoPatternInterfaceError

    window = Desktop(backend="uia").window(handle=hwnd)
    document = None
    for attempt in range(3):          # Chromium builds its accessibility tree only when first asked: the first look can find nothing
        document = next(iter(window.descendants(control_type="Document")), None)
        if document is not None:
            break
        time.sleep(0.6)
    if document is None:
        raise PageError("I can't find a web page in that browser window")
    try:
        text = document.iface_text.DocumentRange.GetText(max_chars)
    except NoPatternInterfaceError:
        text = ""
    if text and text.strip():
        return text.strip()[:max_chars]
    began, lines, seen, total = time.monotonic(), [], set(), 0
    for count, control in enumerate(document.descendants()):
        if count >= max_items or time.monotonic() - began > max_seconds or total >= max_chars:
            break
        try:
            info = control.element_info
            if info.control_type not in _TEXT_KINDS:
                continue
            name = " ".join((info.name or "").split())
        except Exception:
            continue
        if len(name) < 2 or name in seen:
            continue
        seen.add(name)
        lines.append(name)
        total += len(name) + 1
    return "\n".join(lines)[:max_chars]


def browser_page_text(windows: list | None = None, reader: Callable[[int], str] = read_page) -> tuple[str, str]:
    """(page title, page text) of the browser page in front. PageError if there is no browser or no text."""
    browser = front_browser(windows)
    if browser is None:
        raise PageError("I don't see a browser window. Open the page first, then ask again")
    text = reader(browser.hwnd)
    if not text.strip():
        raise PageError("I couldn't read any text on that page")
    return _page_title(browser.title, browser.process), text
