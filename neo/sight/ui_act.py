"""Reading and acting on what is on the screen through Windows' accessibility interface (UI Automation): any window, any dialog,
any web page in your own browser. "Select Notepad", "open it with Notepad", "click Just once", "what are my options", "read
this page", "click Sign in".

Where it looks: the window in front first, then the next windows down (so a dialog like "Select an app to open this file" is found
even when you spoke to NEO in its console). Terminals are skipped: that is where NEO itself runs.

What it does: a list entry is selected, a button or link is pressed (Invoke), and only if neither works is the control clicked with
the mouse at its centre. "Open it with Notepad" selects Notepad and then presses the dialog's "Just once" / "OK" / "Open" button.

Safety: controls whose names mean deleting, paying, sending, signing out, installing or granting permission are never pressed
without your yes (the tool's question). Nothing is typed. Every press is in the audit log.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

CLICKABLE = {"Button", "ListItem", "MenuItem", "Hyperlink", "TabItem", "CheckBox", "RadioButton", "TreeItem", "DataItem", "SplitButton",
             "Text", "Image", "Custom", "Group"}
_SKIP_PROCESSES = {"windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "python.exe", "openconsole.exe",
                   "nvidia overlay.exe", "textinputhost.exe", "shellexperiencehost.exe", "searchhost.exe", "startmenuexperiencehost.exe"}
_SKIP_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}
RISKY = re.compile(r"\b(?:delete|remove|uninstall|format|erase|wipe|buy|pay|purchase|order|checkout|place order|send|submit|transfer|"
                   r"sign out|log ?out|reset|discard|don'?t save|overwrite|replace|install|allow|grant|accept|agree|confirm|yes|subscribe|"
                   r"unsubscribe|post|publish|share|block|report|empty)\b", re.I)
CONFIRM_BUTTONS = ("just once", "ok", "open", "select", "continue", "done", "apply")


@dataclass
class Control:
    name: str
    kind: str
    window: str              # title of the window it is in
    wrapper: object = None   # the pywinauto wrapper (None in tests)


@dataclass
class TopWindow:
    hwnd: int
    title: str
    process: str
    minimized: bool = False


def _uia_top_windows() -> list[TopWindow]:
    """Top-level windows in on-top order, untitled dialogs included ("Select an app to open this file" has no window title)."""
    import psutil
    from pywinauto import Desktop

    out = []
    for window in Desktop(backend="uia").windows():
        try:
            info = window.element_info
            if not info.visible or info.class_name in _SKIP_CLASSES:
                continue
            try:
                process = psutil.Process(info.process_id).name()
            except Exception:
                process = ""
            out.append(TopWindow(info.handle, info.name or info.class_name or "a dialog", process))
        except Exception:
            continue
    return out


def _candidate_windows(limit: int = 4, windows=None):
    if windows is None:
        windows = _uia_top_windows()
    chosen = []
    for window in windows:
        if window.minimized or (window.process or "").lower() in _SKIP_PROCESSES:
            continue
        chosen.append(window)
        if len(chosen) >= limit:
            break
    return chosen


def controls(windows=None, limit_windows: int = 3, max_items: int = 400, max_seconds: float = 3.0) -> list[Control]:
    """Named controls in the top windows, the window in front first."""
    from pywinauto import Desktop

    found: list[Control] = []
    began = time.monotonic()
    for window in _candidate_windows(limit_windows, windows):
        try:
            root = Desktop(backend="uia").window(handle=window.hwnd)
            items = root.descendants()
        except Exception:
            continue
        for count, item in enumerate(items):
            if count >= max_items or time.monotonic() - began > max_seconds:
                break
            try:
                info = item.element_info
                name = " ".join((info.name or "").split())
                if not name or len(name) > 120 or info.control_type not in CLICKABLE or not info.visible:
                    continue
                rect = info.rectangle
                if rect.width() <= 0 or rect.height() <= 0:
                    continue
                found.append(Control(name, info.control_type, window.title, item))
            except Exception:
                continue
    return found


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split())


def best_match(items: list[Control], query: str) -> Control | None:
    """The control the owner named: exact name, then starts-with, then all words; clickable kinds before plain text."""
    want = _norm(re.sub(r"\b(?:the|button|option|link|entry|item|tab|app|application)\b", " ", query, flags=re.I))
    if not want:
        return None
    rank = {"Button": 0, "ListItem": 0, "MenuItem": 0, "Hyperlink": 1, "TabItem": 1, "CheckBox": 1, "RadioButton": 1, "TreeItem": 1,
            "DataItem": 1, "SplitButton": 0, "Text": 3, "Image": 4, "Custom": 2, "Group": 3}
    scored = []
    for order, item in enumerate(items):
        name = _norm(item.name)
        if name == want:
            tier = 0
        elif name.startswith(want + " ") or name.startswith(want):
            tier = 1
        elif all(w in name.split() for w in want.split()):
            tier = 2
        elif want in name:
            tier = 3
        else:
            continue
        scored.append((tier, rank.get(item.kind, 5), order, item))
    return min(scored, key=lambda s: s[:3])[3] if scored else None


def press(control: Control) -> str:
    """Select, invoke or click the control. Returns how."""
    w = control.wrapper
    if control.kind in ("ListItem", "TreeItem", "DataItem", "TabItem"):
        try:
            w.select()
            return "selected"
        except Exception:
            pass
    try:
        w.invoke()
        return "pressed"
    except Exception:
        pass
    if control.kind in ("CheckBox",):
        try:
            w.toggle()
            return "toggled"
        except Exception:
            pass
    w.click_input()
    return "clicked"


def summary(items: list[Control], limit: int = 14) -> tuple[str, str]:
    """(shown, spoken): what the window in front offers."""
    if not items:
        return "I can't see any buttons or options on the screen.", "I can't see any buttons or options on the screen."
    window = items[0].window
    options = [c.name for c in items if c.kind in ("ListItem", "RadioButton", "TreeItem", "DataItem") and c.window == window]
    buttons = [c.name for c in items if c.kind in ("Button", "SplitButton", "MenuItem", "Hyperlink", "TabItem") and c.window == window]
    text = [c.name for c in items if c.kind == "Text" and c.window == window and len(c.name) > 12]
    seen: set = set()
    options = [o for o in options if not (o in seen or seen.add(o))][:limit]
    buttons = [b for b in buttons if not (b in seen or seen.add(b))][:limit]
    shown = [f"In '{window}':"]
    if text:
        shown.append("Says: " + " | ".join(text[:4]))
    if options:
        shown.append("Options: " + ", ".join(options))
    if buttons:
        shown.append("Buttons: " + ", ".join(buttons))
    spoken = f"{window}." + (f" {text[0]}." if text else "") + (f" Options: {', '.join(options[:8])}." if options else "") \
        + (f" Buttons: {', '.join(buttons[:6])}." if buttons else "") + " Say select, or click, and the name."
    return "\n".join(shown), spoken
