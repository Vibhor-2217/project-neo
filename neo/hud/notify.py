"""The notification centre: alerts and reminders that happened while you were not looking, kept until you read them."""

import json
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

MAX_ITEMS = 200


@dataclass
class Notification:
    id: int
    time: float
    level: str                # info | warning | alert
    source: str
    text: str
    read: bool = False


class NotificationCentre:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path, self.clock = (Path(path) if path else None), clock
        self._items: list[Notification] = []
        self._lock = threading.Lock()
        self._next = 1
        if self.path:
            self._load()

    def add(self, text: str, level: str = "info", source: str = "") -> Notification:
        text = " ".join(str(text).split())[:300]
        with self._lock:
            note = Notification(self._next, self.clock(), level if level in ("info", "warning", "alert") else "info", source, text)
            self._next += 1
            self._items.append(note)
            del self._items[:-MAX_ITEMS]
            self._save()
        return note

    def items(self, unread_only: bool = False) -> list[Notification]:
        with self._lock:
            return [n for n in reversed(self._items) if not (unread_only and n.read)]

    def unread_count(self) -> int:
        with self._lock:
            return sum(1 for n in self._items if not n.read)

    def mark_read(self, ids: list[int] | None = None) -> int:
        with self._lock:
            changed = 0
            for n in self._items:
                if not n.read and (ids is None or n.id in ids):
                    n.read, changed = True, changed + 1
            self._save()
        return changed

    def clear_read(self) -> int:
        with self._lock:
            before = len(self._items)
            self._items = [n for n in self._items if not n.read]
            self._save()
            return before - len(self._items)

    def view(self) -> dict:
        return {"unread": self.unread_count(), "items": [asdict(n) for n in self.items()][:60]}

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps([asdict(n) for n in self._items]), encoding="utf-8")

    def _load(self) -> None:
        try:
            for raw in json.loads(self.path.read_text(encoding="utf-8")):
                self._items.append(Notification(**raw))
        except (OSError, ValueError, TypeError):
            self._items = []
        self._next = max((n.id for n in self._items), default=0) + 1
