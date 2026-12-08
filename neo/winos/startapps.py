"""Opening the apps installed on this laptop, by the name the Start menu shows: "open WhatsApp", "open Chrome", "launch Spotify".

The list comes from Windows itself (Get-StartApps), read once in the background. An app opens through the Start menu's own entry
(explorer shell:AppsFolder\\<AppID>), exactly as clicking it would; nothing is downloaded, installed or run that is not already
a Start-menu app. Shells, the registry editor and disk tools are never opened by voice: they can change the system in ways
a misheard sentence must not.

Reads: the Start menu app list. Writes: nothing. Network: none.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from dataclasses import dataclass

# never by voice: a shell or admin tool opened from a misheard sentence is one step from damage
BLOCKED = re.compile(r"\b(?:command prompt|cmd|powershell|terminal|registry|regedit|disk ?part|disk management|format|bios|"
                     r"recovery|reset this pc|group policy|gpedit|services|task scheduler|computer management|uninstall|"
                     r"developer (?:command|powershell)|native tools|cross tools|bash|wsl|ubuntu|debian|kali)\b", re.I)
# what people call an app, when the Start menu calls it something else
ALIASES = {"chrome": ["Google Chrome", "chromenew", "Chrome"], "google chrome": ["Google Chrome", "chromenew", "Chrome"],
           "edge": ["Microsoft Edge"], "vs code": ["Visual Studio Code"], "vscode": ["Visual Studio Code"], "code": ["Visual Studio Code"],
           "teams": ["Microsoft Teams"], "word": ["Word"], "excel": ["Excel"], "powerpoint": ["PowerPoint"], "outlook": ["Outlook"],
           "settings": ["Settings"], "camera": ["Camera"], "photos": ["Photos"], "store": ["Microsoft Store"], "spotify": ["Spotify"],
           "whatsapp": ["WhatsApp"], "calendar": ["Calendar", "Outlook (new)"], "mail": ["Outlook (new)", "Mail"]}


@dataclass
class StartApp:
    name: str
    app_id: str


def _read_start_apps() -> list[StartApp]:
    if sys.platform != "win32":
        return []
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                             "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
                            capture_output=True, text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = json.loads(result.stdout or "[]")
    data = data if isinstance(data, list) else [data]
    return [StartApp(str(d.get("Name") or ""), str(d.get("AppID") or "")) for d in data if d.get("Name") and d.get("AppID")]


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9+ ]", " ", text.lower()).split())


class StartApps:
    def __init__(self, reader=None, launcher=None):
        self._reader = reader
        self._launcher = launcher
        self._apps: list[StartApp] | None = None
        self._lock = threading.Lock()

    def load_in_background(self) -> None:
        threading.Thread(target=self.apps, name="start-apps", daemon=True).start()

    def apps(self) -> list[StartApp]:
        with self._lock:
            if self._apps is None:
                try:
                    self._apps = (self._reader or _read_start_apps)()
                except Exception:
                    self._apps = []
            return self._apps

    def find(self, spoken: str) -> StartApp | None:
        """The Start-menu app the owner means, or None. Exact names first, then the aliases, then a single clear prefix match."""
        want = _norm(re.sub(r"\b(?:the|app|application|desktop app|program)\b", " ", spoken, flags=re.I))
        if not want or BLOCKED.search(want):
            return None
        apps = [a for a in self.apps() if not BLOCKED.search(a.name)]
        by_name = {_norm(a.name): a for a in apps}
        if want in by_name:
            return by_name[want]
        for alias in ALIASES.get(want, []):
            if _norm(alias) in by_name:
                return by_name[_norm(alias)]
        starts = [a for a in apps if _norm(a.name).startswith(want + " ") or _norm(a.name).startswith(want)]
        if len({a.name for a in starts}) == 1 and len(want) >= 4:
            return starts[0]
        return None

    def launch(self, app: StartApp) -> None:
        if BLOCKED.search(app.name):
            raise ValueError(f"{app.name} is not opened by voice")
        if self._launcher is not None:
            self._launcher(app)
            return
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app.app_id}"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
