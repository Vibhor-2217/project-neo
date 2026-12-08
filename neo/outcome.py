"""Checking that an action really happened, before NEO says it did.

A tool that changes something on the computer can carry a `verify` function. The orchestrator calls `verify(args)` just before the
tool runs: it may look at the machine first (which windows are open, which timers exist) and returns a probe. Right after the tool
returns, the orchestrator calls the probe, which looks again and returns `Evidence`:

    ok=True    the result is there (a window for the folder is open, the note line is in the file)
    ok=False   it is not: NEO must not say "done"
    ok=None    this case cannot be checked (NEO keeps its normal answer, and the audit log says "not verified")

Reads: the list of visible windows (titles and program names only, never their contents), the notes file, the timer list, the
task file, the remembered facts, whether a trashed path still exists, the
master volume level and mute state, the names of files in the Screenshots folder and in the folders a file was copied, moved or
renamed in, whether a window is minimised, maximised or where it is, and the text of the one box NEO just typed into.
Writes: nothing.

`ENABLED` turns the checks that look at the machine (windows, volume, screenshots, typed text) off for the automated tests that
fake those (see tests/conftest.py). The running assistant always has it on. File checks always run: they only read files.
"""

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ENABLED = True

FOLDER_WAIT_S = 4.0       # Explorer usually shows a new window within 0.3 to 1.5 s
FILE_WAIT_S = 8.0         # a PDF reader or Word can take several seconds to start
APP_WAIT_S = 6.0
PAGE_WAIT_S = 8.0         # a browser tab gets its page title once the page starts loading
SCREENSHOT_WAIT_S = 4.0
WINDOW_WAIT_S = 2.0
VOLUME_WAIT_S = 1.5
SNAP_TOLERANCE_PX = 24    # window frames and shadows can make a snapped window a few pixels off the half
POLL_S = 0.15
BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "iexplore"}


@dataclass(frozen=True)
class Evidence:
    ok: bool | None
    detail: str               # what was found or not found, for the audit log ("window 'PROJECT NEO - File Explorer' (explorer.exe)")
    failure: str = ""         # the sentence to say when ok is False


def _windows():
    from neo.winos.windows import list_windows    # imported late: tests replace `list_windows` below
    return list_windows()


def _volume():
    from neo.winos.readback import read_volume
    return read_volume()


def _screenshots_folder():
    from neo.winos.readback import screenshots_folder
    return screenshots_folder()


def _window_shape(hwnd: int):
    """(placement, rect, work area) of a window: ("normal", (x, y, w, h), (x, y, w, h))."""
    from neo.winos import windows
    window = windows.Window(hwnd, "", 0, "")
    return windows.placement(window), windows.rect_of(window), windows.work_area(hwnd)


def _focused_text():
    from neo.winos.readback import focused_value
    return focused_value()


list_windows: Callable[[], list] = _windows
read_volume: Callable[[], tuple[int, bool] | None] = _volume              # (percent 0-100, muted) or None if it cannot be read
screenshots_folder: Callable[[], Path | None] = _screenshots_folder
window_shape: Callable[[int], tuple] = _window_shape
focused_text: Callable[[], str | None] = _focused_text                     # the text in the box that has the keyboard, or None
clock: Callable[[], float] = time.monotonic
sleep: Callable[[float], None] = time.sleep


def wait_for(found: Callable[[], object], seconds: float) -> object:
    """Call `found()` until it returns something truthy or the time is up. Returns the last value."""
    deadline = clock() + seconds
    value = found()
    while not value and clock() < deadline:
        sleep(POLL_S)
        value = found()
    return value


def _proc(window) -> str:
    return (window.process or "").lower().removesuffix(".exe")


def _title_names(title: str, name: str) -> bool:
    """Explorer titles a window "PROJECT NEO" or "PROJECT NEO - File Explorer" (or the full path, if that option is on)."""
    title, name = title.strip().lower(), name.strip().lower()
    return bool(name) and (title == name or title.startswith(name + " - "))


def folder_window(path: str) -> Callable[[], Evidence]:
    folder = Path(path)

    def probe() -> Evidence:
        if not ENABLED:
            return Evidence(None, "window checks are off")

        def look():
            return [w for w in list_windows() if _proc(w) == "explorer"
                    and (_title_names(w.title, folder.name or str(folder)) or _title_names(w.title, str(folder)))]

        seen = wait_for(look, FOLDER_WAIT_S)
        if seen:
            return Evidence(True, f"window '{seen[0].title}' ({seen[0].process})")
        return Evidence(False, f"no Explorer window titled '{folder.name}' after {FOLDER_WAIT_S:.0f} s",
                        f"I asked Windows to open {folder.name}, but I can't see a window for it, so I can't say it opened.")
    return probe


def file_window(path: str) -> Callable[[], Evidence]:
    file = Path(path)

    def probe() -> Evidence:
        if not ENABLED:
            return Evidence(None, "window checks are off")
        if len(file.stem) < 3:
            return Evidence(None, "file name too short to find its window safely")
        wanted = (file.name.lower(), file.stem.lower())

        def look():
            return [w for w in list_windows() if any(part in w.title.lower() for part in wanted)]

        seen = wait_for(look, FILE_WAIT_S)
        if seen:
            return Evidence(True, f"window '{seen[0].title}' ({seen[0].process})")
        return Evidence(False, f"no window with '{file.stem}' in its title after {FILE_WAIT_S:.0f} s",
                        f"I asked Windows to open {file.name}, but I can't see a window for it yet, so I can't say it opened.")
    return probe


def app_window(processes: str, label: str) -> Callable[[], Evidence]:
    """A new window of one of these programs ("notepad", "CalculatorApp,Calculator,calc"). Call it just BEFORE starting the app: the
    windows already open then do not count, so an app that was already running is not mistaken for the one just started."""
    names = {p.strip().lower().removesuffix(".exe") for p in processes.split(",") if p.strip()}
    before = {w.hwnd for w in list_windows() if _proc(w) in names} if ENABLED else set()

    def probe() -> Evidence:
        if not ENABLED:
            return Evidence(None, "window checks are off")
        if not names:
            return Evidence(None, f"no known window for {label}")
        seen = wait_for(lambda: [w for w in list_windows() if _proc(w) in names and w.hwnd not in before], APP_WAIT_S)
        if seen:
            return Evidence(True, f"new window '{seen[0].title}' ({seen[0].process})")
        return Evidence(False, f"no new window of {', '.join(sorted(names))} after {APP_WAIT_S:.0f} s",
                        f"I asked Windows to start {label}, but I can't see its window, so I can't say it started.")
    return probe


def note_written(notes_file: Path, text: str) -> Callable[[], Evidence]:
    """The last line of the notes file holds the note just written (file checks run in tests too: they touch no window)."""
    def probe() -> Evidence:
        try:
            lines = [line for line in Path(notes_file).read_text(encoding="utf-8").splitlines() if line.strip()]
        except OSError as exc:
            return Evidence(False, f"could not read the notes file: {exc}", "I tried to write that note, but I can't read it back.")
        if lines and lines[-1].split(" | ", 1)[-1].strip() == text.strip():
            return Evidence(True, f"notes line {len(lines)} reads back")
        return Evidence(False, "the last notes line is not the new note", "I tried to write that note, but it isn't in your notes file.")
    return probe


def timer_added(scheduler) -> Callable[[], Evidence]:
    """A timer exists that was not there before. Call it just before setting the timer."""
    before = {t.id for t in scheduler.pending()} if scheduler is not None else set()

    def probe() -> Evidence:
        if scheduler is None:
            return Evidence(None, "no scheduler")
        new = [t for t in scheduler.pending() if t.id not in before]
        if new:
            return Evidence(True, f"timer {new[0].id} due in {max(0, int(new[0].due - scheduler.clock()))} s")
        return Evidence(False, "no new timer in the timer list", "I tried to set that timer, but it isn't in my timer list.")
    return probe


# ---- records NEO keeps (file checks: they run in tests too) ------------------------------------------------------------------------

def task_saved(tasks) -> Callable[[], Evidence]:
    """A new task is in the task file when it is read back from disk (not just in memory). Call it just before adding the task."""
    before = {t.id for t in getattr(tasks, "tasks", [])}

    def probe() -> Evidence:
        path = getattr(tasks, "path", None)
        stored = type(tasks)(path).tasks if path else getattr(tasks, "tasks", [])
        new = [t for t in stored if t.id not in before]
        if new:
            return Evidence(True, f"task {new[-1].id} '{new[-1].title}' reads back" + (" from the task file" if path else ""))
        return Evidence(False, "no new task in the task file", "I tried to add that task, but it isn't on your task list.")
    return probe


def fact_saved(facts, fact: str) -> Callable[[], Evidence]:
    """The fact can be found in memory afterwards. A contradiction or an update ("which is correct?") is not checked here."""
    wanted = " ".join(str(fact).lower().split()).rstrip(".")

    def probe() -> Evidence:
        if getattr(facts, "last_note", ""):
            return Evidence(None, "memory asked a question or updated an old fact")
        known = [" ".join(t.lower().split()).rstrip(".") for t in facts.all()]
        if wanted and any(wanted in k or k in wanted for k in known if k):
            return Evidence(True, "the fact reads back from memory")
        return Evidence(False, "the fact is not in memory", "I tried to remember that, but I can't find it in my memory.")
    return probe


def path_gone(path: str) -> Callable[[], Evidence]:
    """After a move to the Recycle Bin the file or folder is no longer where it was."""
    def probe() -> Evidence:
        if Path(path).exists():
            return Evidence(False, f"{path} still exists", f"I tried to move {Path(path).name} to the Recycle Bin, but it is still there.")
        return Evidence(True, f"{Path(path).name} is no longer in {Path(path).parent.name or 'its folder'}")
    return probe


# ---- volume ------------------------------------------------------------------------------------------------------------------------

def volume_changed(action: str, level=None) -> Callable[[], Evidence]:
    """Read the master volume before and after: "up" must rise (or already be at 100), "mute" must leave it muted, and so on."""
    before = read_volume() if ENABLED else None

    def probe() -> Evidence:
        if not ENABLED:
            return Evidence(None, "machine checks are off")
        if before is None:
            return Evidence(None, "the volume level cannot be read on this computer")
        act = str(action).lower()

        def reached():
            now = read_volume()
            if now is None:
                return None
            percent, muted = now
            if level is not None:
                good = abs(percent - max(0, min(100, int(level)))) <= 4 and not muted
            elif act == "up":
                good = percent > before[0] or percent == 100
            elif act == "down":
                good = percent < before[0] or percent == 0
            elif act == "mute":
                good = muted
            elif act == "unmute":
                good = not muted
            else:
                return now
            return now if good else None

        found = wait_for(reached, VOLUME_WAIT_S)
        after = read_volume()
        if after is None:
            return Evidence(None, "the volume level could not be read after the change")
        state = f"{after[0]} percent{', muted' if after[1] else ''}"
        if found:
            return Evidence(True, f"volume {before[0]} -> {state}")
        if act == "mute" and before[1]:
            failure = f"I pressed mute, but the sound was already muted, so that turned it back on. The volume is now {state}."
        else:
            failure = f"I pressed the volume keys, but the volume reads {state}, so it didn't change as asked."
        return Evidence(False, f"volume {before[0]}{' (muted)' if before[1] else ''} -> {state}", failure)
    return probe


# ---- screenshots -----------------------------------------------------------------------------------------------------------------

def screenshot_saved() -> Callable[[], Evidence]:
    """Windows + Print Screen saves a new picture in the Screenshots folder. A file that was not there before must appear."""
    folder = screenshots_folder() if ENABLED else None
    before = {p.name for p in folder.glob("*")} if folder and folder.is_dir() else set()

    def probe() -> Evidence:
        if not ENABLED:
            return Evidence(None, "machine checks are off")
        if folder is None:
            return Evidence(None, "the Screenshots folder is unknown")
        new = wait_for(lambda: sorted(p.name for p in folder.glob("*") if p.name not in before) if folder.is_dir() else [], SCREENSHOT_WAIT_S)
        if new:
            return Evidence(True, f"new file {new[-1]} in {folder}")
        return Evidence(False, f"no new file in {folder} after {SCREENSHOT_WAIT_S:.0f} s",
                        "I pressed the screenshot keys, but no new picture appeared in your Screenshots folder, so I can't say it was taken.")
    return probe


# ---- web pages ------------------------------------------------------------------------------------------------------------------------

def browser_page(words: str, label: str) -> Callable[[], Evidence]:
    """A browser window whose title names the page ("cricket score - Google Search", "YouTube"). A browser window that changed but
    does not name it counts as "cannot tell"; no browser change at all is a failure."""
    wanted = [w for w in str(words).lower().split() if len(w) > 1][:6]
    before = {w.hwnd: w.title for w in list_windows() if _proc(w) in BROWSERS} if ENABLED else {}

    def probe() -> Evidence:
        if not ENABLED:
            return Evidence(None, "machine checks are off")

        def look():
            return [w for w in list_windows() if _proc(w) in BROWSERS and wanted and all(x in w.title.lower() for x in wanted)
                    and before.get(w.hwnd) != w.title]

        seen = wait_for(look, PAGE_WAIT_S)
        if seen:
            return Evidence(True, f"browser window '{seen[0].title}' ({seen[0].process})")
        changed = [w for w in list_windows() if _proc(w) in BROWSERS and before.get(w.hwnd) != w.title]
        if changed:
            return Evidence(None, f"a browser window changed to '{changed[0].title}', which does not name {label}")
        return Evidence(False, f"no browser window opened or changed after {PAGE_WAIT_S:.0f} s",
                        f"I asked the browser to open {label}, but I can't see it on screen, so I can't say it opened.")
    return probe


# ---- windows moved -------------------------------------------------------------------------------------------------------------------

def window_moved(hwnd: int | None, action: str, label: str) -> Callable[[], Evidence]:
    """Minimise / maximise / restore / snap: read the window's state back."""
    act = str(action).lower().strip()

    def probe() -> Evidence:
        if not ENABLED:
            return Evidence(None, "machine checks are off")
        if not hwnd:
            return Evidence(None, "no window to check")

        def done():
            placement, rect, area = window_shape(hwnd)
            if act in ("minimise", "minimize"):
                return placement == "minimised"
            if act in ("maximise", "maximize"):
                return placement == "maximised"
            if act == "restore":
                return placement == "normal"
            if act.startswith("snap"):
                from neo.winos.windows import snap_rect
                side = act.removeprefix("snap").strip(" _-") or "left"
                target = snap_rect(area, side)
                return placement == "normal" and all(abs(a - b) <= SNAP_TOLERANCE_PX for a, b in zip(rect, target))
            return None

        if wait_for(done, WINDOW_WAIT_S):
            return Evidence(True, f"{label}: {act} confirmed from the window's position")
        placement, rect, _ = window_shape(hwnd)
        return Evidence(False, f"{label} is {placement} at {rect} after {act}",
                        f"I asked Windows to {act} {label}, but it doesn't look that way on screen.")
    return probe


# ---- files copied, moved, renamed ----------------------------------------------------------------------------------------------------

def path_placed(source: Path, folder: Path, keep_source: bool) -> Callable[[], Evidence]:
    """Copy / move into `folder`: a new item named after the source ("report.txt" or "report (2).txt") must be there, and after a
    move the source must be gone. Only file names and existence are read."""
    before = {p.name for p in folder.iterdir()} if folder.is_dir() else set()
    verb = "copy" if keep_source else "move"

    def probe() -> Evidence:
        stem = source.stem if source.suffix else source.name
        new = [p for p in folder.iterdir() if p.name not in before and p.name.startswith(stem)] if folder.is_dir() else []
        if not new:
            return Evidence(False, f"no new item for {source.name} in {folder}",
                            f"I tried to {verb} {source.name}, but I can't find it in {folder.name}.")
        if keep_source and not source.exists():
            return Evidence(False, f"{source} is gone after a copy", f"I copied {source.name}, but the original is missing now.")
        if not keep_source and source.exists():
            return Evidence(False, f"{source} still exists after the move",
                            f"{source.name} is in {folder.name} now, but the original is still there too, so the move did not finish.")
        return Evidence(True, f"{new[0].name} is in {folder}" + ("" if keep_source else f"; {source.name} is gone from {source.parent}"))
    return probe


def path_renamed(source: Path, new_name: str) -> Callable[[], Evidence]:
    """The old name is gone and the new one is there (with the old extension kept when the new name has none)."""
    def probe() -> Evidence:
        name = new_name.strip()
        if source.suffix and not Path(name).suffix:
            name += source.suffix
        target = source.with_name(name)
        if target.exists() and (not source.exists() or source.samefile(target)):
            return Evidence(True, f"{target.name} exists; {source.name} is gone")
        return Evidence(False, f"{target.name} exists: {target.exists()}; {source.name} exists: {source.exists()}",
                        f"I tried to rename {source.name} to {name}, but the folder doesn't show that.")
    return probe


# ---- typed text ------------------------------------------------------------------------------------------------------------------------

def text_typed(text: str) -> Callable[[], Evidence]:
    """After typing into an approved app: the box with the keyboard must contain the last text typed. Many programs do not tell
    Windows what is in their boxes; then this is "cannot tell", never a failure."""
    def probe() -> Evidence:
        if not ENABLED:
            return Evidence(None, "machine checks are off")
        if not text.strip():
            return Evidence(None, "the last step was not typing")
        value = focused_text()
        if value is None:
            return Evidence(None, "this program does not show the text of its boxes to Windows")
        if text in value:
            return Evidence(True, f"the box with the keyboard contains '{text[:40]}'")
        return Evidence(False, f"the box with the keyboard does not contain '{text[:40]}'",
                        f"I typed the steps, but I can't find '{text[:40]}' in the box, so some of it may not have arrived.")
    return probe


# ---- a check that the tool did itself -------------------------------------------------------------------------------------------------

def reported(seen: dict) -> Callable[[], Evidence]:
    """For tools that look at the result themselves (media keys read the player's state): pass on what the tool saw. `seen` is
    filled by the tool: {"ok": True/False/None, "detail": "...", "failure": "..."}; empty means it could not tell."""
    seen.clear()

    def probe() -> Evidence:
        if "ok" not in seen:
            return Evidence(None, "the result could not be read")
        return Evidence(seen["ok"], seen.get("detail", ""), seen.get("failure", ""))
    return probe
