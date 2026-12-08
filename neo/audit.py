"""Audit log: a permanent record of what NEO was asked and what it did.

Each line of a file is one JSON object (JSON Lines format). Lines are only
ever appended, never edited, so the history can be trusted. Since 29 Nov 2026 the log
is a folder with one file per day: logs/audit/YYYY/MM/YYYY-MM-DD.jsonl. The older single
file, logs/audit.jsonl, is kept unchanged and read first. Every line carries the
task and agent that acted (see neo.core.context) and has anything that looks like a
credential hidden before it is written.
"""

import json
import re
import threading
import time
from pathlib import Path

from neo.core import context
from neo.core.secrets import redact_patterns


_SECRET_KEY = re.compile(r"(?i)password|passwd|pwd|secret|token|api[_-]?key|authorization|credential")


def _scrub(value):
    """Hide credential-looking text anywhere inside the logged data."""
    if isinstance(value, str):
        return redact_patterns(value)
    if isinstance(value, dict):
        return {key: ("***" if _SECRET_KEY.search(str(key)) and item else _scrub(item)) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(item) for item in value]
    return value


class AuditLog:
    """Single-file mode when the path ends in .jsonl (tests, NEO_AUDIT_LOG). Otherwise the path is a folder and every day gets its own
    file, logs/audit/YYYY/MM/YYYY-MM-DD.jsonl, so no file grows for ever and one day is easy to find. Lines are still only appended."""

    def __init__(self, path: Path, today=None):
        self.root = Path(path)
        self.daily = self.root.suffix.lower() != ".jsonl"
        self._today = today or (lambda: time.strftime("%Y-%m-%d"))
        (self.root if self.daily else self.root.parent).mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()          # agents run in several threads: lines must never interleave

    @property
    def path(self) -> Path:
        """The file being written now (today's file in folder mode)."""
        return day_file(self.root, self._today()) if self.daily else self.root

    def record(self, event: str, **data) -> None:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **context.current(), **_scrub(data)}
        line = json.dumps(entry, default=str) + "\n"
        with self._lock:
            target = self.path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a", encoding="utf-8") as f:
                f.write(line)


def day_file(root: Path, day: str) -> Path:
    """logs/audit + "2026-11-29" -> logs/audit/2026/11/2026-11-29.jsonl"""
    return Path(root) / day[:4] / day[5:7] / f"{day}.jsonl"


def audit_files(path: Path, since: str = "") -> list[Path]:
    """Every file of the audit log, oldest first. In folder mode the old single file (logs/audit.jsonl, kept as it was, never edited)
    comes first, then the day files. `since` ("2026-11-20") skips day files from before that day."""
    path = Path(path)
    if path.suffix.lower() == ".jsonl":
        return [path] if path.is_file() else []
    files = []
    legacy = path.parent / "audit.jsonl"
    if legacy.is_file():
        files.append(legacy)
    if path.is_dir():
        days = sorted(p for p in path.glob("*/*/*.jsonl") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem))
        files += [p for p in days if not since or p.stem >= since[:10]]
    return files


def read_lines(path: Path, since: str = ""):
    """The audit log's lines, oldest first, across all its files. Unreadable files are skipped."""
    for file in audit_files(path, since):
        try:
            with file.open("r", encoding="utf-8", errors="replace") as handle:
                yield from (line.rstrip("\n") for line in handle)
        except OSError:
            continue
