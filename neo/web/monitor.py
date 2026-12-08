"""Watching a page for you: a price, whether something is in stock, or any change to the page.

Each watch is stored in data/watches.json. A check fetches the page politely (the same robots, rate and address rules as everything
else), compares it with last time, and says what changed. Nothing is bought, submitted or clicked.
"""

import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from neo.web.extract import availability, find_prices

KINDS = ("price", "availability", "change")
MAX_WATCHES = 20
MIN_INTERVAL_MIN = 15


@dataclass
class Watch:
    id: str
    url: str
    kind: str
    created: float
    label: str = ""
    last_value: str = ""
    last_checked: float = 0.0
    below: float | None = None                   # for a price watch: only speak up when it falls under this
    history: list[list] = field(default_factory=list)      # [[time, value], ...] the last 30 values


def _number(price: str) -> float | None:
    digits = re.sub(r"[^\d.]", "", price.replace(",", ""))
    try:
        return float(digits)
    except ValueError:
        return None


class WatchStore:
    def __init__(self, path: Path | None = None, clock: Callable[[], float] = time.time):
        self.path, self.clock = (Path(path) if path else None), clock
        self.watches: dict[str, Watch] = {}
        self._lock = threading.Lock()
        if self.path:
            self._load()

    def add(self, url: str, kind: str, label: str = "", below: float | None = None) -> Watch:
        if kind not in KINDS:
            raise ValueError(f"I can watch a price, availability, or any change, not '{kind}'")
        if len(self.watches) >= MAX_WATCHES:
            raise ValueError(f"I can keep {MAX_WATCHES} watches at most")
        watch = Watch(uuid.uuid4().hex[:6], url, kind, self.clock(), label or url, below=below)
        with self._lock:
            self.watches[watch.id] = watch
        self._save()
        return watch

    def remove(self, key: str) -> Watch | None:
        found = next((w for w in self.watches.values() if key in (w.id, w.label, w.url)), None)
        if found:
            with self._lock:
                del self.watches[found.id]
            self._save()
        return found

    @staticmethod
    def observe(watch: Watch, text: str) -> str:
        """The value of this watch on a page's text: the first price, the stock state, or a hash of the readable text."""
        if watch.kind == "price":
            prices = find_prices(text, 1)
            return prices[0] if prices else "no price found"
        if watch.kind == "availability":
            return availability(text)
        return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()[:16]

    def check(self, watch: Watch, fetch: Callable[[str], tuple[str, str]]) -> str | None:
        """Look at the page once. Returns a sentence if something worth telling happened, else None."""
        title, text = fetch(watch.url)
        value = self.observe(watch, text)
        previous, now = watch.last_value, self.clock()
        watch.last_value, watch.last_checked = value, now
        watch.history = (watch.history + [[now, value]])[-30:]
        self._save()
        if not previous or previous == value:
            return None
        if watch.kind == "price":
            old, new = _number(previous), _number(value)
            if watch.below is not None and (new is None or new >= watch.below):
                return None
            direction = "dropped" if old is not None and new is not None and new < old else "changed"
            return f"The price of {watch.label} {direction} from {previous} to {value}."
        if watch.kind == "availability":
            return f"{watch.label} is now {value} (it was {previous})."
        return f"{watch.label} has changed since I last looked."

    def check_all(self, fetch: Callable[[str], tuple[str, str]]) -> list[str]:
        out = []
        for watch in list(self.watches.values()):
            try:
                said = self.check(watch, fetch)
            except Exception:
                continue
            if said:
                out.append(said)
        return out

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([asdict(w) for w in self.watches.values()]), encoding="utf-8")

    def _load(self) -> None:
        try:
            for raw in json.loads(self.path.read_text(encoding="utf-8")):
                self.watches[raw["id"]] = Watch(**raw)
        except (OSError, ValueError, TypeError, KeyError):
            self.watches = {}


class WatchMonitor:
    """Checks every watch now and then while NEO runs, and tells you through `on_change`. Off unless you start it."""

    def __init__(self, store: WatchStore, fetch, on_change: Callable[[str], None], interval_min: float = 60.0, registry=None):
        self.store, self.fetch, self.on_change = store, fetch, on_change
        self.interval = max(MIN_INTERVAL_MIN, interval_min) * 60
        self._stop = threading.Event()
        self.registry = registry

    def start(self) -> None:
        def loop():
            while not self._stop.wait(self.interval):
                for sentence in self.store.check_all(self.fetch):
                    self.on_change(sentence)

        threading.Thread(target=loop, name="web-watch", daemon=True).start()
        if self.registry is not None:
            self.registry.add_hook("web-watch", self.stop)

    def stop(self) -> None:
        self._stop.set()
