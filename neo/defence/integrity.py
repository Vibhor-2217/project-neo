"""File integrity monitoring: a fingerprint (SHA-256) of the files that matter, and a report of what was added, changed or removed.

The saved fingerprints are themselves signed with a key kept in the Credential Manager, so a program that edits the baseline file to hide
its own changes is noticed. Accepting changes as the new normal is a separate step that asks first.
"""

import hashlib
import hmac
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

MAX_FILES = 6000
MAX_BYTES = 80 * 1024 * 1024
SKIP_PARTS = {"__pycache__", ".git", ".pytest_cache", "node_modules", ".mypy_cache"}
SKIP_SUFFIXES = {".pyc", ".tmp", ".log", ".jsonl"}
KEY_NAME = "integrity_key"


class IntegrityError(Exception):
    """A readable reason the integrity step could not be done."""


@dataclass
class Report:
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    checked: int = 0
    baseline_tampered: bool = False

    @property
    def clean(self) -> bool:
        return not (self.added or self.changed or self.removed or self.baseline_tampered)


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def walk(roots: list[Path]) -> dict[str, str]:
    """{path: sha256} for every file under the roots (a root may be a single file)."""
    found: dict[str, str] = {}
    for root in roots:
        root = Path(root)
        files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file()) if root.is_dir() else []
        for file in files:
            if SKIP_PARTS & set(file.parts) or file.suffix.lower() in SKIP_SUFFIXES:
                continue
            try:
                if file.stat().st_size > MAX_BYTES:
                    continue
                found[str(file)] = fingerprint(file)
            except OSError:
                continue
            if len(found) >= MAX_FILES:
                return found
    return found


class IntegrityMonitor:
    def __init__(self, store: Path, roots: list[Path], get_key, make_key=None):
        """`get_key()` returns the signing key (text) or None; `make_key(value)` saves a new one."""
        self.store, self.roots, self._get_key, self._make_key = Path(store), [Path(r) for r in roots], get_key, make_key

    def _key(self, create: bool) -> bytes:
        key = self._get_key()
        if not key:
            if not create or self._make_key is None:
                raise IntegrityError("there is no signing key yet: take a baseline first")
            import secrets

            key = secrets.token_hex(32)
            self._make_key(key)
            if self._get_key() != key:
                raise IntegrityError("I could not save the signing key, so I did not take a baseline")
        return key.encode()

    def _sign(self, files: dict, taken: float, create: bool) -> str:
        body = json.dumps({"files": files, "taken": taken}, sort_keys=True).encode()
        return hmac.new(self._key(create), body, hashlib.sha256).hexdigest()

    def take_baseline(self) -> int:
        """Remember what every watched file looks like now. This accepts the present state as normal, so it asks first."""
        files = walk(self.roots)
        if not files:
            raise IntegrityError("there are no files to watch")
        taken = time.time()
        signature = self._sign(files, taken, create=True)
        self.store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store.with_suffix(".tmp")
        tmp.write_text(json.dumps({"files": files, "taken": taken, "signature": signature}), encoding="utf-8")
        tmp.replace(self.store)
        return len(files)

    def check(self) -> Report:
        try:
            saved = json.loads(self.store.read_text(encoding="utf-8"))
            files, taken, signature = dict(saved["files"]), float(saved["taken"]), str(saved["signature"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise IntegrityError("there is no baseline yet. Say 'take an integrity baseline' once, when you trust the files") from exc
        try:
            expected = self._sign(files, taken, create=False)
        except IntegrityError:
            return Report(baseline_tampered=True)
        report = Report(baseline_tampered=not hmac.compare_digest(expected, signature))
        if report.baseline_tampered:
            return report
        now = walk(self.roots)
        report.checked = len(now)
        report.added = sorted(set(now) - set(files))
        report.removed = sorted(set(files) - set(now))
        report.changed = sorted(p for p in set(now) & set(files) if now[p] != files[p])
        return report


def describe(report: Report, limit: int = 12) -> str:
    if report.baseline_tampered:
        return "WARNING: the saved baseline itself has been changed or its key is missing, so I cannot trust it. Do not accept it as normal."
    if report.clean:
        return f"All {report.checked} watched files are exactly as they were at the baseline."
    lines = [f"{len(report.changed)} changed, {len(report.added)} new, {len(report.removed)} missing (of {report.checked} watched files):"]
    for label, items in (("changed", report.changed), ("new", report.added), ("missing", report.removed)):
        lines += [f"  {label}: {item}" for item in items[:limit]] + ([f"  ... and {len(items) - limit} more {label}"] if len(items) > limit else [])
    lines.append("If you made these changes yourself, that is normal. If not, treat it as suspicious.")
    return "\n".join(lines)
