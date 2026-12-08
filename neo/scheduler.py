"""Timers, alarms and reminders.

Items are saved to a small JSON file, so a timer set before NEO was closed still
fires when NEO starts again (it is reported as "due" straight away).
The scheduler only keeps track of time. The assistant loop asks it which items
are due and speaks them.
"""

import json
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from neo.core.atomic import keep_damaged, write_text_atomic


@dataclass
class Timer:
    id: int
    due: float          # epoch seconds
    label: str = ""     # "drink water" for a reminder, "" for a plain timer
    kind: str = "timer"  # "timer" | "reminder" | "alarm"


def format_duration(seconds: float) -> str:
    """90 -> "1 minute 30 seconds". Used in spoken replies."""
    seconds = max(0, int(round(seconds)))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if secs or not parts:
        parts.append(f"{secs} second{'s' if secs != 1 else ''}")
    return " ".join(parts)


class Scheduler:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self._lock = threading.Lock()
        self._timers: list[Timer] = []
        self._next_id = 1
        self._load()

    def add(self, seconds: float, label: str = "", kind: str = "timer") -> Timer:
        with self._lock:
            timer = Timer(self._next_id, self.clock() + max(1.0, float(seconds)), label.strip(), kind)
            self._next_id += 1
            self._timers.append(timer)
            self._save()
            return timer

    def pending(self) -> list[Timer]:
        with self._lock:
            return sorted(self._timers, key=lambda t: t.due)

    def pop_due(self) -> list[Timer]:
        """Remove and return every timer whose time has come."""
        with self._lock:
            now = self.clock()
            due = [t for t in self._timers if t.due <= now]
            if due:
                self._timers = [t for t in self._timers if t.due > now]
                self._save()
            return sorted(due, key=lambda t: t.due)

    def cancel_all(self) -> int:
        with self._lock:
            count = len(self._timers)
            self._timers = []
            self._save()
            return count

    def cancel_kind(self, kind: str) -> list[Timer]:
        """Cancel only one kind ("reminder"), leaving timers and alarms running. Returns what was cancelled."""
        with self._lock:
            gone = [t for t in self._timers if t.kind == kind]
            if gone:
                self._timers = [t for t in self._timers if t.kind != kind]
                self._save()
            return gone

    def _save(self) -> None:
        if self.path is None:
            return
        write_text_atomic(self.path, json.dumps([asdict(t) for t in self._timers]))

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._timers = [Timer(**item) for item in data]
        except (OSError, ValueError, TypeError):
            keep_damaged(self.path)
            self._timers = []  # a damaged file must never stop NEO from starting (a copy of it is kept aside)
        self._next_id = max((t.id for t in self._timers), default=0) + 1
