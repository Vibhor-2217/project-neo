"""What NEO has learned from the internet, kept on this laptop: data/knowledge/facts.jsonl.

Each line is one fact with its topic, source, link and when it was fetched, so an answer can say where it came from and how fresh
it is. Search is by shared words (BM25), so it works with no model at all. News older than 30 days and anything beyond 4000 facts
is pruned. Personal data never goes in here: only what was read from public sources.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

_STOP = set("a an the of in on at to for is are was were be been what who when where which how why do does did tell me about "
            "your you i my and or with from by as it its this that these those latest current news today now right please "
            "thoughts think know any there".split())
MAX_FACTS = 4000
NEWS_DAYS = 30


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and (len(w) > 1 or w.isdigit())]


@dataclass
class Stored:
    topic: str
    text: str
    source: str
    url: str
    kind: str              # "reference" (encyclopaedia) or "news"
    fetched: float
    published: str = ""

    def age_text(self, now: float) -> str:
        hours = (now - self.fetched) / 3600
        return "just now" if hours < 1 else f"{int(hours)} hours ago" if hours < 48 else f"{int(hours / 24)} days ago"


class KnowledgeStore:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self._lock = threading.Lock()
        self.items: list[Stored] = []
        if self.path is not None and self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    self.items.append(Stored(**json.loads(line)))
                except (ValueError, TypeError):
                    continue

    def add(self, facts: list, kind: str) -> int:
        """Store new facts (a fact already known by its text is refreshed, not repeated). Returns how many were new."""
        now, added = self.clock(), 0
        with self._lock:
            known = {item.text: item for item in self.items}
            for fact in facts:
                if fact.text in known:
                    known[fact.text].fetched = now
                    continue
                item = Stored(fact.topic, fact.text, fact.source, fact.url, kind, now, getattr(fact, "published", ""))
                self.items.append(item)
                known[fact.text] = item
                added += 1
            self._prune(now)
            self._save()
        return added

    def _prune(self, now: float) -> None:
        self.items = [i for i in self.items if i.kind != "news" or now - i.fetched < NEWS_DAYS * 86400]
        if len(self.items) > MAX_FACTS:
            self.items = sorted(self.items, key=lambda i: i.fetched)[-MAX_FACTS:]

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(asdict(i), ensure_ascii=False) + "\n" for i in self.items), encoding="utf-8")
        tmp.replace(self.path)

    def search(self, query: str, limit: int = 4, max_age_s: float | None = None) -> list[Stored]:
        """Best facts for the query by BM25, newer first when tied. `max_age_s`: only facts fetched within that time."""
        wanted = words(query)
        if not wanted:
            return []
        now = self.clock()
        with self._lock:
            pool = [i for i in self.items if max_age_s is None or now - i.fetched <= max_age_s]
        if not pool:
            return []
        docs = [Counter(words(i.topic + " " + i.text)) for i in pool]
        avg = sum(sum(d.values()) for d in docs) / len(docs) or 1.0
        df = Counter(w for d in docs for w in set(d))
        scored = []
        for item, doc in zip(pool, docs):
            length = sum(doc.values()) or 1
            score = 0.0
            for w in set(wanted):
                if w in doc:
                    idf = math.log(1 + (len(docs) - df[w] + 0.5) / (df[w] + 0.5))
                    score += idf * doc[w] * 2.2 / (doc[w] + 1.2 * (0.25 + 0.75 * length / avg))
            covered = sum(1 for w in set(wanted) if w in doc) / len(set(wanted))
            if score > 0 and covered >= 0.5:
                scored.append((score * covered, item.fetched, item))
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        return [s[2] for s in scored[:limit]]

    def count(self) -> tuple[int, int]:
        with self._lock:
            return sum(1 for i in self.items if i.kind == "news"), sum(1 for i in self.items if i.kind != "news")

    def newest(self) -> float:
        with self._lock:
            return max((i.fetched for i in self.items), default=0.0)
