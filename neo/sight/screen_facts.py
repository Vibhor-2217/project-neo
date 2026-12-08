"""What is on each monitor, from Windows itself: which window is showing on every screen, what it is (a YouTube video, a file
in VS Code, a web page), and what is playing.

This needs no screenshot and no vision model, so it is instant and exact: on 29 Nov the vision model described a YouTube page
on one monitor and VS Code on the other as "two men playing soccer". Window titles say what is really there. A detailed look
(the vision model) can still be asked for; it is then told which window it is looking at.

Reads: window titles, positions and program names. Writes: nothing. Network: none.
"""

from __future__ import annotations

import ctypes
import re
import sys
from ctypes import wintypes
from dataclasses import dataclass

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe"}
_BROWSER_SUFFIX = re.compile(r"\s*(?:and \d+ more pages?)?\s*(?:-\s*(?:Personal|Work|Profile \d+)\s*)?-\s*(?:Google Chrome|Microsoft\u200b? Edge|"
                             r"Mozilla Firefox|Brave|Opera|Vivaldi)\s*$|\s+—\s+Mozilla Firefox\s*$", re.I)
_APP_NAMES = {"code.exe": "VS Code", "msedge.exe": "Microsoft Edge", "chrome.exe": "Google Chrome", "firefox.exe": "Firefox",
              "explorer.exe": "File Explorer", "notepad.exe": "Notepad", "spotify.exe": "Spotify", "whatsapp.exe": "WhatsApp",
              "winword.exe": "Word", "excel.exe": "Excel", "powerpnt.exe": "PowerPoint", "outlook.exe": "Outlook", "teams.exe": "Teams",
              "ms-teams.exe": "Teams", "windowsterminal.exe": "Terminal", "pycharm64.exe": "PyCharm", "vlc.exe": "VLC",
              "python.exe": "Python", "powershell.exe": "PowerShell", "cmd.exe": "Command Prompt", "acrobat.exe": "Acrobat"}


@dataclass
class Shown:
    screen: int                 # 1 = leftmost monitor
    title: str
    process: str
    active: bool                # the window you are typing into
    hwnd: int = 0

    @property
    def app(self) -> str:
        name = (self.process or "").lower()
        return _APP_NAMES.get(name, name.removesuffix(".exe").title() or "an app")

    @property
    def page(self) -> str:
        """The page or document title without the program's name."""
        return _BROWSER_SUFFIX.sub("", self.title).strip()

    def what(self) -> str:
        """"a YouTube video: Lofi beats", "VS Code, editing orchestrator.py in PROJECT NEO", "Edge: Gmail - Inbox"."""
        page = self.page
        process = (self.process or "").lower()
        if process in BROWSERS:
            video = re.match(r"^(?:\(\d+\)\s*)?(?P<t>.+?)\s+-\s+YouTube$", page)
            if video:
                return f"a YouTube video in {self.app}: {video.group('t')}"
            if re.match(r"^(?:\(\d+\)\s*)?YouTube$", page):
                return f"the YouTube home page in {self.app}"
            return f"{self.app} showing '{page}'" if page else self.app
        if process == "code.exe":
            parts = [p.strip() for p in re.split(r"\s+[-—]\s+", self.title) if p.strip()]
            parts = [p for p in parts if p.lower() != "visual studio code"]
            if len(parts) >= 2:
                return f"VS Code, with {parts[0].lstrip('● ')} open in {parts[1]}"
            return "VS Code" + (f", with {parts[0].lstrip('● ')} open" if parts else "")
        return f"{self.app}: {self.title}" if self.title and self.title.lower() != self.app.lower() else self.app


def _monitors() -> list[tuple[int, int, int, int]]:
    """Monitor rectangles, left to right."""
    rects: list[tuple[int, int, int, int]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def visit(_monitor, _dc, rect, _data):
        r = rect.contents
        rects.append((r.left, r.top, r.right, r.bottom))
        return True

    ctypes.windll.user32.EnumDisplayMonitors(None, None, visit, 0)
    return sorted(rects, key=lambda r: (r[0], r[1]))


def _rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def _screen_of(rect, monitors) -> int:
    """1-based monitor that holds most of the window."""
    best, index = 0, 0
    for number, (left, top, right, bottom) in enumerate(monitors, 1):
        width = max(0, min(rect[2], right) - max(rect[0], left))
        height = max(0, min(rect[3], bottom) - max(rect[1], top))
        if width * height > best:
            best, index = width * height, number
    return index


def on_screens(windows=None, monitors=None, rect_of=None) -> list[Shown]:
    """The top (visible) window on each monitor, the active one marked. Windows are in z-order, topmost first (EnumWindows)."""
    if windows is None:
        if sys.platform != "win32":
            return []
        from neo.winos.windows import list_windows
        windows = list_windows()
    monitors = monitors if monitors is not None else _monitors()
    rect_of = rect_of or _rect
    shown: dict[int, Shown] = {}
    for window in windows:
        if window.minimized or (window.process or "").lower() in ("textinputhost.exe", "applicationframehost.exe", "shellexperiencehost.exe"):
            continue
        try:
            screen = _screen_of(rect_of(window.hwnd), monitors)
        except Exception:
            continue
        if screen and screen not in shown:
            shown[screen] = Shown(screen, window.title, window.process, bool(window.active), window.hwnd)
    return [shown[k] for k in sorted(shown)]


def overview(shown: list[Shown]) -> tuple[str, str]:
    """(shown text, spoken text) for "what's on my screen"."""
    if not shown:
        return "I can't see any open windows.", "I can't see any open windows."
    many = len(shown) > 1
    lines, spoken = [], []
    for item in shown:
        where = f"Screen {item.screen}" if many else "Your screen"
        lines.append(f"{where}: {item.what()}" + (" (active)" if item.active and many else ""))
        spoken.append(f"{'on screen ' + str(item.screen) if many else 'on your screen'}, {item.what()}")
    text = "\n".join(lines)
    say = "; ".join(spoken)
    return text, say[0].upper() + say[1:] + "."


def now_playing(windows=None) -> str | None:
    """The video or song that seems to be playing, from window titles: a YouTube video, a Spotify track, a VLC file."""
    if windows is None:
        if sys.platform != "win32":
            return None
        from neo.winos.windows import list_windows
        windows = list_windows()
    for window in windows:
        process = (window.process or "").lower()
        title = window.title or ""
        if process in BROWSERS:
            page = _BROWSER_SUFFIX.sub("", title).strip()
            found = re.match(r"^(?:\(\d+\)\s*)?(?P<t>.+?)\s+-\s+YouTube(?: Music)?$", page)
            if found:
                return f"'{found.group('t')}' on YouTube"
        elif process == "spotify.exe" and " - " in title:
            return f"'{title}' on Spotify"
        elif process == "vlc.exe" and title.endswith(" - VLC media player"):
            return f"'{title.removesuffix(' - VLC media player')}' in VLC"
    return None


def context_line(shown: list[Shown] | None = None) -> str:
    """One line for the chat model: what is on each screen right now."""
    try:
        shown = on_screens() if shown is None else shown
    except Exception:
        return ""
    if not shown:
        return ""
    parts = [f"screen {s.screen}{' (active)' if s.active else ''}: {s.what()}" for s in shown]
    return "On the owner's screens right now (from window titles): " + "; ".join(parts) + "."
