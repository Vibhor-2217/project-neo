"""Login activity, backup status and a plain view of what NEO is allowed to do. Reads only. NEO never asks Windows for administrator
rights: where a log needs them, it says so and leaves that to you."""

import json
import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

SESSION_LOG = "Microsoft-Windows-TerminalServices-LocalSessionManager/Operational"
SESSION_EVENTS = {21: "signed in", 22: "shell started", 23: "signed out", 24: "disconnected", 25: "reconnected", 39: "disconnected by another session", 40: "session ended"}


def run_powershell(command: str, timeout: int = 25) -> tuple[int, str]:
    """A fixed, read-only PowerShell command (never one built from user words). No elevation, no profile, no window."""
    try:
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Restricted", "-Command", command], capture_output=True, text=True,
                              timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


# ---- logins ----------------------------------------------------------------------------------------------------------------------------

@dataclass
class LoginReport:
    text: str
    security_log_readable: bool
    events: int


def login_activity(days: int = 3, run: Callable[[str], tuple[int, str]] = run_powershell, now: Callable[[], datetime] = datetime.now) -> LoginReport:
    days = max(1, min(int(days), 30))
    ids = ",".join(str(i) for i in SESSION_EVENTS)
    command = (f"$s=(Get-Date).AddDays(-{days}); "
               f"try {{ Get-WinEvent -FilterHashtable @{{LogName='{SESSION_LOG}'; Id={ids}; StartTime=$s}} -MaxEvents 60 -ErrorAction Stop | "
               "Select-Object Id,@{n='t';e={$_.TimeCreated.ToString('s')}},@{n='u';e={($_.Message -split \"`n\")[0]}} | ConvertTo-Json -Compress } "
               "catch { if ($_.Exception.Message -like '*No events*') { '[]' } else { 'ERROR: ' + $_.Exception.Message } }")
    code, out = run(command)
    out = out.strip()
    lines = [f"Sign-in activity on this computer, last {days} day{'s' if days != 1 else ''}:"]
    events = []
    if out.startswith("ERROR") or code != 0 or not out:
        lines.append("I could not read the session log: " + (out[:120] or "no answer"))
    else:
        try:
            parsed = json.loads(out)
            events = [parsed] if isinstance(parsed, dict) else parsed
        except ValueError:
            lines.append("The session log gave an answer I could not read.")
    for e in events[:30]:
        what = SESSION_EVENTS.get(int(e.get("Id", 0)), "session event")
        lines.append(f"  {str(e.get('t', ''))[:16].replace('T', ' ')}  {what}  {str(e.get('u', ''))[:70]}")
    if not events and len(lines) == 1:
        lines.append("  No sign-ins, sign-outs or reconnects recorded.")
    # Failed sign-in attempts live in the Security log, which Windows only lets administrators read.
    code2, probe = run("try { Get-WinEvent -LogName Security -MaxEvents 1 -ErrorAction Stop | Out-Null; 'READABLE' } catch { 'DENIED: ' + $_.Exception.Message }")
    readable = "READABLE" in probe
    if readable:
        code3, failed = run(f"$s=(Get-Date).AddDays(-{days}); try {{ (Get-WinEvent -FilterHashtable @{{LogName='Security'; Id=4625; StartTime=$s}} -ErrorAction Stop | Measure-Object).Count }} "
                            "catch { if ($_.Exception.Message -like '*No events*') { 0 } else { 'ERR' } }")
        lines.append(f"  Failed sign-in attempts: {failed.strip()}")
    else:
        lines.append("Failed sign-in attempts are in the Security log, which Windows only lets an administrator read. I do not raise my own rights. "
                     "To check them yourself, open Event Viewer as administrator and look at Security, event 4625.")
    return LoginReport("\n".join(lines), readable, len(events))


# ---- backups ---------------------------------------------------------------------------------------------------------------------------

def newest_file(folder: Path, limit: int = 20000) -> tuple[float | None, int]:
    """(modified time of the newest file, files looked at) with a cap so a huge folder cannot hang NEO."""
    newest, seen = None, 0
    stack = [Path(folder)]
    while stack and seen < limit:
        here = stack.pop()
        try:
            with os.scandir(here) as entries:
                for entry in entries:
                    if seen >= limit:
                        break
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        else:
                            seen += 1
                            m = entry.stat().st_mtime
                            newest = m if newest is None or m > newest else newest
                    except OSError:
                        continue
        except OSError:
            continue
    return newest, seen


def backup_status(folders: list[Path], now: float | None = None, onedrive: Path | None = None, stale_days: int = 7) -> str:
    now = now or time.time()
    lines = ["Backup status (I can only see folders; I cannot see Windows' own backup settings without administrator rights):"]
    checked = 0
    for label, folder in [("backup folder", f) for f in folders] + ([("OneDrive", onedrive)] if onedrive else []):
        folder = Path(folder)
        if not folder.exists():
            lines.append(f"  {label} {folder}: NOT FOUND (is the drive plugged in?)")
            continue
        newest, seen = newest_file(folder)
        checked += 1
        if newest is None:
            lines.append(f"  {label} {folder}: empty")
            continue
        age = (now - newest) / 86400
        mark = "OK" if age <= stale_days else "OLD"
        lines.append(f"  {label} {folder}: newest file is {age:.0f} day{'s' if round(age) != 1 else ''} old ({seen} files seen) [{mark}]")
    if not checked:
        lines.append("  No backup folder is set. Tell me where your backups go (the `backup_paths` setting) and I will check how fresh they are.")
    elif any("[OLD]" in l or "NOT FOUND" in l for l in lines):
        lines.append(f"  Something is older than {stale_days} days or missing: back up soon.")
    return "\n".join(lines)


# ---- what NEO may do -----------------------------------------------------------------------------------------------------------------------

def permission_review(settings, tool_list, secret_names: list[str], secret_present: Callable[[str], bool]) -> str:
    """A read-only picture of NEO's powers: where it may act, which apps and sites it knows, what needs your OK, and which secrets exist (names only)."""
    risk = {"low": [], "medium": [], "high": []}
    for t in tool_list:
        risk.setdefault(t.risk, []).append(t.name)
    lines = ["What I am allowed to do:",
             "  Drives I may read: " + (", ".join(str(r) for r in getattr(settings, "read_roots", [])) or "none")
             + f" (never: {len(getattr(settings, 'secret_paths', []))} places with keys or saved passwords)",
             "  Folders where I may change files (only when you ask): " + (", ".join(str(r) for r in settings.allowed_roots) or "none"),
             f"  Apps I may open: {len(settings.apps)}   Sites I know: {len(settings.sites)}",
             "  Apps I may drive with keys and mouse: " + (", ".join(settings.ui_apps) or "none"),
             "  Web services I may ask: " + (", ".join(settings.apis) or "none"),
             f"  {len(risk['low'])} tools run without asking, {len(risk['medium'])} ask you first, {len(risk['high'])} need you to say 'I confirm'.",
             "  Always asks (yes/no): " + ", ".join(sorted(risk["medium"])[:12]) + (" ..." if len(risk["medium"]) > 12 else ""),
             "  Needs 'I confirm': " + (", ".join(sorted(risk["high"])) or "none"),
             "  Stored secrets (names only, values are never shown): " + (", ".join(f"{n} {'set' if secret_present(n) else 'not set'}" for n in secret_names) or "none"),
             "  I never: send email, push code, trade or pay, change my own code, or raise my own Windows rights.",
             "  These limits are fixed in code (neo/config.py); I cannot change them, and you change them by editing that file."]
    return "\n".join(lines)
