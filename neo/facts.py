"""Long-term memory: what NEO knows about you and your world.

Short-term memory (memory.py) is the last few exchanges. This is the lasting kind:
"my manager is Priya", "my resume is the one called final", "I prefer to be called boss".
Everything is stored in one readable file, data/memory.json, so you can see, edit or delete it.

Retrieval is plain keyword overlap, with no model and no network, so it is instant. The facts that
match a question are handed to the language model as background, which is what lets NEO answer
"who is my manager?" the way a person who knows you would.
"""

import json
import re
import time
from pathlib import Path
from typing import Callable

from neo.core.atomic import keep_damaged, write_text_atomic

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "to", "of", "in", "on", "at", "for", "and", "or", "my", "your",
    "i", "me", "you", "it", "that", "this", "with", "about", "what", "who", "which", "do", "does", "did", "know",
    "remember", "tell", "have", "has", "had", "by", "from", "as", "so", "any", "anything", "something", "everything",
}


def tokens(text: str) -> set[str]:
    """The meaningful words of a sentence, lightly reduced ("managers" and "manager" match)."""
    out = set()
    for word in re.findall(r"[a-z0-9']+", text.lower()):
        word = word.removesuffix("'s")
        if word in STOPWORDS or len(word) < 2:
            continue
        out.add(word[:-1] if len(word) > 3 and word.endswith("s") else word)
    return out


class FactStore:
    """The older, simple interface to lasting facts. With a `Memory` attached (see neo.mem) the facts live there, so they are
    searched by meaning, can contradict each other, fade, and appear in the knowledge graph; without one, the plain file is used."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self.clock = clock
        self._facts: list[dict] = []
        self._profile: dict = {}
        self.memory = None                 # a neo.mem.manager.Memory, attached by build_app
        self.last_note = ""                # something the user must hear after the last add ("which one is correct?")
        self._migrated = False
        self._load()

    def attach(self, memory) -> None:
        """Move to the richer memory. Facts already in the file are copied across once; the file itself is left as it was."""
        self.memory = memory
        if self._facts and not self._migrated:
            for fact in self._facts:
                try:
                    memory.remember(fact["text"])
                except ValueError:
                    pass
            self._migrated = True
            self._save()

    # ---- facts ----------------------------------------------------------------------------------
    def add(self, text: str) -> dict:
        text = re.sub(r"\s+", " ", text).strip().rstrip(".")
        if not text:
            raise ValueError("nothing to remember")
        if self.memory is not None:
            result, said = self.memory.remember(text)
            self.last_note = said if result.conflict is not None or result.replaced is not None else ""
            return {"id": result.item.id, "text": result.item.text, "ts": result.item.created}
        for fact in self._facts:
            if fact["text"].lower() == text.lower():
                return fact                                  # already known
        fact = {"id": max((f["id"] for f in self._facts), default=0) + 1, "text": text, "ts": self.clock()}
        self._facts.append(fact)
        self._save()
        return fact

    def search(self, query: str, limit: int = 5, touch: bool = False) -> list[str]:
        """Known facts that share words with `query`, best match first (newer first when tied). Only a recall the owner asked for
        passes `touch=True`; matchers and background lookups for the model leave importance alone (P11)."""
        if self.memory is not None:
            return [i.text for i in self.memory.recall(query, limit=limit, touch=touch)]
        wanted = tokens(query)
        if not wanted:
            return []
        scored = [(len(wanted & tokens(f["text"])), f["ts"], f["text"]) for f in self._facts]
        return [text for score, _, text in sorted(scored, reverse=True) if score > 0][:limit]

    def forget(self, query: str) -> list[str]:
        """Remove the facts that mention every meaningful word of `query`. Returns what was removed."""
        wanted = tokens(query)
        if not wanted:
            return []
        if self.memory is not None:
            gone_items = [i for i in self.memory.store.all(include_inactive=True)
                          if i.kind in ("semantic", "preference", "project") and wanted <= tokens(i.text)]
            for item in gone_items:
                self.memory.delete(item)
            return [i.text for i in gone_items]
        gone = [f for f in self._facts if wanted <= tokens(f["text"])]
        if gone:
            self._facts = [f for f in self._facts if f not in gone]
            self._save()
        return [f["text"] for f in gone]

    def forget_all(self) -> list[str]:
        """Remove every remembered fact, preference and project note. Returns what was removed."""
        if self.memory is not None:
            gone_items = [i for i in self.memory.store.all(include_inactive=True) if i.kind in ("semantic", "preference", "project")]
            for item in gone_items:
                self.memory.delete(item)
            return [i.text for i in gone_items]
        gone, self._facts = [f["text"] for f in self._facts], []
        self._save()
        return gone

    def all(self) -> list[str]:
        if self.memory is not None:
            return [i.text for i in self.memory.store.all() if i.kind in ("semantic", "preference", "project")]
        return [f["text"] for f in self._facts]

    def count(self) -> int:
        return len(self.all())

    # ---- who you are -----------------------------------------------------------------------------
    def profile(self, key: str, default=None):
        return self._profile.get(key, default)

    def set_profile(self, key: str, value) -> None:
        self._profile[key] = value
        self._save()

    # ---- storage ------------------------------------------------------------------------------------
    def _save(self) -> None:
        data = {"profile": self._profile, "facts": self._facts}
        if self._migrated:
            data["migrated"] = True            # the facts above were copied into the richer memory: do not copy them again
        write_text_atomic(self.path, json.dumps(data, indent=2))

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._migrated = bool(data.get("migrated"))
            self._facts = [f for f in data.get("facts", []) if isinstance(f, dict) and "text" in f]
            self._profile = data.get("profile", {}) if isinstance(data.get("profile"), dict) else {}
        except (OSError, ValueError, AttributeError):
            keep_damaged(self.path)
            self._facts, self._profile = [], {}      # a damaged file must never stop NEO from starting
