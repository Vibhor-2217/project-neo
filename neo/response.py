"""What NEO answers: one text for the screen, a shorter one for the voice.

A listing of 19 items belongs on the screen, but reading all 19 aloud is useless.
So every answer carries both: `display` is complete, `speech` is what is said.
When the spoken part is cut short, `more` holds the rest, so "read more" can continue.
"""

import re
from dataclasses import dataclass

MAX_SPOKEN_CHARS = 130   # about 20 words, 7 seconds of speech
MORE_CHUNK_CHARS = 260   # what "read more" speaks each time


def _cut(flat: str, limit: int) -> tuple[str, str]:
    """Split text at the last sentence end (or word) before `limit`: (first part, rest)."""
    if len(flat) <= limit:
        return flat, ""
    window = flat[:limit]
    sentence_end = max(window.rfind(". "), window.rfind("? "), window.rfind("! "))
    cut = sentence_end + 1 if sentence_end >= limit // 2 else len(window.rsplit(" ", 1)[0])
    return flat[:cut].strip(), flat[cut:].strip()


def shorten_for_speech(text: str, limit: int = MAX_SPOKEN_CHARS) -> str:
    """Keep spoken replies short. Long text is shown on screen instead."""
    first, rest = _cut(" ".join(text.split()), limit)
    return first + ("... the rest is on your screen." if rest else "")


def next_chunk(rest: str, size: int = 0) -> tuple[str, str]:
    """(what to say now, what is still left) for "read more". `size` is set when a document is being read aloud in long parts."""
    return _cut(rest, size or MORE_CHUNK_CHARS)


def list_names_for_speech(names: list[str], limit: int = 12) -> str:
    """"Amdocs Docs, Astro, Development, and 9 more." Used when the user asks for a list to be read out."""
    clean = [re.sub(r"[_\-]+", " ", name).strip() for name in names]
    head = clean[:limit]
    if len(clean) > limit:
        return ", ".join(head) + f", and {len(clean) - limit} more."
    if len(head) > 1:
        return ", ".join(head[:-1]) + f", and {head[-1]}."
    return (head[0] + ".") if head else ""


@dataclass(frozen=True)
class Response:
    display: str
    speech: str
    title: str = ""   # shown above the answer, e.g. the full path of the folder that was listed
    more: str = ""    # the part of a long text that was not spoken, for "read more"
    mood: str = ""    # how it should sound: happy, playful, sympathetic, apologetic (empty = neutral)
    more_chunk: int = 0   # how much "read more" says each time (0 = the usual short part; reading a document aloud uses long parts)

    @property
    def silent(self) -> bool:
        """True when there is nothing to show or say (an acknowledgement such as "okay")."""
        return not self.display.strip() and not self.speech.strip()

    @classmethod
    def of(cls, text: str, mood: str = "", limit: int = MAX_SPOKEN_CHARS) -> "Response":
        """A plain answer: say what is shown, shortened if long."""
        return cls(display=text, speech=shorten_for_speech(text, limit), mood=mood)

    @classmethod
    def reading(cls, display: str, text: str) -> "Response":
        """A text being read to the user: the first part is spoken, "read more" continues."""
        first, rest = _cut(" ".join(text.split()), MAX_SPOKEN_CHARS * 2)
        speech = first + (" ... Say read more to continue." if rest else "")
        return cls(display=display, speech=speech, more=rest)

    @classmethod
    def aloud(cls, display: str, text: str, part: int = 900, intro: str = "") -> "Response":
        """A document read aloud: about 45 seconds at a time, and "read more" continues with parts of the same length."""
        first, rest = _cut(" ".join(text.split()), part)
        speech = (intro + " " if intro else "") + first + (" ... Say read more for the next part." if rest else " That's the end.")
        return cls(display=display, speech=speech, more=rest, more_chunk=part)

    def with_mood(self, mood: str) -> "Response":
        return self if self.mood or not mood else Response(self.display, self.speech, self.title, self.more, mood, self.more_chunk)
