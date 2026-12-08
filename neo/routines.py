"""Routines ("protocols"): a named list of commands that NEO runs one after another.

"Save the last three commands as routine work" records what you just did; "run the work protocol"
replays it. Each step is an ordinary command, so every step still goes through the same safety checks
and asks for confirmation where it normally would. A routine can never do more than you could say.
"""

import json
import re
from pathlib import Path

from neo.core.atomic import keep_damaged, write_text_atomic

MAX_STEPS = 10


def routine_key(name: str) -> str:
    """"The Work Protocol" and "work" are the same routine."""
    words = re.sub(r"[^a-z0-9 ]", " ", name.lower()).split()
    return " ".join(w for w in words if w not in ("the", "my", "routine", "protocol", "macro"))


class RoutineStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._routines: dict[str, list[str]] = {}
        self._load()

    def save(self, name: str, commands: list[str]) -> str:
        key = routine_key(name)
        if not key:
            raise ValueError("what should the routine be called?")
        if not commands:
            raise ValueError("there is nothing to save yet")
        self._routines[key] = [c.strip() for c in commands][-MAX_STEPS:]
        self._write()
        return key

    def get(self, name: str) -> list[str] | None:
        return self._routines.get(routine_key(name))

    def delete(self, name: str) -> bool:
        removed = self._routines.pop(routine_key(name), None) is not None
        if removed:
            self._write()
        return removed

    def names(self) -> list[str]:
        return sorted(self._routines)

    def _write(self) -> None:
        write_text_atomic(self.path, json.dumps(self._routines, indent=2))

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self._routines = {str(k): [str(c) for c in v] for k, v in data.items() if isinstance(v, list)}
        except (OSError, ValueError, AttributeError):
            keep_damaged(self.path)                  # a copy of a damaged file is kept aside before starting empty
            self._routines = {}
