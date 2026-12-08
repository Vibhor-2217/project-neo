"""Acting inside the page you are looking at: "scroll down", "play the first video".

Before 29 Nov NEO could open YouTube but not touch the page, and once said "I'm scrolling down" while doing nothing. Now:
  - scrolling sends the page keys (Page Down / Page Up / Home / End) to the window you mean, after bringing it forward;
  - "play the first video" on a YouTube page in front clicks that video's link through UI Automation when the page is visible,
    and otherwise (a results page) finds the same search result and opens it in the same tab.

Reads: the browser's address bar and the links on the page (accessibility tree). Writes: nothing. It never types into a page
or presses anything but the video link and the scroll keys. Network: none of its own (YouTube's search page, when used, is
fetched by neo.tools.system._youtube_first, logged in the privacy ledger).
"""

from __future__ import annotations

import re
import time
import urllib.parse
from typing import Callable

from neo.sight.page_text import BROWSERS, PageError, front_browser

_ORDINAL = {"first": 1, "1st": 1, "top": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5,
            "last": -1}
_KEYS = {"down": "{PGDN}", "up": "{PGUP}", "top": "^{HOME}", "bottom": "^{END}"}


def _youtube_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    host = parsed.hostname or ""
    return parsed.scheme in ("https", "http") and (host in ("youtube.com", "youtu.be") or host.endswith(".youtube.com"))


def browser_url(hwnd: int) -> str:
    """The address in the browser window's address bar ("" if it cannot be read)."""
    from pywinauto import Desktop

    window = Desktop(backend="uia").window(handle=hwnd)
    for edit in window.descendants(control_type="Edit"):
        try:
            if ("address" not in (edit.element_info.name or "").lower()
                    and (edit.element_info.automation_id or "").lower() not in ("addresseditbox", "urlbar-input")):
                continue
            value = edit.iface_value.CurrentValue or ""
        except Exception:
            continue
        if re.match(r"^(?:https?://)?[\w.-]+\.[a-z]{2,}(?:[/?#]|$)", value, re.I):
            return value if value.startswith("http") else "https://" + value
    return ""


def _video_links(hwnd: int, max_items: int = 800, max_seconds: float = 4.0) -> list[tuple[int, int, object]]:
    """(top, left, link) for every video link on the page, read through UI Automation. Empty when the page is not visible."""
    from pywinauto import Desktop

    window = Desktop(backend="uia").window(handle=hwnd)
    document = None
    for _ in range(3):                    # Chromium builds the tree when first asked
        document = next(iter(window.descendants(control_type="Document")), None)
        if document is not None:
            break
        time.sleep(0.5)
    if document is None:
        return []
    began, found = time.monotonic(), []
    for count, link in enumerate(document.descendants(control_type="Hyperlink")):
        if count >= max_items or time.monotonic() - began > max_seconds:
            break
        try:
            url = link.iface_value.CurrentValue or ""
            if not _youtube_url(url) or ("watch?v=" not in url and "/shorts/" not in url):
                continue
            rect = link.rectangle()
            if rect.width() < 40 or rect.height() < 20:          # the duration badge and channel avatars are links too
                continue
            found.append((rect.top, rect.left, link))
        except Exception:
            continue
    return sorted(found, key=lambda item: (round(item[0] / 40), item[1]))       # rows, then left to right


def play_nth_video(which: str = "first", youtube_first: Callable[[str], tuple[str, str]] | None = None,
                   navigate: Callable[[int, str], None] | None = None, windows=None) -> str:
    """Start the nth video on the YouTube page in front. Returns what was done; PageError when it cannot."""
    number = _ORDINAL.get(str(which).lower(), int(which) if str(which).isdigit() else 1)
    browser = front_browser(windows)
    if browser is None:
        raise PageError("I don't see a browser window. Say, open youtube, or tell me what to play")
    url = browser_url(browser.hwnd)
    if not _youtube_url(url):
        raise PageError("I couldn't verify that the page in front is YouTube. Tell me what to play, like: play lofi music")
    from neo.winos.windows import switch_to
    try:
        switch_to(browser)                # the owner's own browser comes forward: they asked for it to play
    except Exception as exc:
        raise PageError("I couldn't bring the YouTube window forward") from exc
    links = _video_links(browser.hwnd)
    if links:
        if number != -1 and not 1 <= number <= len(links):
            raise PageError(f"I found only {len(links)} video links on that page")
        chosen = links[-1] if number == -1 else links[number - 1]
        link = chosen[2]
        name = " ".join((link.window_text() or "").split())[:90]
        try:
            link.invoke()
        except Exception:
            link.click_input()
        return f"Playing the {which} video" + (f": {name}" if name else "") + "."
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("search_query", [""])[0] if url else ""
    if query and youtube_first is not None and number == 1:
        video_id, title = youtube_first(query)
        (navigate or _navigate)(browser.hwnd, f"https://www.youtube.com/watch?v={video_id}")
        return f"Playing the first result for {query}: {title}."
    raise PageError("I can't see the videos on that page. Tell me what to play, like: play lofi music")


def _navigate(hwnd: int, url: str) -> None:
    """Open `url` in the same tab: the address bar is set and Enter pressed."""
    from pywinauto import Desktop

    window = Desktop(backend="uia").window(handle=hwnd)
    for edit in window.descendants(control_type="Edit"):
        if "address" in (edit.element_info.name or "").lower():
            edit.set_focus()
            edit.iface_value.SetValue(url)
            edit.type_keys("{ENTER}")
            return
    raise PageError("I couldn't reach the browser's address bar")


def scroll_target(prefer_browser: bool, windows=None, location: str = ""):
    """The window to scroll: the browser when the owner means a page (or it is in front), otherwise the window in front."""
    if windows is None:
        from neo.winos.windows import list_windows
        windows = list_windows()
    active = next((w for w in windows if w.active), None)
    if location.startswith(("screen ", "monitor ")):
        from neo.sight.screen_facts import on_screens
        hwnd = next((s.hwnd for s in on_screens(windows) if str(s.screen) == location.split()[-1]), None)
        return next((w for w in windows if w.hwnd == hwnd), None)
    if location in ("youtube", "youtube page"):
        from neo.sight.screen_facts import Shown
        candidates = [w for w in windows if not w.minimized and w.process.lower() in BROWSERS
                      and re.search(r"(?:^| - )YouTube$", Shown(0, w.title, w.process, w.active).page, re.I)]
        if active in candidates:
            return active
        if len(candidates) > 1:
            raise PageError("I see multiple YouTube windows. Say which screen to scroll")
        return next(iter(candidates), None)
    if location not in ("", "1", "page", "web page", "webpage"):
        raise PageError("I didn't recognise that scroll target")
    if active is not None and (active.process or "").lower() in BROWSERS:
        return active
    if prefer_browser:
        return front_browser(windows)
    return active


def _document_scroll(hwnd: int, direction: str, times: int) -> bool | None:
    """True if movement was measured, False if unchanged, None if the provider has no ScrollPattern."""
    from pywinauto import Desktop
    from pywinauto.uia_defines import NoPatternInterfaceError
    from comtypes.gen.UIAutomationClient import tagPOINT

    window = Desktop(backend="uia").window(handle=hwnd)
    documents = window.descendants(control_type="Document")
    if not documents:  # Chromium may not have populated the accessibility tree on the first request.
        time.sleep(0.35)
        documents = window.descendants(control_type="Document")
    for doc in documents:
        try:
            pattern = doc.iface_scroll
        except NoPatternInterfaceError:
            continue
        if not pattern.CurrentVerticallyScrollable:
            continue
        try:
            text = doc.iface_text
        except NoPatternInterfaceError:
            text = None
        rect = doc.rectangle()
        point = tagPOINT((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)

        def position_now():
            # Chromium can serve a one-scroll-old percentage until a document hit test refreshes its layout.
            if text is not None:
                text.RangeFromPoint(point)
            return pattern.CurrentVerticalScrollPercent

        before = position_now()
        if direction in ("top", "bottom"):
            pattern.SetScrollPercent(-1, 0 if direction == "top" else 100)
        else:
            doc.scroll(direction, "page", count=times)
        deadline = time.monotonic() + 0.35
        while True:
            position = position_now()
            if ((direction == "top" and position == 0 and before != position)
                    or (direction == "bottom" and position == 100 and before != position)
                    or (direction == "up" and 0 <= position < before)
                    or (direction == "down" and position > before)):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.04)
    return None


def scroll(direction: str = "down", times: int = 1, prefer_browser: bool = False, windows=None, send=None, location: str = "") -> str:
    """Scroll the page or window the owner means. Returns what was scrolled."""
    if direction not in _KEYS:
        raise PageError("say scroll up, down, to the top or to the bottom")
    times = max(1, min(10, int(times)))
    target = scroll_target(prefer_browser, windows, location)
    if target is None:
        raise PageError("I don't see a window to scroll")
    from neo.sight.screen_facts import Shown
    from neo.winos.windows import active_window, switch_to
    what = Shown(0, target.title, target.process, True).what()
    if target.process.lower() in BROWSERS:
        moved = _document_scroll(target.hwnd, direction, times)
        if moved is True:
            return f"Scrolled {direction} in {what}."
        if moved is False:
            raise PageError(f"I sent the scroll request to {what}, but couldn't verify movement. The page may already be at its limit")
    switch_to(target)
    time.sleep(0.15)
    front = active_window()
    if front is None or front.hwnd != target.hwnd:
        raise PageError("The target window didn't get focus. No scroll key sent")
    keys = _KEYS[direction] * (1 if direction in ("top", "bottom") else times)
    if send is None:
        from pywinauto.keyboard import send_keys as send
    send(keys)
    return f"Sent scroll {direction} to {what}; movement isn't verified."
