"""Noticing what you do again and again, and offering to turn it into a routine.

NEO watches the commands that worked. When the same short sequence (two to four commands in a row) has happened three times, in
at least two different sessions, it offers once: "I noticed you often do A, then B. Shall I save that as a routine?"
It never saves anything without your yes, and a routine can never do more than the same commands could do one at a time.
"""

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from neo.core.vault import VaultError

# commands that say nothing about a habit: answers to questions, control words, meta commands
_IGNORED = re.compile(r"^(?:yes|no|okay|ok|repeat|dry run|stand down|resume|clear|read more|read them out|close it|"
                      r"save .*routine|run .*(?:routine|protocol)|make a plan|plan\b)", re.I)
MAX_HISTORY = 300


@dataclass
class Proposal:
    steps: list[str]
    name: str


class WorkflowLearner:
    def __init__(self, path: Path | None = None, clock=time.time, min_repeats: int = 3, min_sessions: int = 2, cipher=None):
        self.path = Path(path) if path else None
        self.cipher, self.locked = cipher, False
        self.clock = clock
        self.min_repeats, self.min_sessions = min_repeats, min_sessions
        self.history: list[dict] = []
        self.proposed: list[str] = []
        if self.path:
            self._load()

    def observe(self, command: str, session: str) -> Proposal | None:
        """Record a command that worked. Returns a proposal the first time a sequence qualifies."""
        command = re.sub(r"\s+", " ", command).strip().lower().rstrip(".!?")
        if not command or _IGNORED.match(command):
            return None
        self.history.append({"c": command, "t": self.clock(), "s": session})
        del self.history[:-MAX_HISTORY]
        proposal = self._find()
        self._save()
        return proposal

    def decline(self, steps: list[str]) -> None:
        """"No" is remembered: the same sequence is never offered again."""
        key = self._key(steps)
        if key not in self.proposed:
            self.proposed.append(key)
            self._save()

    @staticmethod
    def _key(steps: list[str]) -> str:
        """The same set of commands counts as one habit whatever order it is rotated into ("A then B" and "B then A")."""
        return " | ".join(sorted(steps))

    # ------------------------------------------------------------------ finding a pattern that ends with the latest command
    def _find(self) -> Proposal | None:
        commands = [h["c"] for h in self.history]
        for length in (4, 3, 2):
            if len(commands) < length:
                continue
            tail = commands[-length:]
            if len(set(tail)) < 2:
                continue
            key = self._key(tail)
            if key in self.proposed:
                continue
            starts = [i for i in range(len(commands) - length + 1) if commands[i:i + length] == tail]
            # count occurrences that do not overlap
            count, last_end, sessions = 0, -1, set()
            for i in starts:
                if i > last_end:
                    count += 1
                    last_end = i + length - 1
                    sessions.add(self.history[i]["s"])
            if count >= self.min_repeats and len(sessions) >= self.min_sessions:
                self.proposed.append(key)
                return Proposal(tail, self._name(tail))
        return None

    @staticmethod
    def _name(steps: list[str]) -> str:
        words = re.findall(r"[a-z]+", steps[0])
        return " ".join(words[:2]) or "routine"

    # ------------------------------------------------------------------ storage
    def _save(self) -> None:
        if not self.path or self.locked:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"history": self.history, "proposed": self.proposed})
        if self.cipher is not None:
            self.cipher.write_text(self.path, text)
        else:
            self.path.write_text(text, encoding="utf-8")

    def _load(self) -> None:
        try:
            text = self.cipher.read_text(self.path) if self.cipher is not None else self.path.read_text(encoding="utf-8")
            if text.startswith("NEOENC1:"):
                raise VaultError("encrypted")
            data = json.loads(text)
            self.history = [h for h in data.get("history", []) if isinstance(h, dict) and {"c", "t", "s"} <= set(h)]
            self.proposed = [p for p in data.get("proposed", []) if isinstance(p, str)]
        except VaultError:
            self.locked = True
            self.history, self.proposed = [], []
        except (OSError, ValueError, AttributeError):
            self.history, self.proposed = [], []
