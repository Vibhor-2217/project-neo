"""The memory manager: what the rest of NEO talks to. It joins the store, the knowledge graph and the habits learner,
and words the answers ("Wait, which is correct?") so the skills stay small."""

import re
import time
from datetime import datetime, timedelta
from typing import Callable

from neo.facts import tokens
from neo.mem.graph import KnowledgeGraph
from neo.mem.store import (EPISODIC, PREFERENCE, PROCEDURAL, PROJECT, SEMANTIC, AddResult, MemoryItem, MemoryStore, extract_key)

FACT_KINDS = (SEMANTIC, PREFERENCE, PROJECT)       # what "facts" means to the older parts of NEO
_PREFERENCE = re.compile(r"^i (?:really |always |usually |generally )?(?:prefer|like|love|hate|dislike|enjoy|can't stand|cannot stand|want)\b", re.I)
_PROCEDURE = re.compile(r"^(?:to|how to)\s+(?P<goal>[^:,]{3,60})[:,]\s*(?P<steps>.{5,})$", re.I)
_CORRECTION = re.compile(r"^(?:actually|no,?|correction[:,]?|update[:,]?|wait,?|sorry,?|i meant|that'?s wrong,?|not that,?)\s+", re.I)


class Memory:
    def __init__(self, store: MemoryStore, graph: KnowledgeGraph | None = None, clock: Callable[[], float] = time.time):
        self.store = store
        self.graph = graph or KnowledgeGraph()
        self.clock = clock

    # ------------------------------------------------------------------ remembering
    def classify(self, text: str) -> str:
        if _PROCEDURE.match(text):
            return PROCEDURAL
        if _PREFERENCE.match(text):
            return PREFERENCE
        return SEMANTIC

    def remember(self, text: str, kind: str | None = None, project: str = "") -> tuple[AddResult, str]:
        """Store a fact. Returns (the result, a sentence to say). A correction ("actually my manager is Rohan") replaces the
        old value; a plain contradiction is held and NEO asks which is right."""
        text = re.sub(r"\s+", " ", text).strip()
        correction = bool(_CORRECTION.match(text))
        text = _CORRECTION.sub("", text).strip() if correction else text
        kind = kind or self.classify(text)
        if kind == SEMANTIC and self.store.current_project and project:
            kind = PROJECT
        result = self.store.add(kind, text, project=project, correction=correction)
        if result.duplicate:
            return result, f"I already know that {text.rstrip('.')}."
        if result.conflict is not None:
            return result, self.store.conflict_question()
        if result.replaced is not None:
            self.graph.unlink_memory(result.replaced.id)
        self.graph.learn(text, result.item.id, self.store.current_project)
        said = f"Okay, I'll remember that {text.rstrip('.')}."
        if result.replaced is not None:
            said = f"Updated. Your {result.item.key} is now {result.item.value}, not {result.replaced.value}."
        return result, said

    def answer_conflict(self, answer: str) -> str | None:
        """The user's reply to "which is correct?": the sentence to say, or None if it was not an answer."""
        conflict = self.store.pending_conflict
        said = self.store.resolve_conflict(answer)
        if said is not None and conflict is not None:
            for memory_id in (conflict.old_id, conflict.new_id):
                item = self.store.get(memory_id)
                if item is not None and not item.active:
                    self.graph.unlink_memory(memory_id)
                elif item is not None:
                    self.graph.learn(item.text, item.id, self.store.current_project)
        return said

    def log_event(self, text: str, importance: float | None = None) -> None:
        self.store.record_event(text, importance, self.store.current_project)

    # ------------------------------------------------------------------ recalling
    def recall(self, query: str, limit: int = 5, kinds: tuple[str, ...] | None = None, touch: bool = True) -> list[MemoryItem]:
        """`touch=False` for probes (a sentence matcher, background for the model): only a real recall makes a memory more important."""
        kinds = kinds or FACT_KINDS
        found: list[MemoryItem] = []
        for hit in self.store.search(query, limit=limit * 2, touch=touch):
            if hit.item.kind in kinds and hit.item not in found:
                found.append(hit.item)
        return found[:limit]

    def about(self, name: str) -> list[str]:
        """Everything known about a person or project: graph sentences first, then memories that mention the name."""
        lines = self.graph.describe(name)
        wanted = tokens(name)
        if wanted:
            for item in self.store.all():
                if wanted <= tokens(item.text) and item.kind != EPISODIC and item.text not in lines:
                    lines.append(item.text if item.text.endswith(".") else item.text + ".")
        return lines

    def procedure(self, query: str, touch: bool = True) -> MemoryItem | None:
        hits = self.store.search(query, kind=PROCEDURAL, limit=1, touch=touch)
        return hits[0].item if hits else None

    # ------------------------------------------------------------------ days
    def day_summary(self, day: datetime) -> list[str]:
        start = datetime(day.year, day.month, day.day).timestamp()
        events = self.store.episodes_between(start, start + 86400)
        return [f"{datetime.fromtimestamp(e.created).strftime('%I:%M %p').lstrip('0')}: {e.text}" for e in events]

    def yesterday(self, now: datetime | None = None) -> list[str]:
        now = now or datetime.fromtimestamp(self.clock())
        return self.day_summary(now - timedelta(days=1))

    # ------------------------------------------------------------------ reviewing and changing
    def listing(self, kind: str | None = None) -> list[str]:
        return [f"{n}. [{i.kind}] {i.text}" for n, i in enumerate(self.store.numbered(kind), 1)]

    def item_number(self, number: int, kind: str | None = None) -> MemoryItem | None:
        items = self.store.numbered(kind)
        return items[number - 1] if 1 <= number <= len(items) else None

    def delete(self, item: MemoryItem) -> None:
        self.store.delete(item.id)
        self.graph.unlink_memory(item.id)

    def edit(self, item: MemoryItem, text: str) -> MemoryItem:
        updated = self.store.edit(item.id, text)
        self.graph.unlink_memory(item.id)
        self.graph.learn(updated.text, updated.id, self.store.current_project)
        return updated

    # ------------------------------------------------------------------ projects
    def set_project(self, name: str) -> None:
        self.store.current_project = name.strip()
        self.store._changed()

    @property
    def project(self) -> str:
        return self.store.current_project

    def project_memories(self, name: str | None = None) -> list[MemoryItem]:
        name = name or self.store.current_project
        return [i for i in self.store.all() if i.project and i.project.lower() == name.lower()]

    def start_background_work(self) -> None:
        """Load the embedding model without blocking, then embed anything saved while it was loading."""
        import threading

        def work():
            self.store.embedder.warm_up()
            self.store.ensure_embeddings()

        if self.store.embedder is not None and not getattr(self.store.embedder, "ready", True):
            threading.Thread(target=work, name="memory-embeddings", daemon=True).start()

    @staticmethod
    def keyed(text: str) -> tuple[str, str]:
        return extract_key(text)
