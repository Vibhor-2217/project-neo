"""Keyboard and mouse automation, allowed only inside one named, approved app.

The approved apps are listed in neo/config.py (UI_AUTOMATION_APPS), which no voice command can change, and the list is empty until
you add an app. Even then:
  * before EVERY action NEO checks that the window in front belongs to the approved app; if focus has moved anywhere else it
    stops, so a stray click or keystroke can never land in another program
  * a plan can be shown first (dry run): the exact keys and clicks, in order
  * a kill key (Pause/Break) stops it at once, and "stand down" stops it too
  * it cannot type into password fields it can recognise by title, and it never runs more than 60 actions in one go
"""

import ctypes
import re
import sys
import threading
import time
from dataclasses import dataclass

from neo.core.tasks import Cancelled, JobControl

MAX_ACTIONS = 60
VK_PAUSE = 0x13
SENSITIVE_TITLE = re.compile(r"password|sign in|log ?in|credential|payment|checkout|bank|otp|verification code", re.I)


class AutomationError(Exception):
    """An automation was refused or stopped."""


@dataclass(frozen=True)
class ApprovedApp:
    process: str                  # e.g. "notepad.exe"
    title_contains: str = ""      # optional: the window title must also contain this


@dataclass(frozen=True)
class Action:
    kind: str                     # "type" | "key" | "click" | "wait"
    value: str = ""
    x: int = 0
    y: int = 0

    def describe(self) -> str:
        if self.kind == "type":
            return f"type '{self.value}'"
        if self.kind == "key":
            return f"press {self.value}"
        if self.kind == "click":
            return f"click at ({self.x}, {self.y}) in the window"
        return f"wait {self.value} seconds"


_KEYS = {"enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "backspace": 0x08, "delete": 0x2E, "space": 0x20, "up": 0x26,
         "down": 0x28, "left": 0x25, "right": 0x27, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
         "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "f5": 0x74, "f2": 0x71}
for letter in "abcdefghijklmnopqrstuvwxyz0123456789":
    _KEYS[letter] = ord(letter.upper())


class Driver:
    """The real mouse and keyboard. Tests replace it with one that records what was asked."""

    def foreground(self):
        from neo.winos import windows

        return windows.active_window()

    def type_text(self, text: str) -> None:
        user32 = ctypes.windll.user32
        for ch in text:
            code = ord(ch)
            for flags in (0x0004, 0x0004 | 0x0002):               # KEYEVENTF_UNICODE, then key up
                self._send_unicode(user32, code, flags)
            time.sleep(0.01)

    @staticmethod
    def _send_unicode(user32, code: int, flags: int) -> None:
        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_void_p)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        item = INPUT(1, _U(ki=KEYBDINPUT(0, code, flags, 0, None)))
        user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(INPUT))

    def press(self, combo: str) -> None:
        user32 = ctypes.windll.user32
        keys = [part.strip().lower() for part in combo.split("+")]
        codes = []
        for key in keys:
            if key not in _KEYS:
                raise AutomationError(f"I don't know the key '{key}'")
            codes.append(_KEYS[key])
        for code in codes:
            user32.keybd_event(code, 0, 0, 0)
        for code in reversed(codes):
            user32.keybd_event(code, 0, 2, 0)

    def click(self, window, x: int, y: int) -> None:
        from neo.winos import windows

        left, top, width, height = windows.rect_of(window)
        if not (0 <= x < width and 0 <= y < height):
            raise AutomationError("that click is outside the window")
        user32 = ctypes.windll.user32
        user32.SetCursorPos(left + x, top + y)
        user32.mouse_event(0x0002, 0, 0, 0, 0)
        user32.mouse_event(0x0004, 0, 0, 0, 0)

    def kill_key_down(self) -> bool:
        return bool(ctypes.windll.user32.GetAsyncKeyState(VK_PAUSE) & 0x8000) if sys.platform == "win32" else False


class UiAutomation:
    def __init__(self, approved: dict[str, ApprovedApp], driver: Driver | None = None, audit=None, pause: float = 0.05):
        self.approved = dict(approved)                     # a copy: nothing can add to it while NEO runs
        self.driver = driver or Driver()
        self.audit = audit
        self.pause = pause

    def check_app(self, name: str) -> ApprovedApp:
        app = self.approved.get(name.strip().lower())
        if app is None:
            allowed = ", ".join(sorted(self.approved)) or "none yet (add one in neo/config.py)"
            raise AutomationError(f"I'm not approved to control {name}. Approved apps: {allowed}")
        return app

    def plan(self, name: str, actions: list[Action]) -> str:
        """The dry run: exactly what would happen, in order."""
        self.check_app(name)
        self._limit(actions)
        return "\n".join(f"{i}. {a.describe()}" for i, a in enumerate(actions, 1))

    @staticmethod
    def _limit(actions: list[Action]) -> None:
        if not actions:
            raise AutomationError("there is nothing to do")
        if len(actions) > MAX_ACTIONS:
            raise AutomationError(f"I won't do more than {MAX_ACTIONS} actions at once")

    def _in_front(self, app: ApprovedApp):
        window = self.driver.foreground()
        if window is None or window.process.lower() != app.process.lower() or (app.title_contains and app.title_contains.lower() not in window.title.lower()):
            return None
        return window

    def run(self, name: str, actions: list[Action], control: JobControl | None = None) -> int:
        """Do the actions inside the approved app. Returns how many were done. Raises AutomationError if anything looks wrong."""
        app = self.check_app(name)
        self._limit(actions)
        control = control or JobControl()
        done = 0
        for action in actions:
            if self.driver.kill_key_down():
                raise AutomationError(f"stopped by the kill key after {done} actions")
            try:
                control.checkpoint()
            except Cancelled:
                raise AutomationError(f"stopped after {done} actions") from None
            window = self._in_front(app)
            if window is None:
                raise AutomationError(f"{name} is not the window in front, so I stopped after {done} actions without touching anything else")
            if SENSITIVE_TITLE.search(window.title):
                raise AutomationError("that window looks like a sign-in or payment page, so I won't type into it")
            if self.audit:
                self.audit.record("ui_action", app=name, action=action.kind, detail=action.describe()[:80])
            if action.kind == "type":
                # Check the approved window before every character, not only before the action: if focus
                # moves in the middle of a sentence, the rest must not be typed into whatever is in front now.
                for index, ch in enumerate(action.value):
                    if index and self._in_front(app) is None:
                        raise AutomationError(f"{name} lost the window in front after typing {index} characters, so I stopped there")
                    self.driver.type_text(ch)
            elif action.kind == "key":
                self.driver.press(action.value)
            elif action.kind == "click":
                self.driver.click(window, action.x, action.y)
            elif action.kind == "wait":
                time.sleep(min(float(action.value or 0), 5.0))
            else:
                raise AutomationError(f"I don't know the action '{action.kind}'")
            done += 1
            time.sleep(self.pause)
        return done


class KillKey:
    """Watches the Pause/Break key. When it is pressed, everything registered with `stand_down` stops. Runs only while automation does."""

    def __init__(self, stand_down, driver: Driver | None = None, interval: float = 0.05):
        self.stand_down, self.driver, self.interval = stand_down, driver or Driver(), interval
        self._stop = threading.Event()
        self.fired = False

    def start(self) -> None:
        def watch():
            while not self._stop.wait(self.interval):
                if self.driver.kill_key_down():
                    self.fired = True
                    self.stand_down()
                    return

        threading.Thread(target=watch, name="kill-key", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
