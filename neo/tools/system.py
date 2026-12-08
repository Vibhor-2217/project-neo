"""Everyday assistant tools: timers, notes, volume, battery, web, screen.

These need no folder or app arguments, so the safety layer treats them by risk
level only. Anything that changes the machine (lock the screen, delete notes)
is "medium" and asks for a confirmation first.
"""

import ctypes
import re
import subprocess
import sys
import time
import urllib.parse
import webbrowser
from pathlib import Path

from neo import ledger, outcome
from neo.config import Settings
from neo.scheduler import Scheduler, format_duration
from neo.tools import Tool, ToolError

MAX_TIMER_SECONDS = 24 * 3600
MAX_NOTE_CHARS = 500

# Windows virtual-key codes for the media keys.
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
VK_LWIN, VK_SNAPSHOT = 0x5B, 0x2C
VK_MEDIA_NEXT, VK_MEDIA_PREV, VK_MEDIA_PLAY_PAUSE = 0xB0, 0xB1, 0xB3
MEDIA_KEYS = {"pause": VK_MEDIA_PLAY_PAUSE, "play": VK_MEDIA_PLAY_PAUSE, "next": VK_MEDIA_NEXT, "previous": VK_MEDIA_PREV}
VOLUME_STEP_PERCENT = 2  # one volume key press moves the Windows volume by 2%


# ---- thin wrappers around Windows. Tests replace these, so no test touches the real machine.

# Windows keeps one "media session" per app that is playing (Spotify, Media Player, a browser tab with a video). Reading them tells
# NEO whether the pause or skip key did anything. Output: one line per session, "status|title".
_MEDIA_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
$mgrType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime]
$propType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties,Windows.Media.Control,ContentType=WindowsRuntime]
$mgr = Await ($mgrType::RequestAsync()) $mgrType
foreach ($s in $mgr.GetSessions()) {
    $props = Await ($s.TryGetMediaPropertiesAsync()) $propType
    "{0}|{1}" -f $s.GetPlaybackInfo().PlaybackStatus, $props.Title
}
"END"
"""


def _media_state() -> list[tuple[str, str]] | None:
    """[(status, title)] for every media session Windows knows about ([] if nothing is playing or paused), or None if it cannot be read."""
    import subprocess
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _MEDIA_SCRIPT],
                                capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if not lines or lines[-1] != "END":
        return None
    return [tuple(line.split("|", 1)) if "|" in line else (line, "") for line in lines[:-1]]


_PLAYERS = {"spotify", "vlc", "wmplayer", "music.ui", "microsoft.media.player", "itunes", "musicbee", "aimp", "foobar2000", "mpc-hc64",
            "chrome", "msedge", "firefox", "brave", "opera"}


def _player_running() -> bool:
    """Is a music player or a browser (which may be playing a video) running? The media keys need one to act on."""
    try:
        import psutil
        return any((p.info["name"] or "").lower().removesuffix(".exe") in _PLAYERS for p in psutil.process_iter(["name"]))
    except Exception:
        return True                                        # cannot tell: say nothing extra


def _key_press(vk: int, times: int = 1) -> None:
    import ctypes
    user32 = ctypes.windll.user32
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)   # key down
        user32.keybd_event(vk, 0, 2, 0)   # key up


def _key_combo(*vks: int) -> None:
    import ctypes
    user32 = ctypes.windll.user32
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)


def _power_status() -> tuple[int, int]:
    """Returns (plugged_in: 0/1/255, battery_percent: 0-100 or 255 for unknown)."""
    import ctypes

    class PowerStatus(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                    ("saver", ctypes.c_ubyte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]

    status = PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise ToolError("could not read the battery")
    return status.ac, status.percent


def _lock_workstation() -> None:
    import ctypes
    ctypes.windll.user32.LockWorkStation()


def _open_url(url: str) -> None:
    webbrowser.open_new_tab(url)


def _youtube_first(query: str) -> tuple[str, str] | None:
    """The first video YouTube lists for a search: (video id, title), or None. One request, recorded by the privacy ledger."""
    import json
    import urllib.request
    request = urllib.request.Request("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query),
                                     headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    try:
        page = urllib.request.urlopen(request, timeout=6).read().decode("utf-8", "replace")
    except Exception:        # offline, blocked by --offline, or YouTube changed: the caller falls back to the results page
        return None
    found = re.search(r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', page)
    if not found:
        return None
    try:
        title = json.loads('"' + found.group(2) + '"')
    except ValueError:
        title = found.group(2)
    return found.group(1), title


def _windows_only() -> None:
    if sys.platform != "win32":
        raise ToolError("this feature is only available on Windows")


def build_system_tools(settings: Settings, scheduler: Scheduler | None) -> list[Tool]:
    notes_file = Path(settings.data_dir) / "notes.txt"
    media_seen: dict = {}              # what media_control saw the player do, passed on to its outcome check

    # ---- timers and reminders -------------------------------------------------
    def set_timer(seconds, label: str = "", kind: str = "timer") -> str:
        if scheduler is None:
            raise ToolError("timers are not available")
        try:
            seconds = int(float(seconds))
        except (TypeError, ValueError):
            raise ToolError("I didn't understand how long")
        if not 1 <= seconds <= MAX_TIMER_SECONDS:
            raise ToolError("I can set timers from 1 second up to 24 hours")
        scheduler.add(seconds, label, kind)
        duration = format_duration(seconds)
        if kind == "reminder" and label:
            return f"Okay, I'll remind you to {label} in {duration}."
        if kind == "alarm":
            return f"Alarm set for {label or 'later'}, in {duration}."
        return f"Timer set for {duration}."

    def list_timers() -> str:
        if scheduler is None:
            raise ToolError("timers are not available")
        items = scheduler.pending()
        if not items:
            return "You have no timers running."
        now = scheduler.clock()
        lines = []
        for t in items:
            what = t.label or t.kind
            lines.append(f"{what}: {format_duration(t.due - now)} left")
        return "\n".join(lines)

    def cancel_timers() -> str:
        if scheduler is None:
            raise ToolError("timers are not available")
        count = scheduler.cancel_all()
        return f"Cancelled {count} timer{'s' if count != 1 else ''}." if count else "You have no timers to cancel."

    # ---- notes ------------------------------------------------------------------
    def add_note(text: str) -> str:
        text = re.sub(r"\s+", " ", str(text)).strip()
        if not text:
            raise ToolError("what should I write down?")
        notes_file.parent.mkdir(parents=True, exist_ok=True)
        with notes_file.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M')} | {text[:MAX_NOTE_CHARS]}\n")
        return f"Noted: {text[:MAX_NOTE_CHARS]}"

    def read_notes() -> str:
        if not notes_file.exists():
            return "You have no notes yet."
        lines = [line.rstrip("\n") for line in notes_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not lines:
            return "You have no notes yet."
        shown = [line.split(" | ", 1)[-1] for line in lines[-10:]]
        count = len(lines)
        header = f"You have {count} note{'s' if count != 1 else ''}."
        return header + "\n" + "\n".join(f"- {s}" for s in shown)

    def clear_notes() -> str:
        if notes_file.exists():
            old = notes_file.read_text(encoding="utf-8")
            if old.strip():
                notes_file.with_suffix(notes_file.suffix + ".bak").write_text(old, encoding="utf-8")
            notes_file.write_text("", encoding="utf-8")
        return "Your notes are cleared. Say restore my notes if you want them back."

    def restore_notes() -> str:
        bak = notes_file.with_suffix(notes_file.suffix + ".bak")
        if not bak.exists() or not bak.read_text(encoding="utf-8").strip():
            raise ToolError("there is no cleared notes backup to restore")
        text = bak.read_text(encoding="utf-8")
        notes_file.parent.mkdir(parents=True, exist_ok=True)
        notes_file.write_text(text, encoding="utf-8")
        count = sum(1 for line in text.splitlines() if line.strip())
        return f"Restored {count} note{'s' if count != 1 else ''}."

    def _note_lines() -> list[str]:
        if not notes_file.exists():
            return []
        return [line.rstrip("\n") for line in notes_file.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _find_note_index(query: str) -> int:
        lines = _note_lines()
        if not lines:
            raise ToolError("you have no notes to delete")
        q = str(query or "last").strip().lower()
        if q in ("", "last", "latest", "recent", "that", "it", "the"):
            return len(lines) - 1
        for i in range(len(lines) - 1, -1, -1):
            if q in lines[i].lower():
                return i
        raise ToolError(f"I couldn't find a note mentioning '{query}'")

    def _delete_note_question(query: str = "last") -> str:
        try:
            lines = _note_lines()
            idx = _find_note_index(query)
            text = lines[idx].split(" | ", 1)[-1]
            return f"Delete the note '{text[:80]}'?"
        except ToolError:
            return "Delete that note?"

    def delete_note(query: str = "last") -> str:
        lines = _note_lines()
        idx = _find_note_index(query)
        removed = lines.pop(idx).split(" | ", 1)[-1]
        notes_file.with_suffix(notes_file.suffix + ".bak").write_text(notes_file.read_text(encoding="utf-8"), encoding="utf-8")
        notes_file.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
        return f"Deleted the note: {removed}"

    def find_notes(query: str) -> str:
        q = str(query or "").strip()
        if not q:
            return read_notes()
        lines = [line.split(" | ", 1)[-1] for line in _note_lines() if q.lower() in line.lower()]
        if not lines:
            return f"I didn't find any notes mentioning {q}."
        header = f"I found {len(lines)} note{'s' if len(lines) != 1 else ''} mentioning {q}."
        return header + "\n" + "\n".join(f"- {s}" for s in lines[-10:])

    # ---- brightness (Windows WMI, laptop built-in displays) ---------------------
    def _wmi_brightness(level: int | None = None) -> int:
        _windows_only()
        if level is None:
            cmd = "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop | Select-Object -First 1).CurrentBrightness"
        else:
            lvl = max(0, min(100, int(level)))
            cmd = f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods -ErrorAction Stop | Select-Object -First 1).WmiSetBrightness(1, {lvl}); {lvl}"
        res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                             capture_output=True, text=True, timeout=8)
        if res.returncode != 0 or not res.stdout.strip().isdigit():
            raise ToolError("this display does not let Windows change its brightness (external monitors usually use their own buttons)")
        return int(res.stdout.strip().splitlines()[-1])

    def set_brightness(action: str = "status", level: int | None = None, step: int = 15) -> str:
        action = str(action or "status").lower()
        if level is not None:
            lvl = _wmi_brightness(max(0, min(100, int(level))))
            return f"Brightness set to {lvl} percent."
        current = _wmi_brightness(None)
        if action == "status":
            return f"Screen brightness is at {current} percent."
        target = max(5, min(100, current + (step if action == "up" else -step)))
        lvl = _wmi_brightness(target)
        return f"Brightness {'up' if action == 'up' else 'down'} to {lvl} percent."

    # ---- clipboard (instant Win32 read, always secret-checked) ------------------
    def _clipboard_text() -> str:
        _windows_only()
        CF_UNICODETEXT = 13
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        user32.GetClipboardData.restype = ctypes.c_void_p
        if not user32.OpenClipboard(0):
            raise ToolError("the clipboard is busy right now")
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

    def read_clipboard() -> str:
        text = _clipboard_text().strip()
        if not text:
            return "Your clipboard has no text right now."
        from neo.core.secret_sniff import find_secrets
        why = find_secrets(text, "clipboard")
        if why:
            raise ToolError(f"Blocked: your clipboard looks like it holds a password or key ({why}), so I won't read it aloud")
        snippet = text[:600] + ("..." if len(text) > 600 else "")
        return f"On your clipboard:\n{snippet}"

    def save_clipboard_note() -> str:
        text = _clipboard_text().strip()
        if not text:
            raise ToolError("your clipboard has no text to save")
        from neo.core.secret_sniff import find_secrets
        why = find_secrets(text, "clipboard")
        if why:
            raise ToolError(f"Blocked: your clipboard looks like it holds a password or key ({why}), so I won't save it as a note")
        return add_note(text[:MAX_NOTE_CHARS])

    def focus_session(minutes: int = 25, label: str = "focus session") -> str:
        mins = max(1, min(180, int(minutes)))
        clean_label = re.sub(r"\s+", " ", str(label or "focus session")).strip()[:80]
        scheduler.add(mins * 60, clean_label, "timer")
        return f"Focus session started for {mins} minute{'s' if mins != 1 else ''}. I'll let you know when time is up."

    def _clear_question() -> str:
        try:
            count = sum(1 for line in notes_file.read_text(encoding="utf-8").splitlines() if line.strip())
        except OSError:
            count = 0
        if count == 0:
            return "Clear your notes? There are none saved right now."
        return f"Clear all {count} of your notes? This deletes every note, not just one." if count != 1 else "Clear your one note?"

    # ---- volume -----------------------------------------------------------------
    def set_volume(action: str = "up", steps: int = 5, level: int | None = None) -> str:
        _windows_only()
        action = str(action).lower()
        if level is not None:
            level = max(0, min(100, int(level)))
            _key_press(VK_VOLUME_DOWN, 50)                       # all the way down
            _key_press(VK_VOLUME_UP, round(level / VOLUME_STEP_PERCENT))
            return f"Volume set to about {level} percent."
        steps = max(1, min(25, int(steps)))
        if action == "up":
            _key_press(VK_VOLUME_UP, steps)
            return "Volume up."
        if action == "down":
            _key_press(VK_VOLUME_DOWN, steps)
            return "Volume down."
        if action == "mute":
            _key_press(VK_VOLUME_MUTE, 1)  # this key only toggles, so "mute" on a muted laptop unmutes it
            return "Muted."
        if action == "unmute":
            # Windows unmutes on any volume key press. One step up and one down leaves the level
            # unchanged, and unlike the mute key it can never mute by accident.
            _key_press(VK_VOLUME_UP, 1)
            _key_press(VK_VOLUME_DOWN, 1)
            return "Unmuted."
        raise ToolError(f"I don't know the volume action '{action}'")

    # ---- machine ----------------------------------------------------------------
    def battery() -> str:
        _windows_only()
        plugged, percent = _power_status()
        if percent == 255:
            return "I can't find a battery. This looks like a desktop computer."
        power = "plugged in" if plugged == 1 else "on battery"
        return f"Battery is at {percent} percent, {power}."

    def _youtube_tab():
        """The YouTube tab already open in the owner's browser, or None (also None when that cannot be checked)."""
        if sys.platform != "win32":
            return None
        try:
            from neo.sight import browser_control
            return browser_control.youtube_window()
        except Exception:
            return None

    def media_control(action: str = "pause") -> str:
        _windows_only()
        key = MEDIA_KEYS.get(str(action).lower())
        if key is None:
            raise ToolError(f"I don't know the media action '{action}'")
        act = str(action).lower()
        if _youtube_tab() is not None:                     # YouTube in the browser: its own keys are reliable; media keys often are not
            from neo.sight import browser_control
            from neo.sight.page_text import PageError
            try:
                said = browser_control.youtube_control(act)
                media_seen.update(ok=not said.startswith("Sent"), detail=said)
                return said
            except PageError:
                pass
        before = _media_state()
        if before == [] and act in ("pause", "next", "previous"):
            return "Nothing is playing, so there is nothing to " + ("pause." if act == "pause" else "skip.")
        _key_press(key)
        if before is not None:                              # Windows can say what the player did, so say that
            time.sleep(0.7)
            after = _media_state() or []
            if after:
                status, title = after[0]
                name = f" {title}" if title else ""
                if act == "pause":
                    if status == "Paused":
                        media_seen.update(ok=True, detail=f"player reports Paused{name}")
                        return f"Paused{name}."
                    failure = "Sent the pause key, but it still looks like it is playing."
                    media_seen.update(ok=False, detail=f"player still reports {status}", failure=failure)
                    return failure
                if act in ("next", "previous"):
                    old_title = before[0][1] if before else ""
                    if title and title != old_title:
                        media_seen.update(ok=True, detail=f"track changed from '{old_title}' to '{title}'")
                        return f"Skipped. Now:{name}."
                    failure = f"Sent the {'next' if act == 'next' else 'previous'} track key, but the track did not change."
                    media_seen.update(ok=False, detail=f"track still '{title}'", failure=failure)
                    return failure
                if act == "play" and status == "Playing":
                    media_seen.update(ok=True, detail=f"player reports Playing{name}")
        # The key is sent to whatever listens to media keys. When NEO cannot see a result, it reports the key press only.
        sent = {"pause": "Sent the pause key.", "play": "Sent the play key.", "next": "Sent the next track key.",
                "previous": "Sent the previous track key."}[str(action).lower()]
        return sent if _player_running() else sent + " I can't see a music player or browser running, so nothing may have happened."

    def lock_screen() -> str:
        _windows_only()
        _lock_workstation()
        return "Locking your screen."

    def screenshot() -> str:
        _windows_only()
        _key_combo(VK_LWIN, VK_SNAPSHOT)  # Windows saves it to Pictures\Screenshots
        return "Screenshot taken. It is saved in your Pictures, Screenshots folder."

    # ---- web --------------------------------------------------------------------
    def web_search(query: str) -> str:
        query = re.sub(r"[\x00-\x1f]", " ", str(query)).strip()[:200]
        if not query:
            raise ToolError("what should I search for?")
        _open_url("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))
        ledger.handed_over("https://www.google.com/search", "browser")
        return f"Opened a Google search for {query}. I can't see the results from here."

    def open_website(site: str) -> str:
        url = settings.sites.get(str(site).lower().strip())
        if url is None:
            raise ToolError(f"'{site}' is not on my website list")
        _open_url(url)
        ledger.handed_over(url, "browser")
        return f"Opening {site}."

    def play_video(query: str) -> str:
        query = re.sub(r"[\x00-\x1f]", " ", str(query)).strip()[:150]
        if not query:
            raise ToolError("what should I play?")
        if _youtube_tab() is not None:                     # use the YouTube tab that is open: search there, play the first result
            from neo.sight import browser_control
            from neo.sight.page_text import PageError
            try:
                said = browser_control.youtube_search_here(query, play_first=True)
                ledger.handed_over("https://www.youtube.com/results", "browser")
                return said
            except PageError:
                pass
        first = _youtube_first(query)
        if first:
            video, title = first
            url = f"https://www.youtube.com/watch?v={video}"
            _open_url(url)
            ledger.handed_over(url, "browser")
            return f"Playing {title} on YouTube."
        url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
        _open_url(url)
        ledger.handed_over("https://www.youtube.com/results", "browser")
        return f"I couldn't pick a video myself, so I opened YouTube's results for {query}. Click the one you want."

    def youtube_search(query: str) -> str:
        query = re.sub(r"[\x00-\x1f]", " ", str(query)).strip()[:150]
        if not query:
            raise ToolError("what should I search YouTube for?")
        if _youtube_tab() is not None:
            from neo.sight import browser_control
            from neo.sight.page_text import PageError
            try:
                said = browser_control.youtube_search_here(query)
                ledger.handed_over("https://www.youtube.com/results", "browser")
                return said
            except PageError:
                pass
        _open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query))
        ledger.handed_over("https://www.youtube.com/results", "browser")
        return f"Requested YouTube results for {query}. When the list is visible, say 'play the first video'."

    return [
        Tool("set_timer", "Set a timer, alarm or reminder.",
             {"seconds": "how long, in seconds", "label": "what to say when it ends", "kind": "timer, reminder or alarm"},
             "low", set_timer, verify=lambda args: outcome.timer_added(scheduler)),
        Tool("list_timers", "Say which timers are running.", {}, "low", list_timers),
        Tool("cancel_timers", "Cancel all timers.", {}, "low", cancel_timers),
        Tool("add_note", "Save a short note.", {"text": "the note"}, "low", add_note,
             verify=lambda args: outcome.note_written(notes_file, re.sub(r"\s+", " ", str(args.get("text", ""))).strip()[:MAX_NOTE_CHARS])),
        Tool("read_notes", "Read back the saved notes.", {}, "low", read_notes),
        Tool("find_notes", "Search your saved notes for a word or topic.", {"query": "what to look for"}, "low", find_notes),
        Tool("delete_note", "Delete one saved note (the last note, or the one matching a word).",
             {"query": "word in the note, or 'last'"}, "medium", delete_note,
             ask=lambda args: _delete_note_question(args.get("query", "last"))),
        Tool("clear_notes", "Delete all saved notes.", {}, "medium", clear_notes, ask=lambda args: _clear_question()),
        Tool("restore_notes", "Restore notes from the backup made before the last clear or delete.", {}, "low", restore_notes),
        Tool("set_brightness", "Check or change laptop screen brightness.",
             {"action": "status, up or down", "level": "optional exact percent 0-100"}, "low", set_brightness),
        Tool("read_clipboard", "Read text currently on the clipboard (blocks passwords and keys).", {}, "low", read_clipboard),
        Tool("save_clipboard_note", "Save the current clipboard text as a note (blocks passwords and keys).", {}, "low", save_clipboard_note),
        Tool("focus_session", "Start a timed focus / Pomodoro session.",
             {"minutes": "how many minutes (default 25)", "label": "what you are focusing on"}, "low", focus_session),
        Tool("set_volume", "Change the computer volume.",
             {"action": "up, down, mute or unmute", "steps": "how many steps", "level": "exact percent"}, "low", set_volume,
             verify=lambda args: outcome.volume_changed(args.get("action", "up"), args.get("level"))),
        Tool("battery", "Report the battery level.", {}, "low", battery),
        Tool("media_control", "Pause, play, or skip the music or video that is playing.",
             {"action": "pause, play, next or previous"}, "low", media_control, verify=lambda args: outcome.reported(media_seen)),
        Tool("lock_screen", "Lock the computer screen.", {}, "medium", lock_screen),
        Tool("screenshot", "Take a screenshot.", {}, "low", screenshot, verify=lambda args: outcome.screenshot_saved()),
        Tool("web_search", "Search the web in the browser.", {"query": "what to search for"}, "low", web_search,
             verify=lambda args: outcome.browser_page(str(args.get("query", ""))[:200], f"a search for {args.get('query', '')}")),
        Tool("open_website", "Open a website from the allowed list.", {"site": "site name, e.g. youtube"}, "low", open_website,
             verify=lambda args: outcome.browser_page(str(args.get("site", "")), str(args.get("site", "the site")))),
        Tool("play_video", "Find a video or music on YouTube and start playing it, e.g. a song, a trailer, or relaxing music.",
             {"query": "what to play"}, "low", play_video,
             verify=lambda args: outcome.browser_page("youtube", f"YouTube playing {args.get('query', '')}")),
        Tool("youtube_search", "Open YouTube's search results for something (does not pick or play a video).",
             {"query": "what to search for"}, "low", youtube_search,
             verify=lambda args: outcome.browser_page("youtube", f"YouTube results for {args.get('query', '')}")),
    ]
