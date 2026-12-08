"""Windows (the on-screen kind): which one is active, listing, switching, minimising, maximising and snapping.

Uses the Win32 API through ctypes. Reading is free. Moving or hiding a window is low-risk and never touches its contents.
Only visible, titled, real application windows are listed (not tool windows, hidden or "cloaked" ones).
"""

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

import psutil

SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE, SW_SHOW = 6, 3, 9, 5
WS_EX_TOOLWINDOW = 0x00000080
GWL_EXSTYLE = -20
DWMWA_CLOAKED = 14
SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0004, 0x0010, 0x0040
MONITOR_DEFAULTTONEAREST = 2
MOUSEEVENTF_MOVE = 0x0001


class WindowError(Exception):
    """A window could not be found or changed."""


@dataclass
class Window:
    hwnd: int
    title: str
    pid: int
    process: str
    minimized: bool = False
    active: bool = False


def _user32():
    if sys.platform != "win32":
        raise WindowError("window management only works on Windows")
    return ctypes.windll.user32


def _title(hwnd: int) -> str:
    user32 = _user32()
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _user32().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _process_name(pid: int) -> str:
    try:
        return psutil.Process(pid).name()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return ""


def _is_real(hwnd: int) -> bool:
    user32 = _user32()
    if not user32.IsWindowVisible(hwnd) or not _title(hwnd).strip():
        return False
    if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
        return False
    cloaked = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    except OSError:
        pass
    return cloaked.value == 0                                     # cloaked windows are on other virtual desktops or suspended apps


def list_windows() -> list[Window]:
    user32 = _user32()
    found: list[Window] = []
    active = user32.GetForegroundWindow()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        if _is_real(hwnd):
            pid = _pid(hwnd)
            found.append(Window(hwnd, _title(hwnd), pid, _process_name(pid), bool(user32.IsIconic(hwnd)), hwnd == active))
        return True

    user32.EnumWindows(visit, 0)
    return found


def active_window() -> Window | None:
    """The window you are working in right now."""
    user32 = _user32()
    hwnd = user32.GetForegroundWindow()
    if not hwnd or not _title(hwnd).strip():
        return None
    pid = _pid(hwnd)
    return Window(hwnd, _title(hwnd), pid, _process_name(pid), bool(user32.IsIconic(hwnd)), True)


def friendly_app_name(window: Window) -> str:
    """"chrome.exe" -> "Chrome"; "Code.exe" -> "Code"."""
    return window.process.removesuffix(".exe").removesuffix(".EXE").replace("_", " ").title() if window.process else "an app"


def find_window(query: str, windows: list[Window] | None = None) -> list[Window]:
    """Windows whose title or program name contains every word of `query`, best match first."""
    words = [w for w in query.lower().replace(".exe", "").split() if w not in ("the", "my", "window", "app", "to")]
    if not words:
        return []
    scored = []
    for window in windows if windows is not None else list_windows():
        hay_title, hay_proc = window.title.lower(), window.process.lower().removesuffix(".exe")
        if all(w in hay_title or w in hay_proc for w in words):
            exact = any(w == hay_proc for w in words)
            scored.append((0 if exact else 1, len(window.title), window))
    return [w for _, _, w in sorted(scored, key=lambda s: (s[0], s[1]))]


def switch_to(window: Window) -> None:
    user32 = _user32()
    if user32.IsIconic(window.hwnd):
        user32.ShowWindow(window.hwnd, SW_RESTORE)
    # Windows only lets a program take the focus if it sent the last input. A mouse "move" of zero pixels satisfies that rule and
    # is invisible. (A lone Alt tap, used before, also opened the window's menu mode, which ate the next typed character.) If
    # Windows still refuses, share the input queue of the window that has the focus for a moment, which it treats as the same program.
    user32.mouse_event(MOUSEEVENTF_MOVE, 0, 0, 0, 0)
    if user32.SetForegroundWindow(window.hwnd):
        return
    current = user32.GetForegroundWindow()
    here = ctypes.windll.kernel32.GetCurrentThreadId()
    there = user32.GetWindowThreadProcessId(current, None) if current else 0
    attached = bool(there and there != here and user32.AttachThreadInput(here, there, True))
    try:
        user32.BringWindowToTop(window.hwnd)
        user32.SetForegroundWindow(window.hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(here, there, False)


def minimise(window: Window) -> None:
    _user32().ShowWindow(window.hwnd, SW_MINIMIZE)


def maximise(window: Window) -> None:
    _user32().ShowWindow(window.hwnd, SW_MAXIMIZE)


def restore(window: Window) -> None:
    _user32().ShowWindow(window.hwnd, SW_RESTORE)


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def work_area(hwnd: int) -> tuple[int, int, int, int]:
    """(left, top, width, height) of the usable area of the monitor the window is on."""
    user32 = _user32()
    monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    user32.GetMonitorInfoW(monitor, ctypes.byref(info))
    r = info.rcWork
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def snap_rect(area: tuple[int, int, int, int], side: str) -> tuple[int, int, int, int]:
    """(x, y, width, height) for a window snapped to a side of the work area: left, right, top, bottom, or full."""
    left, top, width, height = area
    half_w, half_h = width // 2, height // 2
    rects = {"left": (left, top, half_w, height), "right": (left + half_w, top, width - half_w, height),
             "top": (left, top, width, half_h), "bottom": (left, top + half_h, width, height - half_h), "full": area}
    if side not in rects:
        raise WindowError("I can snap to the left, right, top or bottom")
    return rects[side]


def snap(window: Window, side: str) -> tuple[int, int, int, int]:
    user32 = _user32()
    x, y, w, h = snap_rect(work_area(window.hwnd), side)
    user32.ShowWindow(window.hwnd, SW_RESTORE)
    user32.SetWindowPos(window.hwnd, 0, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW)
    return x, y, w, h


def rect_of(window: Window) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    _user32().GetWindowRect(window.hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def placement(window: Window) -> str:
    """"minimised", "maximised" or "normal": how the window is shown now."""
    user32 = _user32()
    if user32.IsIconic(window.hwnd):
        return "minimised"
    return "maximised" if user32.IsZoomed(window.hwnd) else "normal"
