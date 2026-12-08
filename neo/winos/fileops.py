"""File operations inside the allowed folders: copy, move, rename, delete to the Recycle Bin, organise, search.

Rules that hold for every function here:
  * every path must be inside an allowed folder, after resolving "..", shortcuts and links: nothing outside is touched
  * the allowed folders themselves (Desktop, Documents, Downloads) are never moved, renamed or deleted
  * nothing is ever overwritten: a name that is taken gets " (2)", " (3)"...
  * delete means the Recycle Bin, never permanent deletion
  * organising shows a plan first, can be applied only as that exact plan, and can be undone
"""

import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from neo.paths import is_hidden


class FileOpError(Exception):
    """The operation was refused or could not be done. The message says why, in plain words."""


CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".svg", ".tif", ".tiff"},
    "Documents": {".pdf", ".doc", ".docx", ".txt", ".rtf", ".md", ".odt"},
    "Spreadsheets": {".xls", ".xlsx", ".csv", ".ods"},
    "Presentations": {".ppt", ".pptx", ".odp"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi", ".msix", ".dmg"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"},
    "Video": {".mp4", ".mkv", ".mov", ".avi", ".webm"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".ipynb", ".java", ".c", ".cpp"},
}
_STOP_WORDS = {"the", "and", "for", "with", "from", "that", "this", "about", "are", "was", "has", "have", "any", "all", "can", "you", "mention", "mentions", "file", "files"}
RECENT_S = 3600                   # files changed in the last hour are probably in use: organising leaves them alone
SEARCHABLE = {".txt", ".md", ".csv", ".json", ".log", ".py", ".ini", ".cfg", ".yaml", ".yml", ".html", ".css", ".js", ".docx", ".pdf"}


def category_of(path: Path) -> str:
    suffix = path.suffix.lower()
    return next((name for name, suffixes in CATEGORIES.items() if suffix in suffixes), "Other")


@dataclass
class Move:
    source: str
    target: str


@dataclass
class OrganisePlan:
    folder: str
    moves: list[Move] = field(default_factory=list)
    skipped: int = 0

    def summary(self) -> str:
        if not self.moves:
            return f"Nothing to organise in {Path(self.folder).name}."
        counts: dict[str, int] = {}
        for move in self.moves:
            counts[Path(move.target).parent.name] = counts.get(Path(move.target).parent.name, 0) + 1
        parts = ", ".join(f"{n} to {name}" for name, n in sorted(counts.items(), key=lambda kv: -kv[1]))
        return f"I would move {len(self.moves)} files in {Path(self.folder).name}: {parts}."


class FileOps:
    def __init__(self, roots: list[Path], trash: Callable[[str], None] | None = None, undo_file: Path | None = None,
                 hidden=(), clock: Callable[[], float] = time.time):
        self.roots = [Path(r).resolve() for r in roots]
        self._trash = trash
        self.undo_file = Path(undo_file) if undo_file else None
        self.hidden = hidden
        self.clock = clock

    # ------------------------------------------------------------------ checking
    def _resolve(self, path: str | Path, must_exist: bool = True) -> Path:
        resolved = Path(path).expanduser().resolve()
        if not any(resolved == root or root in resolved.parents for root in self.roots):
            raise FileOpError(f"'{Path(path).name}' is outside the folders I'm allowed to use")
        if must_exist and not resolved.exists():
            raise FileOpError(f"I can't find '{Path(path).name}'")
        return resolved

    def _not_a_root(self, path: Path, verb: str) -> None:
        if path in self.roots:
            raise FileOpError(f"I can't {verb} {path.name}: it is one of my main folders")

    @staticmethod
    def _free_name(target: Path) -> Path:
        """`target`, or "name (2).ext" if that is taken: nothing is ever overwritten."""
        if not target.exists():
            return target
        for n in range(2, 1000):
            candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
            if not candidate.exists():
                return candidate
        raise FileOpError(f"too many files called {target.name}")

    # ------------------------------------------------------------------ the operations
    def make_folder(self, parent: str, name: str) -> Path:
        """A new folder called `name` inside `parent` (an allowed folder). Never replaces anything: an existing name gets " (2)"."""
        clean = " ".join(str(name).split()).strip(" .")
        if not clean or len(clean) > 80 or re.search(r'[\\/:*?"<>|]', clean) or clean.upper() in ("CON", "PRN", "AUX", "NUL"):
            raise FileOpError(f"'{name}' can't be a folder name")
        base = self._resolve(parent)
        if not base.is_dir():
            raise FileOpError(f"{base.name} is not a folder")
        target = self._free_name(base / clean)
        target.mkdir()
        return target

    def copy(self, source: str, destination: str) -> Path:
        src = self._resolve(source)
        dst = self._resolve(destination, must_exist=False)
        if dst.is_dir():
            dst = dst / src.name
        if src.is_dir() and (dst == src or src in dst.parents):
            raise FileOpError("I can't copy a folder into itself")
        dst = self._free_name(dst)
        self._resolve(dst.parent)
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)
        return dst

    def move(self, source: str, destination: str) -> Path:
        src = self._resolve(source)
        self._not_a_root(src, "move")
        dst = self._resolve(destination, must_exist=False)
        if dst.is_dir():
            dst = dst / src.name
        if src.is_dir() and (dst == src or src in dst.parents):
            raise FileOpError("I can't move a folder into itself")
        dst = self._free_name(dst)
        self._resolve(dst.parent)
        shutil.move(str(src), str(dst))
        return dst

    def rename(self, path: str, new_name: str) -> Path:
        src = self._resolve(path)
        self._not_a_root(src, "rename")
        new_name = new_name.strip()
        if not new_name or re.search(r'[\\/:*?"<>|]', new_name) or new_name in (".", ".."):
            raise FileOpError("that is not a valid file name")
        if src.is_file() and not Path(new_name).suffix:
            new_name += src.suffix                             # "rename report to final" keeps ".docx"
        target = src.with_name(new_name)
        if target.exists() and target != src:
            raise FileOpError(f"there is already something called {new_name}")
        src.rename(target)
        return target

    def count_items(self, path: str) -> int:
        target = self._resolve(path)
        return 1 if target.is_file() else sum(1 for _ in target.rglob("*")) + 1

    def trash(self, path: str) -> int:
        """Send to the Recycle Bin (you can restore it from there). Returns how many items went."""
        target = self._resolve(path)
        self._not_a_root(target, "delete")
        count = self.count_items(str(target))
        if self._trash is None:
            try:
                from send2trash import send2trash
            except ImportError as exc:
                raise FileOpError("the Recycle Bin helper (send2trash) is not installed, so I won't delete anything") from exc
            self._trash = send2trash
        self._trash(str(target))
        return count

    # ------------------------------------------------------------------ organising
    def plan_organise(self, folder: str, max_files: int = 300) -> OrganisePlan:
        """What organising a folder would do, without doing it. Only loose files at the top level move; folders stay."""
        base = self._resolve(folder)
        if not base.is_dir():
            raise FileOpError(f"'{base.name}' is not a folder")
        plan = OrganisePlan(str(base))
        now = self.clock()
        taken: set[str] = set()
        for item in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if len(plan.moves) >= max_files:
                break
            if item.is_dir() or is_hidden(item.name, self.hidden) or item.name.startswith(".") or item.suffix.lower() == ".lnk":
                plan.skipped += 1
                continue
            try:
                if now - item.stat().st_mtime < RECENT_S:
                    plan.skipped += 1
                    continue
            except OSError:
                plan.skipped += 1
                continue
            target = self._free_name(base / category_of(item) / item.name)
            while str(target).lower() in taken:
                target = target.with_name(f"{target.stem} (x){target.suffix}")
            taken.add(str(target).lower())
            plan.moves.append(Move(str(item), str(target)))
        return plan

    def apply(self, plan: OrganisePlan) -> int:
        """Carry out exactly this plan, and write an undo record. Returns how many files moved."""
        base = self._resolve(plan.folder)
        done: list[Move] = []
        for move in plan.moves:
            source = self._resolve(move.source)
            target = self._resolve(move.target, must_exist=False)
            if base not in target.parents or target.parent.parent != base:
                raise FileOpError("that plan moves a file somewhere I did not plan")
            target.parent.mkdir(exist_ok=True)
            target = self._free_name(target)
            shutil.move(str(source), str(target))
            done.append(Move(str(source), str(target)))
        self._record_undo(done)
        return len(done)

    def _record_undo(self, moves: list[Move]) -> None:
        if self.undo_file is None or not moves:
            return
        history = []
        try:
            history = json.loads(self.undo_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        history.append({"at": self.clock(), "moves": [m.__dict__ for m in moves]})
        self.undo_file.parent.mkdir(parents=True, exist_ok=True)
        self.undo_file.write_text(json.dumps(history[-10:]), encoding="utf-8")

    def undo_last(self) -> int:
        """Put the files of the last organise back where they were. Returns how many."""
        if self.undo_file is None:
            raise FileOpError("there is nothing to undo")
        try:
            history = json.loads(self.undo_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            history = []
        if not history:
            raise FileOpError("there is nothing to undo")
        last = history.pop()
        restored = 0
        for move in reversed(last["moves"]):
            moved, original = Path(move["target"]), Path(move["source"])
            if moved.exists() and not original.exists():
                self._resolve(original.parent)
                shutil.move(str(moved), str(original))
                restored += 1
                parent = moved.parent
                if parent.exists() and not any(parent.iterdir()) and parent not in self.roots:
                    parent.rmdir()                            # the category folder this organise created, now empty
        self.undo_file.write_text(json.dumps(history), encoding="utf-8")
        return restored

    # ------------------------------------------------------------------ searching
    def search_text(self, query: str, folder: str | None = None, limit: int = 10, max_files: int = 2000,
                    read: Callable[[Path], str] | None = None, seconds: float = 6.0) -> list[tuple[Path, str]]:
        """Files whose CONTENT mentions the words (and files whose names do). (path, a short snippet). Read-only, time-limited."""
        words = [w for w in re.findall(r"[\w']+", query.lower()) if len(w) > 2 and w not in _STOP_WORDS]
        if not words:
            return []
        reader = read or self._read_text
        roots = [self._resolve(folder)] if folder else self.roots
        results: list[tuple[int, Path, str]] = []
        deadline, seen = time.monotonic() + seconds, 0
        for root in roots:
            for path in root.rglob("*"):
                if time.monotonic() > deadline or seen >= max_files:
                    break
                if not path.is_file() or is_hidden(path.name, self.hidden) or any(part.startswith(".") for part in path.parts[len(root.parts):]):
                    continue
                seen += 1
                name_hits = sum(w in path.name.lower() for w in words)
                snippet, content_hits = "", 0
                if path.suffix.lower() in SEARCHABLE:
                    try:
                        text = reader(path)
                    except Exception:
                        text = ""
                    low = text.lower()
                    content_hits = sum(w in low for w in words)
                    if content_hits:
                        from neo.core.secret_sniff import find_secrets
                        at = low.find(next(w for w in words if w in low))
                        snippet = ("(not shown: this file looks like it holds passwords or keys)" if find_secrets(text, str(path))
                                   else re.sub(r"\s+", " ", text[max(0, at - 40):at + 80]).strip())
                if name_hits == len(words) or content_hits == len(words):
                    results.append((name_hits * 2 + content_hits, path, snippet))
        results.sort(key=lambda r: -r[0])
        return [(path, snippet) for _, path, snippet in results[:limit]]

    @staticmethod
    def _read_text(path: Path) -> str:
        if path.suffix.lower() in (".docx", ".pdf"):
            from neo.documents import read_document
            return str(read_document(path, 200_000))
        if path.stat().st_size > 2_000_000:
            return ""
        return path.read_text(encoding="utf-8", errors="ignore")
