"""The memory store.

Five kinds of memory, because they behave differently:
  episodic    what happened and when ("I opened the budget at 9 am")          fades in weeks
  semantic    facts and concepts ("my manager is Priya")                         lasts
  procedural  how to do things ("to prepare the report: open budget, ...")     lasts longest
  preference  what you like ("I prefer window seats")                          lasts
  project     facts that belong to one project                                 fades slowly

Every item has an importance. Importance fades with time unless the memory is used (each use "rehearses" it), so old trivia
stops crowding out what matters, but nothing is ever deleted automatically: only you delete memories, and every deletion
or edit is written to the audit log.

Search is by meaning (local embeddings) blended with keyword overlap and importance. If the embedding model is not loaded
yet, keyword search is used.
"""

import json
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from neo.core.atomic import keep_damaged, write_text_atomic

import numpy as np

from neo.facts import tokens
from neo.core.vault import VaultError

EPISODIC, SEMANTIC, PROCEDURAL, PREFERENCE, PROJECT = "episodic", "semantic", "procedural", "preference", "project"
KINDS = (EPISODIC, SEMANTIC, PROCEDURAL, PREFERENCE, PROJECT)
DAY = 86400.0
HALF_LIFE_DAYS = {EPISODIC: 14, SEMANTIC: 365, PROCEDURAL: 730, PREFERENCE: 365, PROJECT: 180}
BASE_IMPORTANCE = {EPISODIC: 0.25, SEMANTIC: 0.5, PROCEDURAL: 0.7, PREFERENCE: 0.6, PROJECT: 0.6}
FADE_BELOW = 0.08
MAX_ITEMS = 5000
IMPORTANT_WORDS = re.compile(r"\b(?:important|never forget|always remember|don'?t forget|crucial|must remember|critical)\b", re.I)

# "my manager is Priya" -> key "manager", value "Priya". The key is what a later, different value would contradict.
_KEYED = [
    re.compile(r"^my (?P<key>[a-z][a-z ]{1,28}?)(?:'s name)? (?:is|are|was) (?P<value>.+)$", re.I),
    re.compile(r"^i (?P<key>live|stay) (?:in|at) (?P<value>.+)$", re.I),
    re.compile(r"^i (?P<key>work) (?:at|for|in) (?P<value>.+)$", re.I),
    re.compile(r"^i(?:'m| am) (?P<key>\d+ years old|from)\s*(?P<value>.*)$", re.I),
]


@dataclass
class MemoryItem:
    id: str
    kind: str
    text: str
    created: float
    updated: float
    last_used: float
    importance: float
    uses: int = 0
    project: str = ""
    tags: list[str] = field(default_factory=list)
    key: str = ""                          # the subject, for contradiction checks ("manager")
    value: str = ""
    source: str = "user"                   # user | learned | system
    superseded_by: str = ""                # replaced by a newer memory: kept for history, not used
    disabled: bool = False                 # set aside while a contradiction is unresolved, or after "neither"
    embedding: list[float] | None = None

    @property
    def active(self) -> bool:
        return not self.superseded_by and not self.disabled


@dataclass
class Conflict:
    id: str
    key: str
    old_id: str
    new_id: str


@dataclass
class AddResult:
    item: MemoryItem
    duplicate: bool = False
    conflict: Conflict | None = None
    replaced: MemoryItem | None = None     # the older value that an explicit correction replaced


@dataclass
class Hit:
    item: MemoryItem
    score: float


def extract_key(text: str) -> tuple[str, str]:
    """("manager", "Priya") from "my manager is Priya"; ("", "") when the sentence is not a keyed fact."""
    cleaned = re.sub(r"\s+", " ", text).strip().rstrip(".!")
    for pattern in _KEYED:
        found = pattern.match(cleaned)
        if found:
            key = re.sub(r"^(?:the|a|an)\s+", "", found.group("key").lower()).strip()
            return key, found.group("value").strip().rstrip(".")
    return "", ""


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", value.lower()).strip()


class MemoryStore:
    def __init__(self, path: Path | None = None, embedder=None, clock: Callable[[], float] = time.time, audit=None, cipher=None):
        self.path = Path(path) if path else None
        self.cipher = cipher                     # encrypts the file at rest when set up (see neo/core/vault.py)
        self.locked = False                      # True when the file exists but cannot be decrypted: never overwritten
        self.embedder = embedder
        self.clock = clock
        self.audit = audit
        self._items: dict[str, MemoryItem] = {}
        self._conflicts: list[Conflict] = []
        self._lock = threading.RLock()
        self.current_project = ""
        self.on_change: Callable[[], None] | None = None
        if self.path:
            self._load()

    # ------------------------------------------------------------------ adding
    def add(self, kind: str, text: str, *, importance: float | None = None, project: str = "", tags=(), source: str = "user",
            correction: bool = False) -> AddResult:
        """Remember something. A duplicate returns the existing memory. A different value for the same subject ("my manager
        is Rohan" after "my manager is Priya") is a contradiction, unless the user said it as a correction, which replaces."""
        if kind not in KINDS:
            raise ValueError(f"unknown memory kind {kind!r}")
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            raise ValueError("nothing to remember")
        with self._lock:
            for existing in self._items.values():
                if existing.active and existing.kind == kind and existing.text.lower().rstrip(".") == text.lower().rstrip("."):
                    existing.uses += 1
                    existing.last_used = self.clock()
                    self._changed()
                    return AddResult(existing, duplicate=True)
            now = self.clock()
            base = BASE_IMPORTANCE[kind] if importance is None else max(0.0, min(1.0, importance))
            if importance is None and IMPORTANT_WORDS.search(text):
                base = max(base, 0.9)
            key, value = extract_key(text) if kind in (SEMANTIC, PREFERENCE, PROJECT) else ("", "")
            item = MemoryItem(uuid.uuid4().hex[:8], kind, text, now, now, now, base, project=project or self.current_project if kind == PROJECT else project,
                              tags=list(tags), key=key, value=value, source=source)
            conflict, replaced = None, None
            if key:
                clash = next((o for o in self._items.values()
                              if o.active and o.key == key and o.kind in (SEMANTIC, PREFERENCE, PROJECT) and _norm(o.value) != _norm(value)), None)
                if clash is not None and correction:
                    clash.superseded_by = item.id
                    replaced = clash
                elif clash is not None:
                    item.disabled = True                            # held aside until the user says which is right
                    conflict = Conflict(uuid.uuid4().hex[:6], key, clash.id, item.id)
                    self._conflicts.append(conflict)
            self._items[item.id] = item
            self._embed([item])
            self._trim()
            self._changed()
            return AddResult(item, conflict=conflict, replaced=replaced)

    def record_event(self, text: str, importance: float | None = None, project: str = "") -> MemoryItem:
        """Episodic memory: something that happened, stamped with the time."""
        return self.add(EPISODIC, text, importance=importance, project=project, source="system").item

    # ------------------------------------------------------------------ contradictions
    @property
    def pending_conflict(self) -> Conflict | None:
        return self._conflicts[0] if self._conflicts else None

    def conflict_question(self) -> str:
        conflict = self.pending_conflict
        if conflict is None:
            return ""
        old, new = self._items[conflict.old_id], self._items[conflict.new_id]
        return (f"Wait. Earlier you told me your {conflict.key} is {old.value}, and now {new.value}. Which is correct? "
                f"Say '{new.value}' for the new one, '{old.value}' for the old one, 'both', or 'neither'.")

    def resolve_conflict(self, answer: str) -> str | None:
        """Apply the user's answer to the oldest pending contradiction. Returns a sentence to say, or None if the answer
        was not an answer (so the question stays open)."""
        conflict = self.pending_conflict
        if conflict is None:
            return None
        old, new = self._items[conflict.old_id], self._items[conflict.new_id]
        said = _norm(answer)
        if len(said.split()) > 7:
            return None                    # a long sentence is a new topic, not the answer
        choice = None
        if re.search(r"\b(?:both|either)\b", said):
            choice = "both"
        elif re.search(r"\b(?:neither|none)\b", said):
            choice = "neither"
        elif _norm(new.value) and _norm(new.value) in said or re.search(r"\b(?:new|newer|latest|second|latter|the new one)\b", said):
            choice = "new"
        elif _norm(old.value) and _norm(old.value) in said or re.search(r"\b(?:old|older|first|former|before|earlier|original)\b", said):
            choice = "old"
        if choice is None:
            return None
        with self._lock:
            if choice == "new":
                old.superseded_by, new.disabled = new.id, False
                text = f"Got it. Your {conflict.key} is {new.value}."
            elif choice == "old":
                new.superseded_by, new.disabled = old.id, False
                text = f"Got it. Your {conflict.key} is {old.value}."
            elif choice == "both":
                new.disabled = False
                text = f"Okay. I'll remember both: {old.value} and {new.value}."
            else:
                old.disabled = new.disabled = True
                text = f"Okay. I've set both aside, so I won't use either {conflict.key}."
            self._conflicts.pop(0)
            self._log("memory_conflict_resolved", key=conflict.key, choice=choice)
            self._changed()
        return text

    # ------------------------------------------------------------------ finding
    def search(self, query: str, *, kind: str | None = None, limit: int = 5, project: str | None = None,
               include_faded: bool = False, touch: bool = True) -> list[Hit]:
        wanted = tokens(query)
        with self._lock:
            pool = [i for i in self._items.values() if i.active and (kind is None or i.kind == kind)
                    and (project is None or i.project == project)]
            now = self.clock()
            if not include_faded:
                pool = [i for i in pool if not self.faded(i, now)]
            if not pool or not query.strip():
                return []
            semantic = self._semantic_scores(query, pool)
            threshold = getattr(self.embedder, "threshold", 0.6)
            hits = []
            for item in pool:
                overlap = len(wanted & tokens(item.text)) / len(wanted) if wanted else 0.0
                sem = semantic.get(item.id, 0.0)
                if overlap == 0 and sem < threshold:
                    continue
                relevance = max(overlap, 0.0) * 0.45 + (max(0.0, sem - threshold * 0.6) / max(1e-6, 1 - threshold * 0.6)) * 0.45
                score = relevance + 0.1 * self.effective_importance(item, now)
                hits.append(Hit(item, score))
            hits.sort(key=lambda h: (-h.score, -h.item.updated))
            hits = hits[:limit]
            if touch:
                for hit in hits:
                    self.rehearse(hit.item)
            return hits

    def _semantic_scores(self, query: str, pool: list[MemoryItem]) -> dict[str, float]:
        if self.embedder is None or not getattr(self.embedder, "ready", False):
            return {}
        try:
            self._embed([i for i in pool if i.embedding is None])
            matrix = np.array([i.embedding for i in pool if i.embedding is not None], dtype=np.float32)
            ids = [i.id for i in pool if i.embedding is not None]
            if not len(ids):
                return {}
            vector = self.embedder.embed([query])[0]
            return dict(zip(ids, (matrix @ vector).tolist()))
        except Exception:
            return {}

    def _embed(self, items: list[MemoryItem]) -> None:
        if not items or self.embedder is None or not getattr(self.embedder, "ready", False):
            return
        try:
            vectors = self.embedder.embed([i.text for i in items])
        except Exception:
            return
        for item, vector in zip(items, vectors):
            item.embedding = [round(float(x), 4) for x in vector]

    def ensure_embeddings(self) -> int:
        """Embed every memory that has no vector yet (after the model finishes loading). Returns how many."""
        with self._lock:
            missing = [i for i in self._items.values() if i.embedding is None and i.active]
            self._embed(missing)
            done = sum(i.embedding is not None for i in missing)
            if done:
                self._changed()
            return done

    # ------------------------------------------------------------------ importance and fading
    def effective_importance(self, item: MemoryItem, now: float | None = None) -> float:
        now = self.clock() if now is None else now
        age_days = max(0.0, (now - item.last_used) / DAY)
        return item.importance * 0.5 ** (age_days / HALF_LIFE_DAYS[item.kind])

    def faded(self, item: MemoryItem, now: float | None = None) -> bool:
        """Low-value and unused: set aside from search (never deleted)."""
        return item.uses == 0 and item.importance < 0.8 and self.effective_importance(item, now) < FADE_BELOW

    def rehearse(self, item: MemoryItem) -> None:
        """A memory that gets used becomes more important and fresh again."""
        item.uses += 1
        item.last_used = self.clock()
        item.importance = min(1.0, item.importance + 0.05)

    # ------------------------------------------------------------------ reviewing, editing, deleting
    def get(self, memory_id: str) -> MemoryItem | None:
        return self._items.get(memory_id)

    def all(self, kind: str | None = None, include_inactive: bool = False) -> list[MemoryItem]:
        with self._lock:
            items = [i for i in self._items.values() if (kind is None or i.kind == kind) and (include_inactive or i.active)]
            return sorted(items, key=lambda i: i.created)

    def numbered(self, kind: str | None = None) -> list[MemoryItem]:
        """The list a person sees: "1. ...", "2. ..." in the order they were made. Edit and delete refer to these numbers."""
        return self.all(kind)

    def edit(self, memory_id: str, new_text: str) -> MemoryItem:
        new_text = re.sub(r"\s+", " ", new_text).strip()
        if not new_text:
            raise ValueError("the new text is empty")
        with self._lock:
            item = self._items[memory_id]
            before = item.text
            item.text, item.updated = new_text, self.clock()
            item.key, item.value = extract_key(new_text) if item.kind in (SEMANTIC, PREFERENCE, PROJECT) else ("", "")
            item.embedding = None
            self._embed([item])
            self._log("memory_edit", id=item.id, kind=item.kind, before=before[:60], after=new_text[:60])
            self._changed()
            return item

    def delete(self, memory_id: str) -> MemoryItem | None:
        """Remove a memory for good. Recorded in the audit log (what it was, so you can see what you removed)."""
        with self._lock:
            item = self._items.pop(memory_id, None)
            if item is None:
                return None
            self._conflicts = [c for c in self._conflicts if memory_id not in (c.old_id, c.new_id)]
            for other in self._items.values():
                if other.superseded_by == memory_id:
                    other.superseded_by = ""
            self._log("memory_delete", id=item.id, kind=item.kind, preview=item.text[:60])
            self._changed()
            return item

    def forget_matching(self, query: str) -> list[MemoryItem]:
        """Delete every memory that mentions all the meaningful words in `query`."""
        wanted = tokens(query)
        if not wanted:
            return []
        gone = [i for i in self.all(include_inactive=True) if wanted <= tokens(i.text)]
        for item in gone:
            self.delete(item.id)
        return gone

    # ------------------------------------------------------------------ episodes and days
    def episodes_between(self, start: float, end: float) -> list[MemoryItem]:
        return sorted((i for i in self._items.values() if i.kind == EPISODIC and i.active and start <= i.created < end),
                      key=lambda i: i.created)

    def stats(self) -> dict:
        items = list(self._items.values())
        return {"total": len(items), **{k: sum(1 for i in items if i.kind == k and i.active) for k in KINDS},
                "faded": sum(self.faded(i) for i in items if i.active), "conflicts": len(self._conflicts),
                "superseded": sum(1 for i in items if i.superseded_by)}

    # ------------------------------------------------------------------ housekeeping
    def _trim(self) -> None:
        """Keep the store bounded: drop the oldest faded episodic items first. Only episodic, only already-faded."""
        if len(self._items) <= MAX_ITEMS:
            return
        victims = sorted((i for i in self._items.values() if i.kind == EPISODIC and self.faded(i)), key=lambda i: i.created)
        for item in victims[: len(self._items) - MAX_ITEMS]:
            del self._items[item.id]

    def _log(self, event: str, **data) -> None:
        if self.audit is not None:
            self.audit.record(event, **data)

    def _changed(self) -> None:
        self._save()
        if self.on_change is not None:
            self.on_change()

    def _save(self) -> None:
        if not self.path or self.locked:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"project": self.current_project, "conflicts": [asdict(c) for c in self._conflicts],
                   "items": [asdict(i) for i in self._items.values()]}
        if self.cipher is not None:
            self.cipher.write_text(self.path, json.dumps(payload))
            return
        write_text_atomic(self.path, json.dumps(payload))

    def _load(self) -> None:
        try:
            text = self.cipher.read_text(self.path) if self.cipher is not None else self.path.read_text(encoding="utf-8")
            if text.startswith("NEOENC1:"):                      # encrypted, but no way to read it here
                raise VaultError("encrypted")
            data = json.loads(text)
        except VaultError:
            self.locked = True                                   # the memory is there but unreadable: keep it safe, change nothing
            if self.audit:
                self.audit.record("memory_locked", file=self.path.name)
            return
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            keep_damaged(self.path, self.audit)        # unreadable: a copy is kept aside, so the next save cannot lose it
            return
        if not isinstance(data, dict):
            return
        self.current_project = str(data.get("project", ""))
        for raw in data.get("items", []):
            try:
                item = MemoryItem(**raw)
            except TypeError:
                continue
            if item.kind in KINDS:
                self._items[item.id] = item
        for raw in data.get("conflicts", []):
            try:
                conflict = Conflict(**raw)
            except TypeError:
                continue
            if conflict.old_id in self._items and conflict.new_id in self._items:
                self._conflicts.append(conflict)
