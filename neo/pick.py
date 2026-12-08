"""Understanding "the first folder", "number 3", "the second one", "the resume one".

After NEO shows a numbered list, people point at items by position or by name.
These pure functions turn such phrases into an index into that list.
"""

import re

from pathlib import Path

from neo.paths import FILE_KINDS, Entry, match_priority, query_tokens

ORDINAL_WORDS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
                 "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "last": -1}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}

_ORD = r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|\d+(?:st|nd|rd|th))"
_NUM = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
# "the first PDF", "the second text file": a kind of file as well as folder / file / item
_TYPE_WORDS = r"pdf|text|txt|word|docx?|document|excel|spreadsheet|csv|powerpoint|presentation|image|picture|photo|video|music|song|audio"
_KIND = rf"(?:folder|directory|file|one|item|entry|result|option|(?:{_TYPE_WORDS})(?:\s+file)?)"

# The part of a sentence that points at a list item. Reused by the command rules.
ITEM_REF = (
    rf"(?:the\s+)?(?:(?P<ord>{_ORD})(?:\s+(?P<kind>{_KIND}))?"
    rf"|(?:number|no\.?|option|item|result|#)\s*(?P<num>{_NUM})(?:\s+(?P<kind2>folder|file))?)"
)

_PICK = re.compile(
    rf"^(?:(?:open|read|show|view|display|pick|choose|select|take|go to)\s+)?"
    rf"(?:{ITEM_REF}|(?P<bare>\d+|{'|'.join(NUMBER_WORDS)}))"
    rf"(?:\s+(?:one|please))?$",
    re.I,
)
_KIND_ONLY = re.compile(rf"^(?:(?:open|read|show|view|pick|choose|select)\s+)?(?:the\s+)?(?P<kind>{_TYPE_WORDS})(?:\s+(?:one|file))?$", re.I)
_CANCEL = re.compile(r"^(?:cancel|never ?mind|none(?: of them)?|no|nope|forget it|skip|neither)\b", re.I)


def _kind(word: str | None) -> str:
    """"dir", "file", "any", or the key of a file type in FILE_KINDS ("pdf", "text", "image"...)."""
    word = (word or "").lower().replace(" file", "").strip()
    if word in ("folder", "directory"):
        return "dir"
    if word == "file":
        return "file"
    return word if word in FILE_KINDS else "any"


def to_number(word: str) -> int:
    word = word.lower()
    if word in ORDINAL_WORDS:
        return ORDINAL_WORDS[word]
    if word in NUMBER_WORDS:
        return NUMBER_WORDS[word]
    return int(re.match(r"\d+", word).group())


def parse_item_ref(text: str) -> tuple[str, int] | None:
    """Parse a reference like "the second folder" or "number 3" into (kind, number).

    kind is "dir", "file" or "any". number is 1-based, or -1 for "last".
    """
    found = _PICK.match(text.strip().rstrip(".!?").strip())
    if not found:
        return None
    word = found.group("ord") or found.group("num") or found.group("bare")
    kind = _kind(found.group("kind") or found.group("kind2"))
    return kind, to_number(word)


def item_index(entries: list[Entry], kind: str, number: int) -> int | None:
    """Index into `entries` of the Nth item of that kind. None if there isn't one."""
    suffixes = FILE_KINDS.get(kind)

    def fits(entry: Entry) -> bool:
        if kind == "any":
            return True
        if kind == "dir":
            return entry.is_dir
        if suffixes:
            return not entry.is_dir and Path(entry.path).suffix.lower() in suffixes
        return not entry.is_dir

    candidates = [i for i, e in enumerate(entries) if fits(e)]
    if not candidates:
        return None
    if number == -1:
        return candidates[-1]
    return candidates[number - 1] if 1 <= number <= len(candidates) else None


def kind_matches(text: str, entries: list[Entry]) -> list[int]:
    """Indexes of the listed files of the kind named in "the PDF" / "the word one". Empty if the sentence names no kind."""
    only = _KIND_ONLY.match(text.strip().rstrip(".!?").strip())
    suffixes = FILE_KINDS.get(_kind(only.group("kind"))) if only else None
    if not suffixes:
        return []
    return [i for i, e in enumerate(entries) if not e.is_dir and Path(e.path).suffix.lower() in suffixes]


def resolve_pick(text: str, entries: list[Entry]) -> tuple[str, int | None] | None:
    """Work out which listed item the user chose.

    Returns ("cancel", None), ("pick", index), or None when the sentence is not
    an answer to the question (so it should be treated as a new request).
    """
    cleaned = text.strip().rstrip(".!?").strip()
    if _CANCEL.match(cleaned):
        return ("cancel", None)

    ref = parse_item_ref(cleaned)
    if ref is not None:
        index = item_index(entries, *ref)
        return ("pick", index) if index is not None else None

    # "the PDF", "the word one": a kind of file with no number. It points at the item when only one listed item is of that kind.
    only = _KIND_ONLY.match(cleaned)
    if only:
        kind = _kind(only.group("kind"))
        suffixes = FILE_KINDS.get(kind)
        if suffixes:
            found = [i for i, e in enumerate(entries) if not e.is_dir and Path(e.path).suffix.lower() in suffixes]
            if len(found) == 1:
                return ("pick", found[0])

    if not query_tokens(cleaned):
        return None
    scored = [(match_priority(cleaned, e.name), i) for i, e in enumerate(entries)]
    scored = [(p, i) for p, i in scored if p is not None]
    if not scored:
        return None
    best = min(p for p, _ in scored)
    best_items = [i for p, i in scored if p == best]
    return ("pick", best_items[0]) if len(best_items) == 1 else None
