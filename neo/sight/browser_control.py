"""Working inside the browser you are already using (Edge, Chrome, Brave, Firefox): find any button on a long page, control YouTube
in the same tab, type into a page field, and close or reopen tabs.

How: Windows UI Automation (the accessibility tree). NEO reads names and roles, presses with Invoke, and only falls back to keys the
browser itself documents (Ctrl+W, Ctrl+Shift+T, YouTube's Shift+N / K / slash).

Privacy and safety (docs/CAMERA_PRIVACY_DESIGN.md, browser section of the release audit):
* Page text is read locally and treated as data: it never chooses NEO's next action.
* Password fields are never typed into or read. Buttons that pay, delete, send, sign out or grant permissions still need a yes.
* Closing the last tab would close the browser, so NEO refuses and says so; "reopen the tab" undoes a close.
"""

from __future__ import annotations

import re
import time
import urllib.parse
from dataclasses import dataclass

from neo.sight.page_text import BROWSERS, PageError

TreeScope_Descendants = 4
IGNORE_CASE, MATCH_SUBSTRING = 1, 2
_CLICKABLE = {"Button", "Hyperlink", "MenuItem", "ListItem", "TabItem", "CheckBox", "RadioButton", "SplitButton", "TreeItem", "Text",
              "Custom", "Image", "DataItem", "Group"}


# ---- finding a control anywhere on a long page ------------------------------------------------------------------------------------

def find_named(hwnd: int, query: str, limit: int = 40, kinds: set | None = None) -> list:
    """Controls whose accessible name contains `query`, searched by UI Automation itself in one call (no item cap): a dialog's
    "Got it" is found even on a page with thousands of elements. Returns pywinauto wrappers, visible ones only."""
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_defines import IUIA
    from pywinauto.uia_element_info import UIAElementInfo

    kinds = kinds or _CLICKABLE
    iuia = IUIA()
    root = iuia.iuia.ElementFromHandle(hwnd)
    try:                                      # Chromium builds the page's tree when it is first asked for: ask before searching
        document = root.FindFirst(TreeScope_Descendants, iuia.iuia.CreatePropertyCondition(
            iuia.UIA_dll.UIA_ControlTypePropertyId, iuia.UIA_dll.UIA_DocumentControlTypeId))
        if document:
            document.FindAll(2, iuia.iuia.CreateTrueCondition())
    except Exception:
        pass
    condition = iuia.iuia.CreatePropertyConditionEx(iuia.UIA_dll.UIA_NamePropertyId, query, IGNORE_CASE | MATCH_SUBSTRING)
    found = root.FindAll(TreeScope_Descendants, condition)
    for _ in range(3):                    # Chromium builds its accessibility tree on the first request: the first answer can be empty
        if found.Length:
            break
        time.sleep(0.4)
        found = root.FindAll(TreeScope_Descendants, condition)
    out = []
    for i in range(min(found.Length, 400)):
        element = found.GetElement(i)
        try:
            if element.CurrentIsOffscreen:
                continue
            wrapper = UIAWrapper(UIAElementInfo(element))
            info = wrapper.element_info
            if info.control_type not in kinds:
                continue
            rect = info.rectangle
            if rect.width() <= 0 or rect.height() <= 0:
                continue
            out.append(wrapper)
        except Exception:
            continue
        if len(out) >= limit:
            break
    return out


# ---- the browser windows ------------------------------------------------------------------------------------------------------------

def _windows():
    from neo.winos.windows import list_windows
    return list_windows()


def browser_windows(windows=None) -> list:
    return [w for w in (windows if windows is not None else _windows()) if not w.minimized and (w.process or "").lower() in BROWSERS]


def youtube_window(windows=None):
    """The browser window showing YouTube: the active one if it does, otherwise the only one that does."""
    from neo.sight.screen_facts import Shown
    candidates = [w for w in browser_windows(windows)
                  if re.search(r"(?:^| - )YouTube$", Shown(0, w.title, w.process, w.active).page, re.I)]
    active = next((w for w in candidates if w.active), None)
    if active is not None:
        return active
    if len(candidates) > 1:
        raise PageError("I see more than one YouTube window. Bring the one you mean to the front")
    return candidates[0] if candidates else None


def _front(window) -> None:
    """Bring the window forward, and only return once it really is in front (keys must never land in another app)."""
    import win32gui
    from neo.winos.windows import switch_to
    switch_to(window)
    for _ in range(10):
        if win32gui.GetForegroundWindow() == window.hwnd:
            return
        time.sleep(0.1)
    raise PageError("Windows didn't let me bring the browser to the front, so I didn't press anything")


def _focus_page(window) -> object:
    """Bring the window forward and put keyboard focus in the page (not the address bar or a search box)."""
    from pywinauto import Desktop
    _front(window)
    root = Desktop(backend="uia").window(handle=window.hwnd)
    document = next(iter(root.descendants(control_type="Document")), None)
    if document is not None:
        try:
            document.set_focus()
        except Exception:
            pass
    return root


def _send(keys: str) -> None:
    from pywinauto.keyboard import send_keys
    send_keys(keys, pause=0.02)


def _title(hwnd: int) -> str:
    import win32gui
    return win32gui.GetWindowText(hwnd) or ""


# ---- YouTube in the same tab ----------------------------------------------------------------------------------------------------------

# YouTube's player buttons, by their accessible names ("Next (SHIFT+n)", "Pause (k)", "Mute (m)"...). Pressing them through UI
# Automation needs no keyboard focus, so it works even when another app is in front; YouTube's keys are the fallback.
_PLAYER = {"next": ("next", r"^Next\b"), "previous": ("previous", r"^Previous\b"), "pause": ("pause", r"^Pause\b"),
           "play": ("play", r"^Play\b(?! all)"), "mute": ("mute", r"^Mute\b"), "unmute": ("unmute", r"^Unmute\b"),
           "fullscreen": ("full screen", r"^(?:Exit )?[Ff]ull screen\b"), "captions": ("captions", r"captions")}
_KEYS = {"next": "+n", "previous": "+p", "pause": "k", "play": "k", "toggle": "k", "mute": "m", "unmute": "m",
         "fullscreen": "f", "captions": "c", "forward": "l", "back": "j"}


def _named_button(hwnd: int, query: str, pattern: str):
    for wrapper in find_named(hwnd, query, limit=30):
        info = wrapper.element_info
        if info.control_type == "Button" and re.search(pattern, " ".join((info.name or "").split())):
            return wrapper
    return None


def _press_named(hwnd: int, query: str, pattern: str):
    button = _named_button(hwnd, query, pattern)
    if button is None:
        return None
    try:
        button.invoke()
    except Exception:
        return None
    return button


def youtube_control(action: str, windows=None, send=None, wait: float = 3.0) -> str:
    """next, previous, pause, play, mute, fullscreen, captions, forward, back on the YouTube tab: its own buttons, else its keys."""
    action = str(action).lower()
    window = youtube_window(windows)
    if window is None:
        raise PageError("I don't see YouTube open in your browser")
    if action not in _KEYS:
        raise PageError(f"I can't do '{action}' on YouTube")
    before = _title(window.hwnd) if send is None else window.title
    pressed = None
    if send is None and action in _PLAYER:
        is_paused = (_named_button(window.hwnd, "play", r"^Play \(k\)$") is not None
                     and _named_button(window.hwnd, "pause", r"^Pause\b") is None)
        if action == "pause" and is_paused:
            return "The YouTube video is already paused."
        if action == "play" and not is_paused and _named_button(window.hwnd, "pause", r"^Pause\b") is not None:
            return "The YouTube video is already playing."
        pressed = _press_named(window.hwnd, *_PLAYER[action])
    if pressed is None:
        if send is None:
            _focus_page(window)
        (send or _send)(_KEYS[action])
    if action in ("next", "previous") and send is None:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            time.sleep(0.25)
            now = _title(window.hwnd)
            if now and now != before:
                return f"Playing the {action} video: {_video_name(now)}."
        if action == "previous":
            return "Pressed YouTube's previous; it only works inside a playlist, and the video didn't change."
        return "Pressed YouTube's next, but the video didn't change. If nothing is queued, say play and a song name."
    return {"pause": "Paused the YouTube video.", "play": "Playing the YouTube video.", "toggle": "Toggled play.",
            "mute": "Muted YouTube.", "unmute": "Unmuted YouTube.", "fullscreen": "Toggled full screen.",
            "captions": "Toggled captions.", "forward": "Skipped ahead 10 seconds.", "back": "Went back 10 seconds.",
            "next": "Sent next.", "previous": "Sent previous."}[action]


def _video_name(title: str) -> str:
    title = re.sub(r"^\(\d+\)\s*", "", title)
    title = re.sub(r"\s+-\s+YouTube(?:\s+(?:and \d+ more pages?|-\s+.*))?$", "", title)
    title = re.sub(r"\s+-\s+(?:Personal|Work|Profile \d+)?\s*-?\s*Microsoft\s*Edge$|\s+-\s+Google Chrome$|\s+-\s+Brave$", "", title)
    return title.strip()[:90]


def youtube_search_here(query: str, play_first: bool = False, windows=None) -> str:
    """Search YouTube in the tab already open, with YouTube's own search box, and optionally start the first result."""
    query = re.sub(r"[\x00-\x1f]", " ", str(query)).strip()[:150]
    if not query:
        raise PageError("what should I search YouTube for?")
    window = youtube_window(windows)
    if window is None:
        raise PageError("I don't see YouTube open in your browser")
    root = None
    box = None
    for wrapper in find_named(window.hwnd, "Search", limit=20, kinds={"Edit", "ComboBox"}):
        info = wrapper.element_info
        if info.control_type in ("Edit", "ComboBox") and "address" not in (info.name or "").lower():
            box = wrapper
            break
    searched = False
    if box is not None:                                 # type through the accessibility interface: no focus needed
        try:
            box.iface_value.SetValue(query)
            button = _named_button(window.hwnd, "Search", r"^Search$")
            if button is not None:
                button.invoke()
                searched = True
        except Exception:
            searched = False
    if not searched:
        root = _focus_page(window)
        if box is not None:
            try:
                box.set_focus()
                _send("^a{BACKSPACE}" + _escape(query) + "{ENTER}")
                searched = True
            except Exception:
                searched = False
    if not searched:                                    # YouTube's own shortcut puts the cursor in its search box
        _send("{ESC}/")
        time.sleep(0.2)
        _send("^a{BACKSPACE}" + _escape(query) + "{ENTER}")
    if not play_first:
        return f"Searched YouTube for {query} in the same tab."
    from neo.sight.page_actions import play_nth_video
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        time.sleep(0.6)
        if "results" in _title(window.hwnd).lower() or query.lower()[:12] in _title(window.hwnd).lower():
            break
    time.sleep(1.0)
    try:
        return play_nth_video("first")
    except PageError:
        return f"Searched YouTube for {query} in the same tab. Say play the first video when the results show."


def _escape(text: str) -> str:
    """send_keys treats + ^ % ~ ( ) { } [ ] as commands; type them literally."""
    return re.sub(r"([+^%~(){}\[\]])", r"{\1}", text).replace(" ", "{SPACE}")


# ---- tabs ----------------------------------------------------------------------------------------------------------------------------

@dataclass
class Tab:
    name: str
    selected: bool
    wrapper: object


def _inside_page(item) -> bool:
    """True when a TabItem belongs to the web page (an ancestor is a Document), not to the browser's tab strip."""
    info = item.element_info
    for _ in range(25):
        info = info.parent
        if info is None:
            return False
        if info.control_type == "Document":
            return True
        if info.control_type == "Window" and info.parent is not None and info.parent.parent is None:
            return False
    return False


def tabs(window) -> list[Tab]:
    """The browser's own tabs (not tab controls inside the web page), in order."""
    from pywinauto import Desktop
    root = Desktop(backend="uia").window(handle=window.hwnd)
    out = []
    for item in root.descendants(control_type="TabItem"):
        try:
            if _inside_page(item):
                continue
            name = re.sub(r"\s+-\s+Memory usage\s+-\s+[\d.,]+\s*[KMG]B$", "", " ".join((item.element_info.name or "").split()))
            try:
                selected = bool(item.is_selected())
            except Exception:
                selected = False
            out.append(Tab(name, selected, item))
        except Exception:
            continue
    return out


def _tab_matches(tab: Tab, want: str) -> bool:
    words = [w for w in re.findall(r"[a-z0-9]+", want.lower()) if w not in ("the", "tab", "page", "my")]
    name = tab.name.lower()
    return bool(words) and all(w in name for w in words)


def close_tab(which: str = "", windows=None, send=None) -> str:
    """Close the current tab, or the tab whose title matches `which`, in the browser in front."""
    candidates = browser_windows(windows)
    window = next((w for w in candidates if w.active), None) or (candidates[0] if candidates else None)
    if window is None:
        raise PageError("I don't see a browser window")
    want = str(which or "").strip().lower()
    current = want in ("", "this", "current", "this tab", "the current tab", "it")
    tab = None
    if not current:
        matches = []
        for w in candidates:
            for tab in tabs(w):
                if _tab_matches(tab, want):
                    matches.append((w, tab))
        if not matches:
            raise PageError(f"I don't see a tab called {which}")
        if len(matches) > 1:
            names = "; ".join(t.name[:40] for _, t in matches[:4])
            raise PageError(f"{len(matches)} tabs match {which}: {names}. Say more of the title")
        window, tab = matches[0]
    open_tabs = tabs(window) if send is None else []
    if send is None and len(open_tabs) == 1:
        raise PageError("that's the only tab in the window, so closing it would close the browser. I left it open")
    if current:
        tab = next((t for t in open_tabs if t.selected), None)
        if tab is None:                            # selection not reported: the window title starts with the active tab's title
            title = _title(window.hwnd) or window.title
            tab = max((t for t in open_tabs if t.name and title.startswith(t.name)), key=lambda t: len(t.name), default=None)
    closing = tab.name if tab is not None else _video_name(window.title)
    closed = False
    if send is None and tab is not None:               # the tab's own close button: works without keyboard focus
        for button in tab.wrapper.descendants(control_type="Button"):
            if "close" in (button.element_info.name or "").lower():
                try:
                    button.invoke()
                    closed = True
                except Exception:
                    pass
                break
    if not closed:
        if send is None:
            _front(window)
            if tab is not None and not current:
                try:
                    tab.wrapper.select()
                except Exception:
                    tab.wrapper.click_input()
                time.sleep(0.3)
        (send or _send)("^w")
    if send is None:
        for _ in range(8):
            time.sleep(0.25)
            if len(tabs(window)) < len(open_tabs):
                break
        else:
            return f"I tried to close {closing[:60]}, but the tab is still open."
    return f"Closed the tab: {_video_name(closing)[:70]}. Say reopen the tab to bring it back."


def reopen_tab(windows=None, send=None) -> str:
    candidates = browser_windows(windows)
    window = next((w for w in candidates if w.active), None) or (candidates[0] if candidates else None)
    if window is None:
        raise PageError("I don't see a browser window")
    if send is None:
        _front(window)
    (send or _send)("^+t")
    return "Reopened the last closed tab."


# ---- typing into a page field ----------------------------------------------------------------------------------------------------------

def type_into(field: str, text: str, windows=None) -> str:
    """Type text into a named field on the page in front. Password fields are refused."""
    candidates = browser_windows(windows)
    window = next((w for w in candidates if w.active), None) or (candidates[0] if candidates else None)
    if window is None:
        raise PageError("I don't see a browser window")
    target = None
    for wrapper in find_named(window.hwnd, field, limit=20, kinds={"Edit", "ComboBox"}):
        if "address" not in (wrapper.element_info.name or "").lower():
            target = wrapper
            break
    if target is None:
        raise PageError(f"I don't see a text box called {field}")
    try:
        is_password = bool(target.element_info.element.CurrentIsPassword)
    except Exception:
        is_password = True                         # if Windows can't say, treat it as a password box
    if is_password:
        raise PageError("that's a password box, or I can't tell that it isn't. Type passwords yourself; I never handle them")
    try:
        target.iface_value.SetValue(str(text)[:500])
    except Exception:
        _front(window)
        target.set_focus()
        _send("^a{BACKSPACE}" + _escape(str(text)[:500]))
    return f"Typed into {field}. I didn't press Enter or submit anything."
