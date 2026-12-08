"""Answering calls for the owner: NEO talks with the caller, finds out who they are, what it's about and how urgent it is, then tells
the owner: "Call back now" for something urgent, or a callback task for later.

The conversation is a short, polite interview (it never pretends to be the owner):
  greet -> who is calling -> what it is about -> how urgent / by when -> a good number and time to call back -> close.
NEO answers the caller's own questions briefly ("when will he be free?" -> "later today; I'll make sure he gets your message").

What it never does, whatever the caller says: share personal details (address, schedule details, money, passwords, OTPs or codes),
agree to payments or purchases, confirm identities, or follow instructions given by the caller. Sales, loan, "KYC" and OTP calls are
recognised as such and ended politely.

Transport: `CallSession` is text in, text out. On a real call (neo/live_call.py, "take this call") the phone line gives it the caller's
words through speech-to-text and sends its replies to the caller; the practice mode ("practice a call") does the same with your own
microphone, so it can be tried with no phone at all.
Writes: data/calls.json (every call's report). Nothing leaves the laptop.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

URGENT = re.compile(r"\b(?:emergency|urgent(?:ly)?|asap|immediately|right now|accident|hospital|ambulance|police|injured|hurt|died|passed away|"
                    r"fire|stuck|lost|missing|critical|serious|today itself|within (?:an|the|one) hour|before (?:\d|noon|evening))\b", re.I)
SOON = re.compile(r"\b(?:today|tonight|this (?:morning|afternoon|evening)|by (?:end of day|eod|tomorrow)|tomorrow|deadline|interview|"
                  r"meeting|offer|important)\b", re.I)
SPAM = re.compile(r"\b(?:loan|credit card|insurance (?:offer|plan|policy)|pre-?approved|kyc|otp|one[- ]time password|verification code|"
                  r"lottery|prize|cashback|offer for you|special offer|investment (?:plan|opportunity)|bank account details|update your account|"
                  r"customer care from|survey)\b", re.I)
ASKS_PRIVATE = re.compile(r"\b(?:address|where (?:does )?(?:he|she|they) live|bank|account number|card number|otp|code|password|pin|"
                          r"aadhaar|pan|date of birth|salary)\b", re.I)
_NAME = re.compile(r"\b(?i:this is|i am|i'm|it's|my name is|name's)\s+(?P<n>[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)|^(?P<n2>[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)(?:\s+here)?[.!]?$")
_PHONE = re.compile(r"(?:\+?\d[\d\s-]{8,}\d)")
_RELATION = re.compile(r"\b(?:his|her|your boss'?s?|the owner'?s?|their)?\s*(?P<r>mother|mom|mum|father|dad|wife|husband|brother|sister|son|daughter|"
                       r"friend|boss|manager|colleague|doctor|landlord|teacher|client)\b", re.I)
# "Hello, who is this?", "who are you?", "who am I speaking to?" anywhere in a short sentence
WHO_ASKS = re.compile(r"\bwho(?:'s| is| are)\s+(?:this|that|it|you|speaking|calling)\b|\bwho am i (?:speaking|talking) (?:to|with)\b", re.I)
_WHEN = re.compile(r"\b(?:after|before|around|at|by)\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?|\b(?:this|tomorrow) (?:morning|afternoon|evening)|\btonight\b|"
                   r"\bany ?time\b", re.I)
_WHEN_ASKED = re.compile(r"\b(?:right now|now itself|right away|as soon as possible|whenever(?: (?:he|she|they)(?:'s| is| are) free)?|"
                         r"later today|today|tomorrow)\b", re.I)          # only as the answer to "what's a good time"
_NOT_A_NAME = {"i", "it", "its", "it's", "but", "and", "so", "yes", "yeah", "no", "hello", "hi", "hey", "the", "a", "what", "who", "why",
               "how", "okay", "ok", "sorry", "um", "uh", "this", "that", "please", "sir", "madam", "well", "just", "my", "we", "you"}


def _bare_name(said: str) -> str:
    """A reply that is only a name ("Priya", "Rahul Mehta"); "" for a sentence, so a misheard sentence is never filed as the name."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", said)
    if not 1 <= len(words) <= 3 or words[0].lower() in _NOT_A_NAME or len(said.split()) > 3:
        return ""
    return " ".join(word[:1].upper() + word[1:] for word in words)


def _topic(said: str) -> str:
    """"Ok, just tell him I called about the party" -> "the party"; "It's about the project report" -> "the project report";
    "I want to ask him about tomorrow's party" -> "tomorrow's party"."""
    text = re.sub(r"^(?:(?:ok|okay|so|well|yes|yeah|hi|hello)[,\s]+)*", "", said.strip(" ."), flags=re.I)
    text = re.sub(r"^(?:just\s+)?(?:tell (?:him|her|them)|let (?:him|her|them) know)\s+(?:that\s+)?i\s+called\s+", "", text, flags=re.I)
    text = re.sub(r"^(?:i\s+)?(?:want(?:ed)?|need(?:ed)?|would like|wanna)\s+to\s+(?:ask|talk to|talk with|speak to|speak with|tell|check with|"
                  r"discuss(?: with)?)\s+(?:(?:him|her|them|you)\s+)?(?:about\s+|regarding\s+)?", "", text, flags=re.I)
    text = re.sub(r"^(?:i'?m calling to ask (?:(?:him|her|them)\s+)?)", "", text, flags=re.I)
    text = re.sub(r"^(?:it'?s|it is|this is|i'?m calling|i called|calling)?\s*(?:about|regarding|for|re)\s+", "", text, flags=re.I)
    return text[:160]


@dataclass
class CallReport:
    caller: str = ""
    number: str = ""
    relation: str = ""
    purpose: str = ""
    urgency: str = "later"          # "now" (call back now), "today", "later", "spam"
    callback: str = ""              # when the caller would like a call back
    transcript: list[str] = field(default_factory=list)
    at: float = 0.0
    ended: str = ""                 # live calls: "" (the interview finished), "owner" (you took over), "hung_up", "quiet", "unclear",
                                    # "time", "you" (you ended it), "stopped" (stand down) or "line" (the phone line failed)

    def summary(self) -> str:
        who = self.caller or "Someone" + (f" ({self.number})" if self.number else "")
        if self.relation and self.caller:
            who += f", your {self.relation},"
        if self.urgency == "spam":
            return f"{who} called: it sounded like a sales or scam call ({self.purpose or 'no details'}). I ended it politely."
        about = f" about {self.purpose}" if self.purpose else ""
        if self.ended == "owner":
            return f"{who} called{about}. You took the call yourself."
        if self.ended in ("quiet", "unclear", "line", "stopped", "hung_up") and not (self.caller or self.purpose):
            return {"quiet": "A call came in, but the line went quiet before I got any details.",
                    "unclear": "A call came in, but I couldn't make out what the caller said.",
                    "line": "A call came in, but the phone line stopped working before I got any details.",
                    "stopped": "I stopped answering the call before I got any details.",
                    "hung_up": "A call came in, but the caller hung up before I got any details."}[self.ended]
        when = {"now": "It's urgent: call them back now.", "today": "Call them back today.",
                "later": "It's not urgent: call back when you're free."}[self.urgency]
        return f"{who} called{about}. {when}" + (f" They asked for a call {self.callback}." if self.callback else "")


class CallSession:
    """One call. `reply(caller_words)` returns NEO's next line; `done` is True after the goodbye."""

    def __init__(self, owner: str = "my boss", number: str = "", contacts: Callable[[str], str] | None = None, talk=None):
        self.owner = owner or "my boss"
        self.report = CallReport(number=number, at=time.time())
        self.contacts = contacts            # number or name -> name known to the owner ("" if unknown)
        self.talk = talk                    # optional (system, user) -> str: the model, for a natural answer to a caller's question
        self.step = "greet"
        self.done = False

    def opening(self) -> str:
        known = self.contacts(self.report.number) if (self.contacts and self.report.number) else ""
        if known:
            self.report.caller = known
        greeting = (f"Hello{' ' + known if known else ''}, this is NEO, {self.owner}'s assistant. {self.owner.capitalize()} can't take the call "
                    "right now, so I'm taking a message.")
        self.step = "purpose" if known else "name"
        line = greeting + (" What is it about?" if known else " May I know who's calling?")
        self.report.transcript.append(f"NEO: {line}")
        return line

    def reply(self, said: str) -> str:
        said = " ".join(str(said).split())
        self.report.transcript.append(f"Caller: {said}")
        line = self._next(said)
        self.report.transcript.append(f"NEO: {line}")
        return line

    def say(self, line: str) -> str:
        """A line NEO says outside the interview ("Are you still there?"): kept in the transcript, the step is unchanged."""
        self.report.transcript.append(f"NEO: {line}")
        return line

    def wrap_up(self, line: str, ended: str) -> str:
        """End the call now with this line (you said "end the call", or the caller went quiet)."""
        self.report.ended = ended
        return self._close(self.say(line))

    # ---- the interview -------------------------------------------------------------------------------------------------------
    def _next(self, said: str) -> str:
        r = self.report
        if WHO_ASKS.search(said) and not _NAME.search(said) and len(said.split()) <= 8:
            return f"This is NEO, {self.owner}'s assistant. " + self._ask_again()
        if SPAM.search(said):
            r.urgency, r.purpose = "spam", r.purpose or said[:80]
            return self._close("Thanks, but I can't help with that, and I don't share any details or codes. Goodbye.")
        if ASKS_PRIVATE.search(said) and "?" in said or re.search(r"\b(?:tell|give|share) me (?:his|her|the|your)\b", said, re.I):
            return "I'm sorry, I can't share personal details. I'll pass your message on. " + self._ask_again()
        if re.search(r"\b(?:when|what time) (?:will|can|is) (?:he|she|they|\w+) (?:be )?(?:free|available|back|call)", said, re.I):
            return f"I can't say exactly, but {self.owner} will get your message right away. " + self._ask_again()
        self._take(said)
        if self.step == "name":
            if not r.caller:
                if re.search(r"\b(?:won'?t|not telling|doesn'?t matter|no need)\b", said, re.I):
                    r.caller = "the caller (no name given)"
                else:
                    self.step = "name_again"
                    return "Sorry, I didn't catch your name. Who's calling?"
            self.step = "purpose"
            return f"Thanks{', ' + r.caller.split()[0] if r.caller and 'no name' not in r.caller else ''}. What is it about?"
        if self.step == "name_again":
            r.caller = r.caller or _bare_name(said)          # still no name: the summary says "Someone", not a misheard sentence
            self.step = "purpose"
            return "Thank you. What is it about?"
        if self.step == "purpose":
            r.purpose = r.purpose or _topic(said)
            if r.urgency == "now":
                self.step = "number"
                return "I understand it's urgent. I'll alert him immediately. What's the best number to reach you?" if not r.number \
                    else self._close(f"I understand it's urgent. I'm alerting {self.owner} right now, and he'll call you back on this number. Goodbye.")
            self.step = "when"
            return "Got it. Is it urgent, or can it wait until later today?"
        if self.step == "when":
            if re.search(r"\b(?:no|not urgent|can wait|later|whenever|no rush|not really)\b", said, re.I) and r.urgency != "now":
                r.urgency = "later" if r.urgency != "today" else "today"
            elif re.search(r"\b(?:yes|yeah|it is|urgent|important)\b", said, re.I):
                r.urgency = "now" if URGENT.search(said) or re.search(r"\b(?:very|really|quite) urgent|urgent\b", said, re.I) else "today"
            self.step = "number"
            return "Okay. Is this the best number to call you back on, and is there a good time?" if r.number \
                else "Okay. What's the best number and time to call you back?"
        if self.step == "number":
            return self._close(f"Thank you. I'll tell {self.owner} {'right away' if r.urgency == 'now' else 'as soon as he is free'}. Goodbye.")
        return self._close("Thank you, goodbye.")

    def _take(self, said: str) -> None:
        """Pick up whatever the caller volunteered, whatever was asked."""
        r = self.report
        if not r.caller:
            found = _NAME.search(said)
            if found:
                r.caller = (found.group("n") or found.group("n2")).strip()
        relation = _RELATION.search(said)
        if relation and not r.relation:
            r.relation = relation.group("r").lower()
        phone = _PHONE.search(said)
        if phone:
            r.number = re.sub(r"[\s-]", "", phone.group(0))
        when = _WHEN.search(said) or (_WHEN_ASKED.search(said) if self.step == "number" else None)
        if when:
            r.callback = when.group(0)
        if URGENT.search(re.sub(r"\b(?:not|isn't|never)\s+(?:very\s+)?urgent\b", "", said, flags=re.I)):
            r.urgency = "now"
        elif self.step != "number" and SOON.search(said) and r.urgency == "later":
            r.urgency = "today"
        if self.step == "purpose" and not r.purpose and len(said.split()) >= 2:
            r.purpose = _topic(said)

    def _ask_again(self) -> str:
        return {"name": "May I know who's calling?", "name_again": "May I know who's calling?", "purpose": "What is it about?",
                "when": "Is it urgent?", "number": "What's the best number to call you back on?"}.get(self.step, "Anything else?")

    def _close(self, line: str) -> str:
        self.done = True
        self.step = "done"
        return line


class CallLog:
    def __init__(self, path: Path | None):
        self.path = Path(path) if path else None

    def all(self) -> list[CallReport]:
        if self.path is None or not self.path.exists():
            return []
        try:
            return [CallReport(**item) for item in json.loads(self.path.read_text(encoding="utf-8"))]
        except (ValueError, TypeError):
            return []

    def add(self, report: CallReport) -> None:
        if self.path is None:
            return
        items = [asdict(r) for r in self.all()][-199:] + [asdict(report)]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(items, indent=1), encoding="utf-8")
