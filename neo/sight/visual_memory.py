"""What the camera remembers: enrolled people's face templates and short-lived sightings ("cell phone, left of the desk, 21:03").

Both stores are encrypted at rest (neo/core/vault.py, key in the Windows Credential Manager). A store that cannot be decrypted is
*locked*: it is never replaced by an empty plaintext file. Sightings expire on their own; see docs/CAMERA_PRIVACY_DESIGN.md.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from neo.sight.faces import MATCH_THRESHOLD, similarity

MAX_TEMPLATES = 8              # per person: a few angles and lights
MAX_SIGHTINGS = 2000


class StoreLocked(Exception):
    """The encrypted store exists but cannot be read (missing or wrong key)."""


class _EncryptedJson:
    def __init__(self, path: Path, cipher, default):
        self.path, self.cipher, self.default = Path(path), cipher, default
        self._lock = threading.RLock()

    def load(self):
        if not self.path.exists():
            return json.loads(json.dumps(self.default))
        raw = self.path.read_text(encoding="utf-8")
        if not raw.startswith("NEOENC1:"):
            raise StoreLocked(f"{self.path.name} is not encrypted, so I won't trust it")
        try:
            return json.loads(self.cipher.decrypt(raw))
        except Exception as exc:
            raise StoreLocked(f"{self.path.name} cannot be decrypted (the key in the Credential Manager is missing or different)") from exc

    def save(self, data) -> None:
        from neo.core.atomic import write_text_atomic
        write_text_atomic(self.path, self.cipher.encrypt(json.dumps(data)))

    def erase(self) -> None:
        self.path.unlink(missing_ok=True)


def _clean_name(name: str) -> str:
    name = re.sub(r"[^\w .'-]", "", str(name or "")).strip()[:40]
    if not name:
        raise ValueError("whose face is it? Say a name")
    return name


class PeopleRegistry:
    """Face templates of people who agreed to be recognised. Nothing about anyone else is kept."""

    def __init__(self, path: Path, cipher, now: Callable[[], float] = time.time, threshold: float = MATCH_THRESHOLD):
        self.store, self.now, self.threshold = _EncryptedJson(path, cipher, {}), now, threshold

    def names(self) -> list[str]:
        return sorted(self.store.load())

    def enrol(self, name: str, templates: list[np.ndarray], consent_note: str) -> int:
        name = _clean_name(name)
        if not templates:
            raise ValueError("I didn't get a clear face to remember")
        with self.store._lock:
            people = self.store.load()
            entry = people.get(name, {"templates": [], "consent": []})
            entry["templates"] = (entry["templates"] + [list(map(float, t)) for t in templates])[-MAX_TEMPLATES:]
            entry["consent"].append({"at": int(self.now()), "how": consent_note[:120]})
            people[name] = entry
            self.store.save(people)
        return len(entry["templates"])

    def forget(self, name: str) -> bool:
        with self.store._lock:
            people = self.store.load()
            match = next((n for n in people if n.lower() == str(name).strip().lower()), None)
            if match is None:
                return False
            del people[match]
            self.store.save(people) if people else self.store.erase()
            return True

    def forget_all(self) -> int:
        count = len(self.names()) if self.store.path.exists() else 0
        self.store.erase()
        return count

    def identify(self, vector: np.ndarray, people: dict | None = None) -> tuple[str | None, float]:
        """(name, similarity) of the best enrolled match above the threshold, else (None, best similarity)."""
        people = self.store.load() if people is None else people
        best_name, best = None, -1.0
        for name, entry in people.items():
            score = max((similarity(vector, t) for t in entry["templates"]), default=-1.0)
            if score > best:
                best_name, best = name, score
        return (best_name, best) if best >= self.threshold else (None, best)


def place_of(box, width: int, height: int) -> str:
    """"on the left, near the bottom of the view": coarse on purpose, enough to find a thing, not to map a room."""
    cx, cy = (box[0] + box[2]) / 2 / max(width, 1), (box[1] + box[3]) / 2 / max(height, 1)
    horizontal = "on the left" if cx < 0.34 else "on the right" if cx > 0.66 else "in the middle"
    vertical = "near the top" if cy < 0.34 else "near the bottom" if cy > 0.66 else ""
    return f"{horizontal}{', ' + vertical if vertical else ''} of the camera's view"


class Sightings:
    """Objects and enrolled people the camera saw, each kept only for its retention period."""

    def __init__(self, path: Path, cipher, now: Callable[[], float] = time.time, object_days: float = 7, people_hours: float = 24):
        self.store, self.now = _EncryptedJson(path, cipher, {"objects": {}, "people": {}}), now
        self.object_s, self.people_s = object_days * 86400, people_hours * 3600
        self._pending: dict[str, dict] = {}
        self._last_flush = 0.0

    def _purge(self, data: dict) -> dict:
        t = self.now()
        data["objects"] = {k: v for k, v in data.get("objects", {}).items() if t - v["at"] < self.object_s}
        data["people"] = {k: v for k, v in data.get("people", {}).items() if t - v["at"] < self.people_s}
        return data

    def note(self, kind: str, label: str, where: str, flush_every: float = 30.0) -> None:
        """Remember the latest sighting of each thing. Written to disk at most every `flush_every` seconds (not every frame)."""
        with self.store._lock:
            self._pending[f"{kind}:{label}"] = {"kind": kind, "label": label, "where": where, "at": self.now()}
            if self.now() - self._last_flush >= flush_every:
                self.flush()

    def flush(self) -> None:
        with self.store._lock:
            data = self.store.load()
            old_count = sum(len(bucket) for bucket in data.values())
            for entry in self._pending.values():
                bucket = "people" if entry["kind"] == "person" else "objects"
                data[bucket][entry["label"]] = {"where": entry["where"], "at": entry["at"]}
            if len(data["objects"]) > MAX_SIGHTINGS:
                data["objects"] = dict(sorted(data["objects"].items(), key=lambda kv: kv[1]["at"])[-MAX_SIGHTINGS:])
            self._purge(data)
            if self._pending or sum(len(bucket) for bucket in data.values()) != old_count:
                if any(data.values()):
                    self.store.save(data)
                else:
                    self.store.erase()
            self._pending.clear()
            self._last_flush = self.now()

    def last(self, label: str, kind: str = "object") -> dict | None:
        self.flush()
        data = self._purge(self.store.load())
        bucket = data["people" if kind == "person" else "objects"]
        key = next((k for k in bucket if k.lower() == label.lower()), None)
        return dict(bucket[key], label=key) if key else None

    def summary(self) -> dict:
        self.flush()
        data = self._purge(self.store.load())
        return {"objects": len(data["objects"]), "people": len(data["people"])}

    def erase(self) -> None:
        with self.store._lock:
            self._pending.clear()
            self.store.erase()
