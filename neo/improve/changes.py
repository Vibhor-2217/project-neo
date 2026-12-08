"""The only things NEO may change about itself, after you say yes: a few personal preferences in data/settings.json. Every change saves the
old file first and is written down, so "roll back" puts things exactly as they were. Nothing else can be passed through here."""

import json
import shutil
import time
from pathlib import Path
from typing import Callable

from neo.config import SECURITY_FIELDS

ALLOWED = frozenset({"ollama_model", "vision_model", "speaking_style", "learn_pronunciation", "noise_suppression"})
KEEP_SNAPSHOTS = 25


class ChangeError(Exception):
    """A change was refused."""


class ChangeLog:
    def __init__(self, data_dir: Path, settings=None, clock: Callable[[], float] = time.time):
        self.data_dir, self.settings, self.clock = Path(data_dir), settings, clock
        self.settings_file = self.data_dir / "settings.json"
        self.log_file = self.data_dir / "changes.json"
        self.snapshots = self.data_dir / "snapshots"

    # ---- reading ------------------------------------------------------------------------------------------------------------------
    def entries(self) -> list[dict]:
        try:
            data = json.loads(self.log_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return data if isinstance(data, list) else []

    def _write_log(self, entries: list[dict]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log_file.write_text(json.dumps(entries[-200:], indent=1), encoding="utf-8")

    def _current(self) -> dict:
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    # ---- applying -----------------------------------------------------------------------------------------------------------------
    def apply(self, changes: dict, proposal_id: str = "") -> dict:
        bad = [k for k in changes if k not in ALLOWED or k in SECURITY_FIELDS]
        if bad or not changes:
            raise ChangeError(f"I am not allowed to change {', '.join(bad) or 'nothing'}. I can only change: {', '.join(sorted(ALLOWED))}")
        current = self._current()
        before = {k: current.get(k, "<unset>") for k in changes}
        snapshot = ""
        if self.settings_file.exists():
            self.snapshots.mkdir(parents=True, exist_ok=True)
            stamp = f"settings-{int(self.clock() * 1000)}.json"
            shutil.copy2(self.settings_file, self.snapshots / stamp)
            snapshot = stamp
            for old in sorted(self.snapshots.glob("settings-*.json"))[:-KEEP_SNAPSHOTS]:
                old.unlink(missing_ok=True)
        current.update(changes)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings_file.write_text(json.dumps(current, indent=2), encoding="utf-8")
        if self.settings is not None:
            for key, value in changes.items():
                setattr(self.settings, key, value)
        entry = {"id": len(self.entries()) + 1, "ts": self.clock(), "proposal": proposal_id, "before": before, "after": dict(changes), "snapshot": snapshot, "rolled_back": False}
        self._write_log(self.entries() + [entry])
        return entry

    # ---- rolling back -------------------------------------------------------------------------------------------------------------
    def rollback(self, entry_id: int | None = None) -> dict:
        """Undo one change (the latest one that has not been undone, or the one named) by restoring the values it replaced."""
        entries = self.entries()
        live = [e for e in entries if not e.get("rolled_back")]
        entry = next((e for e in entries if e["id"] == entry_id and not e.get("rolled_back")), None) if entry_id else (live[-1] if live else None)
        if entry is None:
            raise ChangeError("there is no change to roll back")
        current = self._current()
        for key, value in entry["before"].items():
            if key not in ALLOWED:
                continue
            if value == "<unset>":
                current.pop(key, None)
            else:
                current[key] = value
            if self.settings is not None:
                setattr(self.settings, key, value if value != "<unset>" else getattr(type(self.settings)(), key))      # an unset value goes back to the default
        self.settings_file.write_text(json.dumps(current, indent=2), encoding="utf-8")
        entry["rolled_back"] = True
        self._write_log(entries)
        return entry
