"""Deciding whether a spoken sentence is meant for NEO.

In hands-free mode the microphone hears everything: the TV, other people, you
talking to yourself. A sentence only counts if it starts with the wake word
("Hey NEO, open the desktop"), or if NEO has just answered and is waiting for
your reply (the conversation window).
"""

import difflib
import re
import time
from dataclasses import dataclass
from typing import Callable

_PREFIX = re.compile(r"^(?:(?:hey|hi|ok|okay|hello|yo|a|he|hay|hei|eh|ay)\s+)?(?P<word>[a-z']+)\s*(?P<rest>.*)$", re.I | re.S)
# How "NEO" sounds once Whisper has written it down on this laptop: an n (or m) sound, a front vowel, and an "o", "u" or "l" ending,
# sometimes with a vowel or a "p" before it. Seen live: inio, enio, penio, meo, neel, nayo, niyo (29 Nov). "new", "now", "no", "need",
# "nail" and "near" do not fit, so ordinary speech does not wake NEO.
_WAKE_SOUND = re.compile(r"^(?:i|e|pe|pi|he|ge)?(?:n(?:e|i|ee|ea|ei|ay|ey|iy|y|ie)|m(?:e|i|y|ie))y?(?:o|oh|u|l)$")
_NOT_WAKE = {"mayo", "nil", "mil", "mel", "meu", "pil", "pel", "eel", "nel"}
_SPELLED = re.compile(r"\b(?:[a-z][-.](?:\s?))+[a-z]\b", re.I)          # "N-E-O" -> "NEO"


def sounds_like_neo(word: str) -> bool:
    """True when a written word is a plausible hearing of "NEO" (see _WAKE_SOUND)."""
    letters = re.sub(r"[^a-z]", "", word.lower())
    return bool(letters) and letters not in _NOT_WAKE and bool(_WAKE_SOUND.match(letters))


_GREETINGS = {"hey", "hi", "ok", "okay", "hello", "yo", "a", "he", "hay", "hei", "eh", "ay", "oh"}


def name_only(text: str) -> bool:
    """At most two words once a greeting is dropped ("Anya.", "In you.", "Peer Neil."): what the name alone becomes when Whisper
    mishears it. Only then may the sound of "Hey NEO" wake NEO on its own (measured 29 Nov: on longer sentences such as "write an
    email" or "open a pdf" the sound detector was fooled; on 117 short ones it never was)."""
    words = re.sub(r"[,.;:!?]", " ", text).split()
    if words and words[0].lower() in _GREETINGS:
        words = words[1:]
    return len(words) <= 2


@dataclass(frozen=True)
class GateResult:
    command: str | None   # what to do. None means: ignore this sentence
    woke: bool            # True if the wake word was said
    # command == "" with woke=True means only "Hey NEO" was said.


class WakeGate:
    def __init__(self, wake_words: tuple[str, ...] = ("neo",), window_s: float = 12.0,
                 clock: Callable[[], float] = time.monotonic):
        self.wake_words = {w.lower() for w in wake_words}
        self.window_s = window_s
        self.clock = clock
        self._opened_at = float("-inf")

    def is_open(self) -> bool:
        return self.clock() - self._opened_at < self.window_s

    def touch(self) -> None:
        """Start (or extend) the conversation window. Called after NEO has spoken."""
        self._opened_at = self.clock()

    open_window = touch

    def _is_wake_word(self, word: str) -> bool:
        word = word.lower().strip("'")
        if word in self.wake_words or sounds_like_neo(word):
            return True
        # "neon", "neo's" and similar small misspellings
        return any(len(word) >= 3 and difflib.SequenceMatcher(None, word, w).ratio() >= 0.85
                   for w in self.wake_words)

    def hear(self, text: str) -> GateResult:
        for candidate in (text, _SPELLED.sub(lambda m: re.sub(r"[-.\s]", "", m.group(0)), text)):
            sentence = re.sub(r"[,.;:!?]", " ", candidate).strip()
            found = _PREFIX.match(sentence)
            if found and self._is_wake_word(found.group("word")):
                self.touch()
                return GateResult(command=found.group("rest").strip(), woke=True)
        if self.is_open():
            addressed = re.fullmatch(r"(?:and|you)\s+([a-z]+)", sentence, re.I)
            if addressed and self._is_wake_word(addressed[1]):
                self.touch()
                return GateResult(command="", woke=True)
            return GateResult(command=text.strip(), woke=False)
        return GateResult(command=None, woke=False)


# ---- yes / no answers --------------------------------------------------------

_YES = {"y", "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "go ahead", "do it", "please do",
        "allow", "affirmative", "correct", "absolutely", "definitely", "sure thing"}
_NO = {"n", "no", "nope", "cancel", "don't", "do not", "stop", "negative", "never mind", "nevermind",
       "no thanks", "not now", "deny", "abort"}


_STRICT_YES = {"i confirm", "confirm", "i confirm it", "i confirm this", "yes i confirm", "i confirm that", "confirmed", "i do confirm"}


def parse_strict_confirmation(text: str) -> bool | None:
    """For high-risk actions: True only for the exact phrase "I confirm". A plain "yes" is None (not accepted),
    "no" or "cancel" is False."""
    cleaned = re.sub(r"[^a-z' ]", " ", text.lower())
    cleaned = " ".join(re.sub(r"^(?:hey |ok )?neo\s+", "", " ".join(cleaned.split())).split())
    if cleaned in _STRICT_YES:
        return True
    if cleaned in _NO or (cleaned.split() and cleaned.split()[0] in ("no", "nope", "cancel", "stop")):
        return False
    return None


def parse_phrase_and_passphrase(text: str) -> bool | None:
    """For voice-authenticated confirmation: "I confirm" followed by the passphrase. Only the start is checked here; the passphrase
    itself is checked against the stored hash by the speaker profiles, together with the voice."""
    cleaned = re.sub(r"[^a-z' ]", " ", text.lower())
    cleaned = " ".join(re.sub(r"^(?:hey |ok )?neo\s+", "", " ".join(cleaned.split())).split())
    if re.match(r"^(?:yes )?(?:i )?(?:do )?confirm(?:ed)?\b", cleaned):
        return True
    words = cleaned.split()
    if words and words[0] in ("no", "nope", "cancel", "stop"):
        return False
    return None


def parse_confirmation(text: str) -> bool | None:
    """True for yes, False for no, None if it was neither. Only short answers count, so a long
    sentence that happens to contain "yes" can never approve an action."""
    cleaned = re.sub(r"[^a-z' ]", " ", text.lower())
    cleaned = re.sub(r"^(?:hey |ok )?neo\s+", "", " ".join(cleaned.split()))
    if cleaned in _YES:
        return True
    if cleaned in _NO:
        return False
    words = cleaned.split()
    if 0 < len(words) <= 4:
        if words[0] in ("yes", "yeah", "yep", "yup", "sure"):
            return True
        if words[0] in ("no", "nope", "cancel", "stop"):
            return False
    return None


# ---- is the sentence finished? ----------------------------------------------

# A sentence ending in one of these is clearly unfinished: "open the", "read my", "open the first".
_UNFINISHED_ENDINGS = {
    "the", "a", "an", "my", "to", "of", "on", "in", "for", "and", "with", "from", "that", "at", "by", "about",
    "called", "named", "number", "is", "are", "or", "then", "also", "me", "your",
    "open", "read", "close", "list", "show", "find", "search", "set", "take", "remind", "what", "who", "how",
    "tell", "give", "go", "start", "launch", "make", "play", "write", "add",
    "first", "second", "third", "fourth", "fifth", "last",
}


_HESITATIONS = {"u", "uh", "um", "umm", "uhm", "er", "erm", "ah", "eh", "hmm", "mm", "uhh", "o", "oh"}      # a bigger model writes "uh" as "O"
# P10: two-word fragments like "open project" or "read file" are almost always followed by the name ("NEO", "audit")
_UNFINISHED_TWO_WORD = {"project", "folder", "file", "document", "app", "application", "window", "note", "timer", "reminder"}
_ACTION_STARTS = {"open", "close", "read", "list", "show", "find", "search", "delete", "remove", "set", "start", "launch"}


def looks_complete(text: str) -> bool:
    """Did the user finish the sentence? Used to stop listening early after a short pause."""
    words = re.sub(r"[^a-z0-9' ]", " ", text.lower()).split()
    while words and words[-1] in _HESITATIONS:           # "open the... uh" is still unfinished
        words.pop()
        if not words or words[-1] in _UNFINISHED_ENDINGS or len(words) < 2:
            return False
    if len(words) == 2 and words[0] in _ACTION_STARTS and words[1] in _UNFINISHED_TWO_WORD:
        return False
    return bool(words) and words[-1] not in _UNFINISHED_ENDINGS
