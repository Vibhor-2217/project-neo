"""The built-in file and app tools NEO ships with.

Each tool does one small, well-defined thing. Notice that none of them check
permissions: that is the safety layer's job. Tools only do the work and
raise ToolError when something is wrong.
"""

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

from neo import outcome
from neo.config import Settings
from neo.documents import DocumentError, ScannedText, read_document
from neo.paths import FILE_KINDS, find_by_extension, is_hidden, resolve_name
from neo.scheduler import Scheduler
from neo.tools import Tool, ToolError, ToolRegistry

# PowerShell asks Windows Explorer which folder each open window shows, and closes
# the matching ones. The folder path arrives in the NEO_TARGET environment variable,
# never inside the script text, so nothing can be injected into the command.
_CLOSE_SCRIPT = r"""
$target = $env:NEO_TARGET.TrimEnd('\')
$closed = 0
$shell = New-Object -ComObject Shell.Application
foreach ($window in @($shell.Windows())) {
    try {
        $location = [System.Uri]::UnescapeDataString([string]$window.LocationURL)
        $location = ($location -replace '^file:///', '') -replace '/', '\'
        if ($location.TrimEnd('\') -ieq $target) { $window.Quit(); $closed++ }
    } catch { }
}
Write-Output $closed
"""


# Closing an app or a file's window politely (the app can still ask "save changes?"). Names arrive in
# environment variables. Browsers are never closed this way: one window holds many tabs.
_CLOSE_WINDOW_SCRIPT = r"""
$title = $env:NEO_TITLE
$names = @(); if ($env:NEO_PROCS) { $names = $env:NEO_PROCS.Split(',') }
$never = @('msedge','chrome','firefox','brave','opera','explorer','powershell','pwsh','WindowsTerminal','Code','claude')
$pattern = if ($title) { '*' + [System.Management.Automation.WildcardPattern]::Escape($title) + '*' } else { $null }
$closed = 0
foreach ($p in Get-Process) {
    if ($p.MainWindowHandle -eq 0) { continue }
    if ($never -contains $p.ProcessName) { continue }
    $byName = $names -contains $p.ProcessName
    $byTitle = $pattern -and ($p.MainWindowTitle -like $pattern)
    if ($byName -or $byTitle) { if ($p.CloseMainWindow()) { $closed++ } }
}
# Some apps (Acrobat, Word) show the document in a window that is not the process's "main window". Look at every
# visible top-level window by its title and ask it to close (WM_CLOSE, so the app can still ask to save).
if ($closed -eq 0 -and $pattern) {
    Add-Type @'
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class NeoWin {
    public delegate bool Callback(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(Callback c, IntPtr l);
    [DllImport("user32.dll")] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    public static List<object[]> Find() {
        var found = new List<object[]>();
        EnumWindows((h, l) => {
            if (!IsWindowVisible(h)) return true;
            var sb = new StringBuilder(512); GetWindowText(h, sb, 512);
            if (sb.Length == 0) return true;
            uint pid; GetWindowThreadProcessId(h, out pid);
            found.Add(new object[] { h, pid, sb.ToString() });
            return true;
        }, IntPtr.Zero);
        return found;
    }
    public static bool Close(IntPtr h) { return PostMessage(h, 0x0010, IntPtr.Zero, IntPtr.Zero); }
}
'@
    foreach ($w in [NeoWin]::Find()) {
        if ($w[2] -notlike $pattern) { continue }
        $owner = (Get-Process -Id $w[1] -ErrorAction SilentlyContinue).ProcessName
        if ($never -contains $owner) { continue }
        if ([NeoWin]::Close($w[0])) { $closed++ }
    }
}
Write-Output $closed
"""

# The processes behind each allowed app that can be closed by voice.
CLOSABLE_APPS = {"notepad": "notepad", "calc": "CalculatorApp,Calculator,calc", "calculator": "CalculatorApp,Calculator,calc",
                 "paint": "mspaint,PaintApp"}
# The programs whose new window shows that an allowed app really started (Explorer opens a new File Explorer window).
APP_PROCESSES = {**CLOSABLE_APPS, "explorer": "explorer", "file explorer": "explorer"}
# Never started by voice. Text-like files that are not on the open list are shown in Notepad instead, where nothing runs.
PROGRAM_TYPES = {".exe", ".msi", ".msix", ".appx", ".scr", ".com", ".pif", ".lnk", ".url", ".hta", ".cpl", ".jar", ".reg", ".application", ".appref-ms"}
TEXT_TYPES = {".txt", ".md", ".log", ".json", ".jsonl", ".csv", ".tsv", ".xml", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".py", ".js", ".ts",
              ".html", ".css", ".ps1", ".bat", ".cmd", ".vbs", ".sh", ".sql", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".rb", ".php"}


def _close_notepad_tab(stem: str) -> str | None:
    """Close only the Notepad tab showing this file (Windows 11 Notepad keeps several files in one window, so closing the window
    closed every tab, and the file came back next time: 29 Nov live test). Returns "closed", raises ToolError when it could not
    be done safely, or None when no Notepad window shows the file (the caller then uses the window close)."""
    from neo.winos import windows as win
    try:
        pads = [w for w in win.list_windows() if w.process.lower() == "notepad.exe" and stem.lower() in w.title.lower()]
    except Exception:
        return None
    if not pads:
        return None
    window = pads[0]
    user32 = ctypes.windll.user32
    win.switch_to(window)
    time.sleep(0.3)
    if user32.GetForegroundWindow() != window.hwnd:     # keys go to the window in front, so never press them anywhere else
        raise ToolError(f"I couldn't bring Notepad to the front safely, so I didn't close {stem}. Click Notepad and say it again")
    for code, up in ((0x11, 0), (0x57, 0), (0x57, 2), (0x11, 2)):        # Ctrl+W: close this tab only
        user32.keybd_event(code, 0, up, 0)
    for _ in range(8):
        time.sleep(0.2)
        still = [w for w in win.list_windows() if w.hwnd == window.hwnd and stem.lower() in w.title.lower()]
        if not still:
            return "closed"
    raise ToolError(f"I asked Notepad to close the {stem} tab, but it is still showing. It may be asking you to save it")


def _close_windows(title: str = "", processes: str = "") -> int:
    env = {**os.environ, "NEO_TITLE": title, "NEO_PROCS": processes}
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _CLOSE_WINDOW_SCRIPT],
                            env=env, capture_output=True, text=True, timeout=20)
    try:
        return int(result.stdout.strip() or 0)
    except ValueError:
        raise ToolError("could not talk to Windows")


def _close_explorer_windows(folder: Path) -> int:
    env = {**os.environ, "NEO_TARGET": str(folder)}
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _CLOSE_SCRIPT],
        env=env, capture_output=True, text=True, timeout=20,
    )
    try:
        return int(result.stdout.strip() or 0)
    except ValueError:
        raise ToolError("could not talk to Windows Explorer")


def _explorer_hwnds() -> set[int]:
    if sys.platform != "win32":
        return set()
    try:
        from neo.winos import windows as win
        return {w.hwnd for w in win.list_windows() if w.process.lower() == "explorer.exe"}
    except Exception:
        return set()


def _bring_folder_to_front(folder: Path, before: set[int] | None = None, timeout_s: float = 1.8) -> bool:
    """Bring the newly opened (or already open) File Explorer window for `folder` to the foreground.

    `os.startfile` from a background or terminal voice process is blocked by Windows' foreground lock, so Explorer
    often opens behind the active window. Polling briefly and calling `windows.switch_to` puts it right in front."""
    if sys.platform != "win32":
        return False
    try:
        from neo.winos import windows as win
    except Exception:
        return False
    before = before or set()
    names = {n.strip().lower() for n in (folder.name, str(folder)) if n and n.strip()}

    def title_matches(title: str) -> bool:
        t = title.strip().lower()
        return any(t == n or t.startswith(n + " - ") or t.startswith(n + " — ") for n in names)

    deadline = time.monotonic() + timeout_s
    fallback = None
    while time.monotonic() < deadline:
        try:
            explorers = [w for w in win.list_windows() if w.process.lower() == "explorer.exe"]
        except Exception:
            return False
        fresh_named = [w for w in explorers if w.hwnd not in before and title_matches(w.title)]
        fresh_any = [w for w in explorers if w.hwnd not in before]
        existing_named = [w for w in explorers if title_matches(w.title)]
        target = (fresh_named or fresh_any or [None])[0]
        if target is not None:
            try:
                win.switch_to(target)
                return True
            except Exception:
                return False
        if existing_named:
            fallback = existing_named[0]
        time.sleep(0.1)
    if fallback is not None:
        try:
            win.switch_to(fallback)
            return True
        except Exception:
            return False
    return False


def _bring_file_to_front(file: Path, timeout_s: float = 1.5) -> bool:
    """Bring the window showing `file` to the foreground after opening it."""
    if sys.platform != "win32" or len(file.stem) < 2:
        return False
    try:
        from neo.winos import windows as win
    except Exception:
        return False
    wanted = (file.name.lower(), file.stem.lower())
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            matches = [w for w in win.list_windows() if any(p in w.title.lower() for p in wanted)]
        except Exception:
            return False
        if matches:
            try:
                win.switch_to(matches[0])
                return True
            except Exception:
                return False
        time.sleep(0.1)
    return False


def _start_with_default_app(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))  # the app Windows associates with this file type
    else:
        subprocess.Popen(["xdg-open", str(path)])


def refuse_if_secret(path: Path, text: str) -> None:
    """Files whose CONTENT looks like passwords or keys are never read out, whatever they are called (neo/core/secret_sniff.py)."""
    from neo.core.secret_sniff import find_secrets
    why = find_secrets(str(text), str(path))
    if why:
        raise ToolError(f"Blocked: {Path(path).name} looks like it holds passwords or keys ({why}), so I won't read it out or "
                        "send it anywhere. You can open it yourself")


def build_builtin_tools(settings: Settings, scheduler: Scheduler | None = None, services=None) -> ToolRegistry:
    registry = ToolRegistry()
    hidden = settings.hidden_names

    def list_folder(path: str) -> str:
        folder = Path(path).expanduser()
        if not folder.is_dir():
            raise ToolError(f"'{path}' is not a folder")
        items = [p for p in folder.iterdir() if not is_hidden(p.name, hidden)]
        # Folders first, then files, each alphabetical: "the first folder" is then item 1.
        items.sort(key=lambda p: (not p.is_dir(), p.name.lower()))
        names = [p.name + ("/" if p.is_dir() else "") for p in items[: settings.max_list_entries]]
        return "\n".join(names)

    def open_folder(path: str) -> str:
        folder = Path(path).expanduser()
        if not folder.is_dir():
            raise ToolError(f"'{path}' is not a folder")
        before = _explorer_hwnds() if outcome.ENABLED else set()
        _start_with_default_app(folder)
        if outcome.ENABLED:
            _bring_folder_to_front(folder, before)
        opened_at[str(folder).lower()] = time.monotonic()
        return f"Opened {folder}"

    def open_file(path: str) -> str:
        file = Path(path).expanduser()
        if not file.is_file():
            raise ToolError(f"'{path}' is not a file")
        suffix = file.suffix.lower()
        if suffix not in settings.openable_extensions:
            if suffix in PROGRAM_TYPES:
                raise ToolError(f"I don't open {suffix} files: programs and installers are never started")
            if suffix in TEXT_TYPES and sys.platform == "win32":
                # shown as plain text in Notepad: a script or log is read there, never run
                subprocess.Popen(["notepad.exe", str(file)], close_fds=True)
                if outcome.ENABLED:
                    _bring_file_to_front(file)
                return f"Opened {file.name} in Notepad, as text"
            raise ToolError(f"I don't have a safe program for {suffix or 'this kind of'} files. I can read it out instead: say read {file.name}")
        _start_with_default_app(file)
        if outcome.ENABLED:
            _bring_file_to_front(file)
        return f"Opened {file.name}"

    opened_at: dict[str, float] = {}      # when each folder or file was opened, so a fresh window gets a few retries

    def close_folder(path: str) -> str:
        folder = Path(path).expanduser()
        if sys.platform != "win32":
            raise ToolError("closing folder windows is only supported on Windows")
        # A window that was just opened can take a moment to report its folder, so retry only then:
        # every attempt costs about 4 seconds, which is what made "close it" so slow.
        fresh = time.monotonic() - opened_at.get(str(folder).lower(), -999) < 10
        attempts = 3 if fresh else 1
        closed = 0
        for attempt in range(attempts):
            closed = _close_explorer_windows(folder)
            if closed or attempt == attempts - 1:
                break
            time.sleep(0.5)
        if closed == 0:
            raise ToolError(f"I can't see an open window for '{folder.name}'")
        return f"Closed {closed} window(s) showing {folder.name}"

    def close_file(path: str) -> str:
        file = Path(path).expanduser()
        if sys.platform != "win32":
            raise ToolError("closing windows is only supported on Windows")
        if len(file.stem) < 3:
            raise ToolError("that file name is too short for me to find its window safely")
        if _close_notepad_tab(file.name) == "closed":
            return f"Closed the {file.name} tab in Notepad"
        if _close_windows(title=file.stem) == 0:
            raise ToolError(f"I can't find a window for {file.name}. If it opened in your browser, close that tab yourself")
        return f"Closed the window for {file.name}"

    def close_app(app: str) -> str:
        processes = CLOSABLE_APPS.get(str(app).lower())
        if processes is None:
            raise ToolError(f"I can't close {app} by voice")
        if sys.platform != "win32":
            raise ToolError("closing apps is only supported on Windows")
        if _close_windows(processes=processes) == 0:
            raise ToolError(f"{app} is not open")
        return f"Closed {app}"

    def read_file(path: str) -> str:
        file = Path(path).expanduser()
        if not file.is_file():
            raise ToolError(f"'{path}' is not a file")
        suffix = file.suffix.lower()
        if suffix not in settings.readable_extensions:
            raise ToolError(f"I can't read {suffix} files. Say 'open it' to open {file.name} in its app")
        size = file.stat().st_size
        limit = settings.max_read_bytes if suffix not in (".pdf", ".docx") else 25_000_000
        if size > limit:
            raise ToolError(f"file is {size} bytes, over the {limit} byte limit")
        try:
            text = read_document(file, settings.max_read_bytes)    # text, Word and PDF (scans too, through OCR)
        except DocumentError as exc:
            raise ToolError(str(exc)) from exc
        refuse_if_secret(file, text)
        if isinstance(text, ScannedText):
            return "(Read from a scan with OCR, so it may contain mistakes.)\n" + text
        return text

    def open_app(app: str) -> str:
        exe = settings.apps.get(app.lower())
        if exe is None:
            raise ToolError(f"'{app}' is not on the app allowlist")
        # A list of arguments (not a shell string) means no command injection is possible.
        subprocess.Popen([exe])
        return f"Started {app}"

    def find_files(path: str = "", query: str = "", kind: str = "") -> str:
        """One full path per line; folders end with a backslash. Empty string = no matches."""
        roots = [Path(path).expanduser()] if path else list(settings.allowed_roots)
        if kind and kind not in FILE_KINDS:
            raise ToolError(f"I don't know the file type '{kind}'")
        if kind:
            matches = find_by_extension(roots, FILE_KINDS[kind], query=query, hidden=hidden)
        elif query:
            matches = resolve_name(query, [], roots, kind="any", hidden=hidden)
        else:
            raise ToolError("tell me a file type or a name to look for")
        lines = [str(p) + (os.sep if p.is_dir() else "") for p in matches[:30]]
        return "\n".join(lines)

    registry.register(Tool(
        name="list_folder",
        description="List the files and subfolders inside a folder.",
        parameters={"path": "name of the folder the user said, e.g. 'desktop' or 'project neo'"},
        risk="low", func=list_folder, path_kind="dir",
    ))
    registry.register(Tool(
        name="open_folder",
        description="Open a folder in File Explorer.",
        parameters={"path": "folder name the user said"},
        risk="low", func=open_folder, path_kind="any",
        verify=lambda args: outcome.folder_window(str(Path(args["path"]).expanduser())),
    ))
    registry.register(Tool(
        name="open_file",
        description="Open a document, picture, PDF or other safe file in its default app.",
        parameters={"path": "file name the user said"},
        risk="low", func=open_file, path_kind="any",
        verify=lambda args: outcome.file_window(str(Path(args["path"]).expanduser())),
    ))
    registry.register(Tool(
        name="close_folder",
        description="Close the File Explorer window that shows a folder.",
        parameters={"path": "folder whose window should be closed"},
        risk="medium", func=close_folder, path_kind="dir",   # asks first: the acceptance tests require "close that folder" to confirm
    ))
    registry.register(Tool(
        name="close_file",
        description="Close the window of a file that was opened (it may ask to save).",
        parameters={"path": "file whose window should be closed"},
        risk="medium", func=close_file, path_kind="any",
    ))
    registry.register(Tool(
        name="close_app",
        description="Close an allowed app such as Notepad, Calculator or Paint (it may ask to save).",
        parameters={"app": "one of: notepad, calculator, paint"},
        risk="medium", func=close_app,
    ))
    registry.register(Tool(
        name="read_file",
        description="Read the text of a plain text file.",
        parameters={"path": "file name the user said"},
        risk="low", func=read_file, path_kind="any",
    ))
    registry.register(Tool(
        name="find_files",
        description="Find files by name or by type (pdf, text, image...) in the allowed folders.",
        parameters={"path": "optional folder to search", "query": "words in the file name", "kind": "file type such as pdf or text"},
        risk="low", func=find_files, path_kind="dir",
    ))
    registry.register(Tool(
        name="open_app",
        description="Start an allowed application.",
        parameters={"app": "one of: " + ", ".join(sorted(settings.apps))},
        risk="medium", func=open_app,
        verify=lambda args: outcome.app_window(APP_PROCESSES.get(str(args.get("app", "")).lower(), ""), str(args.get("app", "the app"))),
    ))

    from neo.tools.system import build_system_tools  # imported here: system.py uses Tool from this package
    for tool in build_system_tools(settings, scheduler):
        registry.register(tool)
    if services is not None:
        from neo.tools.assist import build_assist_tools
        for tool in build_assist_tools(services):
            registry.register(tool)
    return registry
