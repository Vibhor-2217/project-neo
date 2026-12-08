"""Evidence that a phrase really names something on this computer.

The old rules treated "open anything" as "open a folder or file called anything". Now a name is only treated as a
file or folder when there is a reason to: it is a shortcut like "desktop", it matches an item that exists, it is on the
list NEO just showed, or the sentence says "folder" or "file". Everything else is a conversation or a question.
"""

import re
import time
from pathlib import Path

from neo.brain.text import clean_sentence
from neo.paths import is_hidden, match_priority, name_key, normalise_text, query_tokens

_SKIP = {"open", "close", "read", "list", "show", "find", "launch", "start", "go", "to", "the", "my", "a", "an", "me", "out",
         "display", "view", "what", "whats", "is", "in", "inside", "on", "of", "from", "under", "contents", "content"}


class FsEvidence:
    def __init__(self, roots, aliases, apps=(), sites=(), extra_names=lambda: [], ttl: float = 60.0,
                 clock=time.monotonic, depth: int = 3, cap: int = 6000):
        self.roots = [Path(r) for r in roots]
        self.aliases = {normalise_text(a) for a in aliases}
        self.apps = {normalise_text(a) for a in apps}
        self.sites = {normalise_text(s) for s in sites}
        self.extra_names = extra_names          # names on screen right now (the last listing)
        self.ttl, self.clock, self.depth, self.cap = ttl, clock, depth, cap
        self._names: list[str] = []
        self._loaded = -1e9

    # ------------------------------------------------------------------ the names that exist
    def names(self) -> list[str]:
        """Names of items up to two levels below the allowed folders. Cached for a minute."""
        if self.clock() - self._loaded > self.ttl:
            self._names = self._scan()
            self._loaded = self.clock()
        return self._names

    def refresh(self) -> None:
        self._loaded = -1e9

    def _scan(self) -> list[str]:
        found: list[str] = []
        stack = [(root, 0) for root in self.roots]
        deadline = self.clock() + 1.0                    # never hold up a reply for more than a second
        while stack and len(found) < self.cap and self.clock() < deadline:
            directory, level = stack.pop()
            try:
                children = list(directory.iterdir())
            except OSError:
                continue
            for child in children:
                if is_hidden(child.name):
                    continue
                found.append(child.name)
                if level + 1 < self.depth:
                    try:
                        if child.is_dir():
                            stack.append((child, level + 1))
                    except OSError:
                        pass
        return found

    # ------------------------------------------------------------------ questions NEO asks
    def target_of(self, sentence: str) -> str:
        """The part of a sentence that names the thing: "open the first folder on desktop" -> "first folder on desktop"."""
        words = [w for w in clean_sentence(sentence).split()]
        while words and words[0].lower() in _SKIP:
            words.pop(0)
        return " ".join(words)

    def is_shortcut(self, phrase: str) -> bool:
        key = normalise_text(phrase)
        stripped = normalise_text(" ".join(w for w in key.split() if w not in {"the", "my", "a", "an", "folder", "directory"}))
        return key in self.aliases or stripped in self.aliases

    def names_something(self, phrase: str) -> bool:
        """True if the phrase is a shortcut, an app, a website, an item on the screen, or matches a real file or folder."""
        phrase = self.target_of(phrase) if len(phrase.split()) > 1 else phrase
        key = normalise_text(phrase)
        if not key:
            return False
        if re.match(r"^[a-z]:\\", phrase.strip(), re.I):
            try:
                if Path(phrase.strip()).exists():
                    return True               # a full path that exists; the safety layer decides whether it may be read
            except OSError:
                return True                   # Windows refuses even to look: let the safety layer say no, clearly
        if self.is_shortcut(phrase) or key in self.apps or key in self.sites:
            return True
        tokens = query_tokens(phrase)
        if not tokens or all(len(t) < 3 and not t.isdigit() for t in tokens):
            return False
        pool = list(self.extra_names()) + self.names()
        for name in pool:
            priority = match_priority(phrase, name)
            if priority is not None and priority <= 2:
                return True
            if priority == 3 and len(name_key(phrase)) >= 6:
                return True
        return False
