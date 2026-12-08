"""Two things NEO may notice about your work, each only after you switch it on (decision D7). Both are off by default.

  window  The program and title of the window in front at the moment you speak to NEO. It is kept in that turn's line of the day
          journal (so it follows the journal's 90-day limit, its off switch and its encryption) and answers "what did I work on
          today". Only when you speak: NEO does not watch the screen in between.
  files   The names and change times of files you changed today in Desktop, Documents and Downloads, read only when you ask
          "what did I work on today" or "which files did I change today". Never their contents, and nothing is stored.

Screen text, the camera, the clipboard, email and browser history are never used for this.
Reads: as above. Writes: data/signals.json (the two switches) and the audit log when a switch changes.
"""

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

SIGNALS = ("window", "files")
MAX_DEPTH = 3
MAX_ENTRIES = 20000            # how many files and folders one look may visit, so a huge folder cannot stall NEO
SKIP_DIRS = {"node_modules", "__pycache__", ".git", ".venv", "venv", "site-packages", "$recycle.bin", "appdata"}


def _front_window() -> tuple[str, str] | None:
    from neo.winos import windows
    try:
        window = windows.active_window()
    except Exception:
        return None
    return (windows.friendly_app_name(window), window.title) if window is not None else None


class Signals:
    def __init__(self, path: Path | None, roots: list[Path], front: Callable[[], tuple[str, str] | None] = _front_window,
                 clock: Callable[[], float] = time.time, audit=None):
        self.path = Path(path) if path else None
        self.roots = [Path(r) for r in roots]
        self.front = front
        self.clock = clock
        self.audit = audit
        self._memory = {name: False for name in SIGNALS}

    # ------------------------------------------------------------------ the switches
    def _state(self) -> dict:
        if self.path is None:
            return dict(self._memory)
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        return {name: bool(data.get(name, False)) for name in SIGNALS}

    def is_on(self, name: str) -> bool:
        return self._state().get(name, False)

    def set(self, name: str, on: bool) -> None:
        if name not in SIGNALS:
            raise ValueError(f"unknown signal {name}")
        state = self._state()
        state[name] = bool(on)
        if self.path is None:
            self._memory = state
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(state), encoding="utf-8")
        if self.audit is not None:
            self.audit.record("signal_switch", signal=name, on=bool(on))

    # ------------------------------------------------------------------ the signals
    def window_now(self) -> str | None:
        """"Notepad: shopping.txt - Notepad" when the window signal is on, else None."""
        if not self.is_on("window"):
            return None
        found = self.front()
        if not found:
            return None
        app, title = found
        return f"{app}: {' '.join(str(title).split())[:80]}"

    def files_changed_today(self, limit: int = 15) -> list[tuple[Path, float]] | None:
        """Files changed since midnight, newest first, when the files signal is on; None when it is off."""
        if not self.is_on("files"):
            return None
        since = datetime.fromtimestamp(self.clock()).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        found, visited = [], 0
        for root in self.roots:
            if not root.is_dir():
                continue
            base_depth = len(root.parts)
            for folder, dirs, files in os.walk(root):
                depth = len(Path(folder).parts) - base_depth
                dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS] if depth < MAX_DEPTH else []
                for name in files:
                    visited += 1
                    if name.startswith((".", "~$")) or name.lower() in ("desktop.ini", "thumbs.db"):
                        continue
                    path = Path(folder) / name
                    try:
                        changed = path.stat().st_mtime
                    except OSError:
                        continue
                    if changed >= since:
                        found.append((path, changed))
                visited += len(dirs)
                if visited > MAX_ENTRIES:
                    break
        return sorted(found, key=lambda item: -item[1])[:limit]

    def status(self) -> str:
        state = self._state()
        window = "on" if state["window"] else "off"
        files = "on" if state["files"] else "off"
        return (f"Noticing the window in front when you speak: {window}. Noticing which files you changed today: {files}. "
                "I never use screen text, the camera, the clipboard, email or browser history.")
