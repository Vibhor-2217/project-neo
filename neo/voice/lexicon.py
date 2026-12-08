"""Learning how YOU say things: pronunciation and accent adaptation from your corrections, applied only with your yes.

Speech recognition keeps writing the same wrong words for the same sound of yours ("buy milk" -> "by mail", "what's" ->
"once"). When you correct NEO ("no, I said take a note buy milk"), it compares what it heard with what you said. If they are
close, it remembers the pair as *pending*. Nothing pending is ever applied. After the same correction twice, NEO asks you once
("Should I always hear 'by mail' as 'buy milk'?"). Only a yes makes it a correction that is applied to what NEO hears; a no is
remembered so NEO does not ask again. "List my corrections", "accept correction 2" and "forget correction 2" work at any time.

Only whole phrases that you corrected are replaced, so it can never rewrite a sentence into something you did not say.
Reads and writes: data/lexicon.json (the pairs, how often each was corrected, and whether you accepted it). Nothing else.
"""

import difflib
import json
import re
from pathlib import Path

ASK_AFTER = 2              # corrections needed before NEO asks whether to apply it
MIN_SIMILARITY = 0.55      # what was heard and what was meant must sound alike, or it is a different request
MAX_ENTRIES = 300
PENDING, ACCEPTED, DECLINED = "pending", "accepted", "declined"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w' ]", " ", text.lower())).strip()


class PronunciationAdapter:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else None
        self.entries: dict[str, dict] = {}            # heard -> {"to": meant, "count": n, "status": pending|accepted|declined, "asked": bool}
        if self.path:
            self._load()

    def learn(self, heard: str, meant: str) -> bool:
        """Remember that `heard` was a mishearing of `meant` (pending). Returns False when the two are too different to be one."""
        heard, meant = _clean(heard), _clean(meant)
        if not heard or not meant or heard == meant:
            return False
        if difflib.SequenceMatcher(None, heard, meant).ratio() < MIN_SIMILARITY or abs(len(heard.split()) - len(meant.split())) > 2:
            return False
        entry = self.entries.setdefault(heard, {"to": meant, "count": 0, "status": PENDING, "asked": False})
        if entry["to"] != meant:                       # a different correction for the same sound: start again with the newest
            entry.update(to=meant, count=0, status=PENDING, asked=False)
        entry["count"] += 1
        if len(self.entries) > MAX_ENTRIES:
            weakest = min((k for k in self.entries if self.entries[k]["status"] != ACCEPTED), default=None,
                          key=lambda k: self.entries[k]["count"])
            if weakest is not None:
                del self.entries[weakest]
        self._save()
        return True

    def question_for(self, heard: str) -> str | None:
        """The one question to ask about this pair, if it is time to ask (corrected twice, still pending, never asked). Asking is
        recorded, so the same pair is never asked about twice."""
        entry = self.entries.get(_clean(heard))
        if entry is None or entry["status"] != PENDING or entry["asked"] or entry["count"] < ASK_AFTER:
            return None
        entry["asked"] = True
        self._save()
        return f"You've corrected '{_clean(heard)}' to '{entry['to']}' twice now. Should I always hear it that way? Say yes or no."

    def meaning(self, heard: str) -> str:
        return self.entries.get(_clean(heard), {}).get("to", "")

    def accept(self, heard: str) -> bool:
        entry = self.entries.get(_clean(heard))
        if entry is None:
            return False
        entry["status"], entry["asked"] = ACCEPTED, True
        self._save()
        return True

    def decline(self, heard: str) -> bool:
        entry = self.entries.get(_clean(heard))
        if entry is None:
            return False
        entry["status"], entry["asked"] = DECLINED, True
        self._save()
        return True

    def apply(self, text: str) -> str:
        """The text with every correction you accepted applied. Pending and declined ones are left alone."""
        out = text
        for heard, entry in sorted(self.entries.items(), key=lambda kv: -len(kv[0])):
            if entry["status"] == ACCEPTED:
                out = re.sub(rf"(?<!\w){re.escape(heard)}(?!\w)", entry["to"], out, flags=re.I)
        return out

    def confirmed(self) -> dict[str, str]:
        """The corrections you accepted: heard -> meant."""
        return {h: e["to"] for h, e in self.entries.items() if e["status"] == ACCEPTED}

    def numbered(self) -> list[tuple[str, dict]]:
        """Every remembered pair, in a stable order, for "list my corrections" and "forget correction 2"."""
        return sorted(self.entries.items(), key=lambda kv: kv[0])

    def by_number(self, number: int) -> str | None:
        items = self.numbered()
        return items[number - 1][0] if 1 <= number <= len(items) else None

    def forget(self, heard: str | None = None) -> int:
        """Forget one correction, or all of them."""
        if heard is None:
            count = len(self.entries)
            self.entries.clear()
        else:
            count = int(self.entries.pop(_clean(heard), None) is not None)
        self._save()
        return count

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.entries, indent=1), encoding="utf-8")

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for heard, entry in (data.items() if isinstance(data, dict) else []):
            if isinstance(entry, dict) and isinstance(entry.get("to"), str) and isinstance(entry.get("count"), int):
                status = entry.get("status") if entry.get("status") in (PENDING, ACCEPTED, DECLINED) else PENDING   # older files: never accepted
                self.entries[heard] = {"to": entry["to"], "count": entry["count"], "status": status, "asked": bool(entry.get("asked"))}
