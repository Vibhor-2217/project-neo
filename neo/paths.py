"""Turning what the user said into real files and folders.

People say "project neo", "PROJECT NEO", "asha rao resume" or "sbi txt".
Windows names have one exact spelling ("Asha_Rao_Resume.pdf"). This module
finds the real item by comparing names loosely, only inside the allowed folders.
"""

import difflib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator


def normalise_text(text: str) -> str:
    """Lower-case and collapse spaces, so comparisons ignore case and extra spacing."""
    return re.sub(r"\s+", " ", text.strip().lower())


@dataclass(frozen=True)
class Entry:
    """One numbered item from a listing: a file or a folder."""
    path: str
    is_dir: bool

    @property
    def name(self) -> str:
        return Path(self.path).name


# ---- file kinds ("a text file", "my pdfs") ----------------------------------

FILE_KINDS: dict[str, tuple[str, ...]] = {
    "text": (".txt", ".md"),
    "txt": (".txt",),
    "pdf": (".pdf",),
    "word": (".docx",),
    "document": (".docx", ".pdf", ".txt", ".md"),
    "doc": (".docx",),
    "docx": (".docx",),
    "excel": (".xlsx", ".csv"),
    "spreadsheet": (".xlsx", ".csv"),
    "csv": (".csv",),
    "powerpoint": (".pptx",),
    "presentation": (".pptx",),
    "ppt": (".pptx",),
    "image": (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"),
    "picture": (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"),
    "photo": (".png", ".jpg", ".jpeg"),
    "png": (".png",),
    "jpg": (".jpg", ".jpeg"),
    "music": (".mp3", ".wav", ".flac", ".m4a"),
    "audio": (".mp3", ".wav", ".flac", ".m4a"),
    "video": (".mp4", ".mkv", ".avi", ".mov"),
    "python": (".py",),
    "json": (".json",),
    "markdown": (".md",),
}


def canonical_kind(token: str) -> str | None:
    """Map a spoken file type ("text", ".txt", "pxt", "pdfs") to a key of FILE_KINDS.

    Speech recognition sometimes garbles short words, so near-misses count.
    """
    word = token.lower().strip().lstrip(".")
    if word in FILE_KINDS:
        return word
    if word.endswith("s") and word[:-1] in FILE_KINDS:
        return word[:-1]
    close = difflib.get_close_matches(word, list(FILE_KINDS), n=1, cutoff=0.66)
    return close[0] if close and len(word) >= 3 else None


# ---- loose name matching -----------------------------------------------------

GENERIC_TOKENS = {"the", "a", "an", "my", "file", "files", "folder", "folders", "please", "one", "that", "this", "it"}


def name_key(text: str) -> str:
    """"Asha_Rao_Resume.pdf" -> "asha rao resume pdf"."""
    return normalise_text(re.sub(r"[_\-.]+", " ", text))


def query_tokens(query: str) -> list[str]:
    return [t for t in name_key(query).split() if t not in GENERIC_TOKENS]


def match_priority(query: str, name: str) -> int | None:
    """How well a spoken query matches an item name.

    0 = exact, 1 = all words appear, 2 = word starts, 3 = nearly the same spelling. None = no match.
    """
    wanted = name_key(query)
    full = name_key(name)
    stem = name_key(Path(name).stem)
    if wanted and wanted in (full, stem):
        return 0
    tokens = query_tokens(query)
    if not tokens:
        return None
    name_tokens = full.split()
    if all(token in name_tokens for token in tokens):
        return 1
    # Word starts count only for real words: "5" must not match a download called "5169313.pdf".
    if all(len(token) >= 3 and not token.isdigit() and any(nt.startswith(token) for nt in name_tokens)
           for token in tokens):
        return 2
    # A speech-recognition slip such as "project new" for "PROJECT NEO", or "requirements text".
    if len(wanted) >= 5 and (_alike(wanted, full) or _alike(wanted, stem)):
        return 3
    return None


def _alike(a: str, b: str, cutoff: float = 0.86) -> bool:
    """difflib ratio >= cutoff, but the two cheap upper bounds are checked first: nearly every name fails them, and the full ratio is slow."""
    matcher = difflib.SequenceMatcher(None, a, b)
    return matcher.real_quick_ratio() >= cutoff and matcher.quick_ratio() >= cutoff and matcher.ratio() >= cutoff


def find_folder(name: str, roots: list[Path]) -> Path | None:
    """Find a folder by name, one level below one of the allowed roots. None if not found."""
    wanted = normalise_text(name)
    if not wanted:
        return None
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for child in root.iterdir():
                if child.is_dir() and normalise_text(child.name) == wanted:
                    return child
        except OSError:
            continue  # unreadable folder: skip it rather than crash
    return None


# ---- searching ---------------------------------------------------------------

SKIP_DIR_NAMES = {"node_modules", "__pycache__", "site-packages", "appdata", "$recycle.bin", "venv", ".git"}
DEFAULT_HIDDEN = frozenset({"desktop.ini", "thumbs.db"})


def is_hidden(name: str, hidden_names: Iterable[str] = DEFAULT_HIDDEN) -> bool:
    return name.startswith(".") or name.lower() in hidden_names


def _walk(root: Path, max_depth: int, deadline: float, hidden: Iterable[str], cap: int = 8000) -> Iterator[tuple[Path, bool]]:
    """Breadth-limited walk that never runs past a time budget or an item cap."""
    stack: list[tuple[str, int]] = [(str(root), 0)]
    seen = 0
    while stack:
        directory, depth = stack.pop()
        try:
            children = list(os.scandir(directory))
        except OSError:
            continue
        for child in children:
            seen += 1
            if seen > cap or time.monotonic() > deadline:
                return
            if is_hidden(child.name, hidden):
                continue
            try:
                is_dir = child.is_dir(follow_symlinks=False)
            except OSError:
                continue
            yield Path(child.path), is_dir
            if is_dir and depth + 1 < max_depth and child.name.lower() not in SKIP_DIR_NAMES:
                stack.append((child.path, depth + 1))


def _children(directory: Path, hidden: Iterable[str]) -> list[tuple[Path, bool]]:
    try:
        return [(Path(c.path), c.is_dir(follow_symlinks=False))
                for c in os.scandir(directory) if not is_hidden(c.name, hidden)]
    except OSError:
        return []


def resolve_name(query: str, base_dirs: list[Path], roots: list[Path], kind: str = "any",
                 max_depth: int = 3, time_budget: float = 1.0,
                 hidden: Iterable[str] = DEFAULT_HIDDEN) -> list[Path]:
    """Find items whose name matches what the user said.

    Looks one level deep in `base_dirs` (such as the folder just listed) and the
    allowed roots first. Only if nothing matches does it search deeper, within a
    short time budget so a voice command never hangs.
    """
    def wanted(is_dir: bool) -> bool:
        return kind == "any" or (kind == "dir" and is_dir) or (kind == "file" and not is_dir)

    seen: set[Path] = set()
    shallow: list[Path] = []
    for directory in [*base_dirs, *roots]:
        for path, is_dir in _children(directory, hidden):
            if wanted(is_dir) and path not in seen:
                seen.add(path)
                shallow.append(path)
    ranked = _rank(query, shallow)
    if ranked:
        return ranked

    deadline = time.monotonic() + time_budget
    deep: list[Path] = []
    for root in roots:
        for path, is_dir in _walk(root, max_depth, deadline, hidden):
            if wanted(is_dir) and path not in seen:
                seen.add(path)
                deep.append(path)
    return _rank(query, deep)


def _rank(query: str, paths: Iterable[Path]) -> list[Path]:
    scored = []
    for path in paths:
        priority = match_priority(query, path.name)
        if priority is not None:
            scored.append((priority, len(path.parts), path.name.lower(), path))
    scored.sort(key=lambda item: item[:3])
    return [item[3] for item in scored]


def find_by_extension(roots: list[Path], extensions: Iterable[str], query: str = "",
                      max_depth: int = 3, limit: int = 30, time_budget: float = 1.5,
                      hidden: Iterable[str] = DEFAULT_HIDDEN) -> list[Path]:
    """Files with one of the extensions (and, if given, a matching name), newest first."""
    exts = {e.lower() for e in extensions}
    deadline = time.monotonic() + time_budget
    found: list[Path] = []
    # Files lying right in the folder come first: "a text file on the desktop" means those,
    # not the ones buried in subfolders. Only if there are none, look deeper.
    for depth in sorted({1, max_depth}):
        for root in roots:
            for path, is_dir in _walk(root, depth, deadline, hidden):
                if is_dir or path.suffix.lower() not in exts:
                    continue
                if query and match_priority(query, path.name) is None:
                    continue
                found.append(path)
        if found:
            break

    def newest_first(path: Path) -> tuple[float, str]:
        try:
            return (-path.stat().st_mtime, path.name.lower())
        except OSError:
            return (0.0, path.name.lower())
    found.sort(key=newest_first)
    return found[:limit]
