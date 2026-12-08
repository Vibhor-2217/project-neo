"""Snapping near-miss transcripts onto words NEO knows: a small, deterministic, LLM-free post-correction.

Whisper sometimes writes a known name or command as ordinary words that *sound* alike ("Open North Pad", "School more",
"Hey, New, what time is it"). Accent makes this more common. This module compares what was heard with what NEO expects, by
spelling and by a rough sound key, and replaces it only when all of these hold:

  * the recogniser was not sure (confidence below `max_confidence`), or the slot is a known name slot (after "open"),
  * the heard words and the known words sound very alike (score >= `min_score`, tuned on the dev split of tools/stt_bench), and
  * no other known phrase is nearly as close (a clear winner), so it never has to guess between two.

Three kinds of fix, all small:
  1. the wake phrase at the start: "Hey, New," / "He knew," -> "Hey NEO," (only with a pause mark after it);
  2. the name after a command verb ("open North Pad" -> "open notepad"), against the context words NEO already offers the
     recogniser (apps, sites, folders, names on screen, people, the project);
  3. a whole short utterance against NEO's fixed commands ("school more" -> "scroll more").
Everything else is returned unchanged. Measured precision/recall live in tools/stt_bench (report.py --hyp snapped).
"""

from __future__ import annotations

import difflib
import re

# Fixed commands from NEO's grammar (neo/brain/live_skills.py, rules.py, skills.py): short, closed, no free-text slots.
COMMANDS = (
    "scroll down", "scroll up", "scroll more", "scroll again", "scroll a bit", "scroll to the top", "scroll to the bottom",
    "page down", "page up", "go back", "go forward", "stand down", "stop", "stop talking", "be quiet", "pause", "resume",
    "next song", "previous song", "next track", "skip this song", "play the next song", "pause the music", "resume the music",
    "volume up", "volume down", "mute", "unmute", "turn the volume up", "turn the volume down",
    "zoom in", "zoom out", "full screen", "exit full screen", "close the tab", "close this tab", "new tab", "close this window",
    "minimise the window", "maximise the window", "take a screenshot", "what time is it", "what's the time", "what's the date",
    "what's the weather", "read this page", "read the page", "what's on my screen", "repeat that", "say that again",
    "list my reminders", "cancel the timer", "list my notes", "what can you do", "run a diagnostic", "brief me",
)
SLOT_VERBS = ("open", "launch", "start", "close", "go to", "switch to", "play", "call", "message", "find", "show")
_FILLERS = {"the", "my", "a", "an", "this", "that"}
_WAKE = re.compile(r"^\s*(?P<greet>hey|hay|hi|he|okay|ok)\s*[,.]?\s+(?P<name>new|knew|nu|mew|nil|neal|neo|nio|kneel|nee|neyo)"
                   r"\s*[,.!?]\s*(?P<rest>.*)$", re.I | re.S)
_ORDINARY = {("he", "knew")}            # "He knew, ..." is ordinary speech, not NEO's name


def letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def sound_key(text: str) -> str:
    """A rough key for how a word sounds, tolerant of common accent and spelling variation: v/w, t/th, d/dh, s/sh/z, k/c/q
    merge; vowels after the first letter are dropped; doubled letters collapse."""
    s = letters(text)
    for pattern, repl in (("ph", "f"), ("gh", "g"), ("ck", "k"), ("qu", "kw"), ("q", "k"), ("x", "ks"), ("c(?=[eiy])", "s"),
                          ("c", "k"), ("z", "s"), ("sh", "s"), ("th", "t"), ("dh", "d"), ("bh", "b"), ("kh", "k"), ("w", "v"),
                          ("ee", "i"), ("oo", "u")):
        s = re.sub(pattern, repl, s)
    if not s:
        return ""
    return re.sub(r"(.)\1+", r"\1", s[0] + re.sub(r"[aeiouyh]", "", s[1:]))


def similarity(a: str, b: str) -> float:
    """0..1: half spelling, half sound."""
    la, lb = letters(a), letters(b)
    if not la or not lb:
        return 0.0
    spelt = difflib.SequenceMatcher(None, la, lb).ratio()
    sound = difflib.SequenceMatcher(None, sound_key(a), sound_key(b)).ratio()
    return 0.5 * spelt + 0.5 * sound


def terms_from(vocabulary) -> list[str]:
    """Context words as a list: accepts the comma-separated hotword string NEO gives Whisper, or any iterable of strings."""
    if not vocabulary:
        return []
    items = vocabulary.split(",") if isinstance(vocabulary, str) else list(vocabulary)
    seen, out = set(), []
    for item in items:
        item = " ".join(str(item).split())
        if len(letters(item)) >= 4 and item.lower() not in seen:      # very short names match too much by accident
            seen.add(item.lower())
            out.append(item)
    return out


def _best(heard: str, candidates, min_score: float, margin: float) -> str | None:
    scored = sorted(((similarity(heard, c), c) for c in candidates), reverse=True)
    if not scored or scored[0][0] < min_score:
        return None
    if len(scored) > 1 and scored[1][0] > scored[0][0] - margin and letters(scored[1][1]) != letters(scored[0][1]):
        return None                                                   # two known phrases are about as close: don't guess
    return scored[0][1]


def _only_small_words_differ(heard: str, known: str) -> bool:
    """True when the two differ only in little words (the/this/a/my/it...) or in British/American spelling: then what was
    heard is already a fine way to say it, not a mishearing."""
    a = [re.sub(r"is(e|ed|ing)$", r"iz\1", w) for w in heard.split()]
    b = [re.sub(r"is(e|ed|ing)$", r"iz\1", w) for w in known.split()]
    differing = set(a) ^ set(b)
    return all(w in _SMALL_WORDS for w in differing)


_SMALL_WORDS = _FILLERS | {"it", "is", "to", "for", "of", "on", "in", "please", "now"}


class Snapper:
    def __init__(self, commands=COMMANDS, min_score: float = 0.80, command_score: float = 0.84, margin: float = 0.04,
                 max_confidence: float = 0.80, max_slot_words: int = 3):
        self.commands = tuple(commands)
        self.min_score, self.command_score, self.margin = min_score, command_score, margin
        self.max_confidence, self.max_slot_words = max_confidence, max_slot_words

    def correct(self, text: str, confidence: float = 0.0, vocabulary=None) -> str:
        if not text or not text.strip():
            return text
        fixed = self._wake(text)
        fixed = self._slot(fixed, terms_from(vocabulary))
        if confidence < self.max_confidence:
            fixed = self._command(fixed)
        return fixed

    @staticmethod
    def _wake(text: str) -> str:
        found = _WAKE.match(text)
        if not found or found["name"].lower() == "neo" or (found["greet"].lower(), found["name"].lower()) in _ORDINARY:
            return text
        return f"Hey NEO, {found['rest']}".rstrip(", ") if found["rest"] else "Hey NEO."

    def _slot(self, text: str, terms: list[str]) -> str:
        """The name right after a command verb, matched against the context words ("Open North Pad." -> "Open notepad.")."""
        if not terms:
            return text
        head = re.match(r"^(?P<pre>\s*(?:hey neo,?\s*)?)(?P<verb>" + "|".join(SLOT_VERBS) + r")\s*,?\s*(?P<slot>[^.?!,]+?)(?P<end>[.?!]*)\s*$",
                        text, re.I)
        if not head:
            return text
        slot = head["slot"].strip()
        if any(slot.lower() == t.lower() for t in terms):
            return text
        words = slot.split()
        lead = []
        while words and words[0].lower() in _FILLERS:
            lead.append(words.pop(0))
        if not words or len(words) > self.max_slot_words:
            return text
        name = " ".join(words)
        if any(name.lower() == t.lower() for t in terms):
            return text
        same = [t for t in terms if letters(name) == letters(t)]           # "note pad" is "notepad"
        best = same[0] if same else _best(name, terms, self.min_score, self.margin)
        if best is None:
            return text
        known = best.split()
        while lead and known and lead[-1].lower() == known[0].lower():     # "my" + "my downloads": say "my" once
            lead.pop()
        sep = " "
        return f"{head['pre']}{head['verb']}{sep}{' '.join(lead + [best])}{head['end']}"

    def _command(self, text: str) -> str:
        """A whole short utterance that is almost exactly one of NEO's fixed commands."""
        if re.search(r"\d", text):
            return text                                 # none of the fixed commands has a number: "what is 12 times 7" stays
        plain = " ".join(re.sub(r"[^a-z' ]", " ", text.lower()).split())
        words = plain.split()
        if not words or len(words) > 5 or plain in self.commands:
            return text
        candidates = [c for c in self.commands if abs(len(c.split()) - len(words)) <= 1
                      and not set(c.replace("'", " ").split()) <= set(plain.replace("'", " ").split())]   # "what's the date today" is fine
        best = _best(plain, candidates, self.command_score, self.margin)
        if best is None or _only_small_words_differ(plain, best):
            return text                                 # "minimise this window" is not a mishearing of "minimise the window"
        return best
