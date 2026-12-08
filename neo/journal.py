"""The day journal: a lasting record of each conversation turn, so NEO can answer "what did we talk about yesterday", "what did you do
this morning", "did you open project neo yesterday" from what really happened, instead of a language model guessing.

One file per day, `data/journal/YYYY-MM-DD.jsonl`, one line per turn the owner started:
    {"t": epoch seconds, "said": what the owner said, "reply": NEO's answer (first 200 characters),
     "did": [{"tool", "target", "result": done | unconfirmed | refused | cancelled, "verified": true | false | null, "text"}],
     "kind": action | refused | chat, "front": the window in front when it was said (only with that signal on, neo/signals.py)}
Lines are appended as turns happen. The owner controls the journal (decisions of 28 Nov 2026):
  * days older than `KEEP_DAYS` (90) are deleted when NEO starts, and each deletion is written to the audit log
  * "turn off the journal" stops recording (kept in data/journal/state.json) until "turn on the journal"
  * "forget today's conversation" deletes a day; "don't record that" deletes the last turn
  * when memory encryption is on, each day's file is written encrypted (through neo/core/vault.py)
Reminders NEO announces are recorded too (kind "reminder"), so "what did you remind me about yesterday" has an answer.
The audit log is separate and is never edited by any of this.

Reads: these files. Writes: these files and state.json. Nothing leaves the laptop.
"""

import json
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from neo.core.atomic import write_text_atomic

REPLY_CHARS = 200
KEEP_DAYS = 90
ENCRYPTED = "NEOENC1:"
CONTROL_TOOLS = {"journal_switch", "journal_unrecord", "journal_forget"}     # turns that manage the journal are not recorded in it
CAMERA_PRIVATE = {"who_is_here", "where_is", "camera_look", "camera_assist", "list_people", "enrol_person",
                  "forget_person", "camera_privacy_report"}
_REFUSAL = re.compile(r"\b(?:can'?t|cannot|not allowed|isn'?t on my (?:allowed )?list|outside (?:the|your) (?:allowed )?folders|"
                      r"won'?t|blocked|refus)", re.I)
_RECALL_TOOLS = {"journal_recall"}        # questions about the journal itself are not listed as "what we talked about"

PARTS = {"morning": (5, 12), "afternoon": (12, 17), "evening": (17, 22)}


def window(phrase: str, now: float) -> tuple[float, float, str]:
    """(start, end, label) for "yesterday morning", "this afternoon", "last night", "earlier today", "yesterday", "" (= today so far)."""
    phrase = (phrase or "").strip().lower()
    today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)
    if phrase in ("last night", "yesterday night"):
        return (yesterday + timedelta(hours=17)).timestamp(), (today + timedelta(hours=5)).timestamp(), "last night"
    for day, words in ((yesterday, "yesterday"), (today, "this")):
        for part, (start, end) in PARTS.items():
            if phrase == f"{words} {part}":
                stop = min((day + timedelta(hours=end)).timestamp(), now)
                return (day + timedelta(hours=start)).timestamp(), stop, phrase
    if phrase == "yesterday":
        return yesterday.timestamp(), today.timestamp(), "yesterday"
    return today.timestamp(), now + 1, "today"           # "today", "earlier", "earlier today", "so far", ""


def clock_text(stamp: float) -> str:
    return datetime.fromtimestamp(stamp).strftime("%I:%M %p").lstrip("0")


class DayJournal:
    def __init__(self, folder: Path | None, clock=None, cipher=None, audit=None, keep_days: int = KEEP_DAYS):
        self.folder = Path(folder) if folder else None
        self.clock = clock                     # None: the real time, looked up at each call
        self.cipher = cipher                   # neo.core.vault.FileCipher: encrypts when memory encryption is on
        self.audit = audit
        self.keep_days = keep_days
        self._lock = threading.RLock()
        self.prune()

    def now(self) -> float:
        return (self.clock or time.time)()

    def _path(self, stamp: float) -> Path:
        return self.folder / (datetime.fromtimestamp(stamp).strftime("%Y-%m-%d") + ".jsonl")

    def _log(self, event: str, **data) -> None:
        if self.audit is not None:
            self.audit.record(event, **data)

    # ------------------------------------------------------------------ the owner's controls
    @property
    def on(self) -> bool:
        try:
            return bool(json.loads((self.folder / "state.json").read_text(encoding="utf-8")).get("on", True))
        except (OSError, ValueError, AttributeError, TypeError):
            return True

    def set_on(self, on: bool) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "state.json").write_text(json.dumps({"on": bool(on)}), encoding="utf-8")
        self._log("journal_switch", on=bool(on))

    def prune(self) -> list[str]:
        """Delete day files older than `keep_days`. Returns the dates deleted."""
        if self.folder is None or not self.folder.exists() or not self.keep_days:
            return []
        cutoff = (datetime.fromtimestamp(self.now()) - timedelta(days=self.keep_days)).strftime("%Y-%m-%d")
        gone = []
        for path in sorted(self.folder.glob("????-??-??.jsonl")):
            if path.stem < cutoff:
                path.unlink(missing_ok=True)
                gone.append(path.stem)
        if gone:
            self._log("journal_pruned", days=gone, keep_days=self.keep_days)
        return gone

    def forget(self, when: str) -> int:
        """Delete the turns of "today" or "yesterday". Returns how many turns were deleted."""
        start, end, label = window(when, self.now())
        count = len(self.turns(start, end))
        day = datetime.fromtimestamp(start)
        path = self._path(day.timestamp())
        if path.exists():
            path.unlink()
        self._log("journal_forget", day=day.strftime("%Y-%m-%d"), turns=count)
        return count

    def drop_last(self) -> dict | None:
        """Delete the most recent owner turn of today ("don't record that"). Returns it, or None."""
        path = self._path(self.now())
        with self._lock:
            entries = self._read_day(path, for_update=True)
            index = next((i for i in range(len(entries) - 1, -1, -1) if entries[i].get("said")), None)
            if index is None:
                return None
            gone = entries.pop(index)
            self._write_day(path, entries)
        self._log("journal_unrecord", at=gone.get("t"))
        return gone

    def forget_camera_turns(self) -> int:
        """Erase legacy tagged camera turns, leaving unrelated lines and the existing encryption mode intact."""
        count = 0
        if self.folder is None:
            return count
        with self._lock:
            for path in self.folder.glob("????-??-??.jsonl"):
                raw = path.read_text(encoding="utf-8")
                encrypted = raw.startswith(ENCRYPTED)
                if encrypted and self.cipher is None:
                    raise ValueError("Cannot erase camera turns from a locked journal.")
                text = self.cipher.decrypt(raw) if encrypted else raw
                keep = []
                removed = 0
                for line in text.splitlines(keepends=True):
                    if line.strip() and any(d.get("tool") in CAMERA_PRIVATE for d in json.loads(line).get("did", [])):
                        removed += 1
                    else:
                        keep.append(line)
                if removed:
                    if keep:
                        new = "".join(keep)
                        write_text_atomic(path, self.cipher.encrypt(new) if encrypted else new)
                    else:
                        path.unlink()
                    count += removed
        return count

    # ------------------------------------------------------------------ writing
    def append(self, said: str, reply: str, did: list[dict], front: str | None = None) -> dict | None:
        if self.folder is None or not str(said).strip() or not self.on or any(d.get("tool") in CAMERA_PRIVATE for d in did):
            return None
        stamp = self.now()
        kind = "action" if any(d["result"] == "done" for d in did) else \
            "refused" if any(d["result"] in ("refused", "cancelled") for d in did) or _REFUSAL.search(reply or "") else "chat"
        entry = {"t": round(stamp, 2), "said": str(said).strip()[:300], "reply": " ".join(str(reply or "").split())[:REPLY_CHARS],
                 "did": did, "kind": kind}
        if front:
            entry["front"] = str(front)[:120]           # the window in front when this was said (only with that signal on, D7)
        self._add(entry)
        return entry

    def event(self, kind: str, text: str) -> dict | None:
        """Something NEO did by itself, such as announcing a reminder."""
        if self.folder is None or not self.on:
            return None
        entry = {"t": round(self.now(), 2), "said": "", "reply": text[:REPLY_CHARS], "did": [], "kind": kind}
        self._add(entry)
        return entry

    def _add(self, entry: dict) -> None:
        with self._lock:                         # an alert thread (a due reminder) and the turn may write at the same moment
            self._add_locked(entry)

    def _add_locked(self, entry: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self._path(entry["t"])
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        encrypting = self.cipher is not None and getattr(self.cipher, "encrypt_on_write", False)
        if encrypting or (path.exists() and path.read_text(encoding="utf-8").startswith(ENCRYPTED)):
            self._write_day(path, self._read_day(path, for_update=True) + [entry])
            return
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)

    def _write_day(self, path: Path, entries: list[dict]) -> None:
        text = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
        existing_encrypted = False
        if path.exists() and not getattr(self.cipher, "encrypt_on_write", False):
            with path.open("rb") as src:
                existing_encrypted = src.read(len(ENCRYPTED)) == ENCRYPTED.encode()
        if existing_encrypted:
            if self.cipher is None:
                raise OSError("Journal is encrypted; refusing to replace it without the key.")
            write_text_atomic(path, self.cipher.encrypt(text))
        elif self.cipher is not None:
            self.cipher.write_text(path, text)                             # encrypted if memory encryption is on, plain otherwise
        else:
            write_text_atomic(path, text)

    # ------------------------------------------------------------------ reading
    def _read_day(self, path: Path, *, for_update: bool = False) -> list[dict]:
        if not path.exists():
            return []
        text = path.read_text(encoding="utf-8")
        if text.startswith(ENCRYPTED):
            if self.cipher is None:
                if for_update:
                    raise OSError("Journal is locked; nothing was changed.")
                return []                                                 # encrypted and no key here: unreadable, left untouched
            try:
                text = self.cipher.read_text(path)
            except Exception as exc:
                if for_update:
                    raise OSError("Journal decryption failed; nothing was changed.") from exc
                return []
        entries = []
        for line in text.splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError as exc:
                if for_update:
                    raise OSError("Journal contains an unreadable entry; refusing to rewrite it.") from exc
                continue                           # a damaged line is skipped, the rest is still read
        return entries

    def turns(self, start: float, end: float) -> list[dict]:
        if self.folder is None or not self.folder.exists():
            return []
        found = []
        day = datetime.fromtimestamp(start).replace(hour=0, minute=0, second=0, microsecond=0)
        while day.timestamp() < end:
            found += [e for e in self._read_day(self._path(day.timestamp())) if start <= e.get("t", 0) < end]
            day += timedelta(days=1)
        return sorted(found, key=lambda e: e["t"])

    def last_turn(self) -> dict | None:
        now = self.now()
        recent = [t for t in self.turns(now - 7 * 86400, now + 1) if t.get("said")]
        return recent[-1] if recent else None


# ---------------------------------------------------------------------- answers (no language model involved)

def _talked(turns: list[dict]) -> list[dict]:
    return [t for t in turns if t.get("said") and not any(d.get("tool") in _RECALL_TOOLS for d in t.get("did", []))]


def answer(journal: DayJournal, what: str, when: str = "", target: str = "") -> tuple[str, str]:
    """(screen text, spoken text) for a question about the journal."""
    start, end, label = window(when, journal.now())
    turns = journal.turns(start, end)
    nice = label[:1].upper() + label[1:]

    if what in ("talk", "asked"):
        said = _talked(turns)
        if not said:
            return (f"I have no record of us talking {label}.",) * 2
        lines = [f"{clock_text(t['t'])}  {t['said']}" for t in said]
        return (f"{nice} you asked me:\n" + "\n".join(lines),
                f"{nice} you asked me {len(said)} thing{'s' if len(said) != 1 else ''}, starting with: {said[0]['said']}. The list is on your screen.")

    if what == "reminders":
        given = [t for t in turns if t.get("kind") == "reminder"]
        if not given:
            return (f"I have no record of reminding you of anything {label}.",) * 2
        lines = [f"{clock_text(t['t'])}  {t['reply']}" for t in given]
        return (f"{nice} I reminded you:\n" + "\n".join(lines),
                f"{nice} at {clock_text(given[0]['t'])} I reminded you: {given[0]['reply']}" + (f", and {len(given) - 1} more." if len(given) > 1 else ""))

    if what == "last":
        last = journal.last_turn()
        if last is None:
            return ("You haven't asked me anything yet.",) * 2
        return (f"The last thing you asked was: {last['said']} (at {clock_text(last['t'])}).",) * 2

    if what == "did":
        done = [(t["t"], d) for t in turns for d in t.get("did", []) if d.get("result") in ("done", "unconfirmed")
                and d.get("tool") not in _RECALL_TOOLS]
        if not done:
            return (f"I have no record of doing anything {label}.",) * 2
        lines = [f"{clock_text(stamp)}  {d['text']}" + ("  (I could not confirm this one)" if d["result"] == "unconfirmed" else "")
                 for stamp, d in done]
        return (f"{nice} I did this:\n" + "\n".join(lines),
                f"{nice} I did {len(done)} thing{'s' if len(done) != 1 else ''}, first: {done[0][1]['text']}. The list is on your screen.")

    if what == "refused":
        refused = [t for t in turns if t.get("kind") == "refused"]
        if not refused:
            return (f"I have no record of refusing anything {label}.",) * 2
        lines = [f"{clock_text(t['t'])}  you asked: {t['said']}   I said: {t['reply']}" for t in refused]
        return (f"{nice} I refused or did not do:\n" + "\n".join(lines),
                f"{nice} I turned down {len(refused)} request{'s' if len(refused) != 1 else ''}, the first was: {refused[0]['said']}.")

    if what == "opened":
        opens = [(t["t"], d) for t in turns for d in t.get("did", [])
                 if d.get("tool") in ("open_folder", "open_file", "open_app", "open_website") and d.get("result") in ("done", "unconfirmed")]
        wanted = re.sub(r"^(?:the|my|a)\s+", "", (target or "").strip().lower())
        wanted = re.sub(r"\s+(?:folder|file|app|website|window)$", "", wanted)
        if wanted in ("", "anything", "something", "stuff", "things"):
            if not opens:
                return (f"I have no record of opening anything {label}.",) * 2
            lines = [f"{clock_text(s)}  {d['text']}" for s, d in opens]
            return (f"{nice}:\n" + "\n".join(lines), f"{nice} I {opens[0][1]['text']}" + (f", and {len(opens) - 1} more." if len(opens) > 1 else "."))
        if wanted in ("it", "that", "this", "them"):
            hits = opens[-1:]
        else:
            hits = [(s, d) for s, d in opens if wanted and wanted in str(d.get("target", "")).lower()]
        if hits:
            stamp, d = hits[-1]
            seen = " I saw its window on screen." if d.get("verified") else (
                " But I could not confirm it on screen." if d.get("result") == "unconfirmed" else "")
            return (f"Yes. At {clock_text(stamp)} {label} I {d['text']}.{seen}",) * 2
        name = target.strip() or "that"
        verb = "haven't opened" if label == "today" else "didn't open"
        return (f"No, I {verb} {name} {label}: there is no record of it.",) * 2

    return ("I can tell you what we talked about, what I did, opened or refused, today or yesterday.",) * 2
