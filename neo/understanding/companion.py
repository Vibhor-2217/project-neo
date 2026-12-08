"""Compassion: answering a feeling like a person who is paying attention, not like a file manager.

NEO is a program and says so honestly: it does not claim to feel what you feel. What it can do is notice how you
are, respond kindly and specifically, avoid lecturing, offer one small useful thing, and change its own behaviour
when it is the cause of the trouble (slow down, apologise properly, offer another way). The wording varies, so it
does not repeat itself, and it is chosen by plain code, so it is always safe to say.

An `Offer` is a small thing NEO proposes ("Want me to set a five minute break timer?"). If your next words are "yes",
it is done (through the normal tools and safety checks). If they are "no", it drops the subject gracefully.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from neo.brain import Action
from neo.understanding import intent as kinds


@dataclass
class Offer:
    question: str                  # what NEO asked, spoken as part of the answer
    action: Action | None          # what happens on "yes" (None: it was an invitation to talk, and "yes" just opens the door)
    declined: str = "Okay. I'm here if you want anything."
    accepted: str = "Go ahead. I'm listening."
    run: Callable[[], str] | None = None          # something to do on "yes" that is not a tool (save a routine)
    on_decline: Callable[[], None] | None = None  # something to remember on "no" (do not offer this again)


@dataclass
class Caring:
    text: str
    mood: str                      # how it should sound: happy, sympathetic, apologetic
    offer: Offer | None = None


def _pick(options: list[str], n: int) -> str:
    return options[n % len(options)]


class Companion:
    def __init__(self, address: Callable[[], str | None] = lambda: None, now: Callable[[], datetime] = datetime.now):
        self.address = address
        self.now = now
        self._count: dict[str, int] = {}

    # ------------------------------------------------------------------ the one entry point
    def respond(self, intent: kinds.Intent, frustration_streak: int = 0) -> Caring:
        feeling = intent.emotion
        n = self._count.get(feeling, 0)
        self._count[feeling] = n + 1
        who = self.address()
        name = f", {who}" if who else ""
        late = self.now().hour >= 23 or self.now().hour < 5

        if feeling == kinds.FRUSTRATED:
            return self._frustrated(name, frustration_streak, n)
        if feeling == kinds.ABOUT_NEO:
            return Caring(_pick([
                f"That's fair to ask{name}. I'm a program, so I won't pretend to feel what you do. But I do pay attention to how you're "
                "doing, and it matters to me that I get this right for you. Tell me what went wrong and I'll fix it.",
                f"I'd rather be honest than act. I don't feel things the way you do{name}, but I notice when you're frustrated or "
                "worn out, and I try to change what I'm doing because of it. What would help right now?",
            ], n), "sympathetic")
        if feeling == kinds.STRESSED:
            return Caring(
                _pick([f"That sounds like a lot{name}. One thing at a time. Want me to set a five minute break timer, or would you rather talk it through?",
                       f"I'm sorry you're under that pressure{name}. Let's make it smaller. Tell me the one thing that matters most, "
                       "and I can set a timer for it, or take a note so it's off your mind. Want a five minute break first?"], n),
                "sympathetic", Offer("", Action("set_timer", {"seconds": 300, "label": "take a break", "kind": "reminder"}),
                                     "Alright. Tell me when you want to start on it."))
        if feeling == kinds.TIRED:
            extra = " It's quite late, too." if late else ""
            return Caring(
                _pick([f"You sound worn out{name}.{extra} Rest matters more than one more task. Want me to remind you in thirty minutes to stop and sleep?",
                       f"That's a heavy kind of tired{name}.{extra} Do you want a reminder in half an hour to wind down?"], n),
                "sympathetic", Offer("", Action("set_timer", {"seconds": 1800, "label": "wind down and rest", "kind": "reminder"}),
                                     "Okay. Take care of yourself."))
        if feeling == kinds.SAD:
            return Caring(_pick([
                f"I'm sorry you're feeling low{name}. You don't have to fix anything right now. I'm here. Do you want to tell me what happened?",
                f"That sounds really hard{name}. I'm listening. Say as much or as little as you like. Do you want to talk about it?",
            ], n), "sympathetic", Offer("", None, "That's okay. I'm here whenever you want.", "I'm listening. Take your time."))
        if feeling == kinds.LONELY:
            return Caring(f"I'm glad you told me{name}. I'm here and I'm listening. Would you like to talk for a bit?",
                          "sympathetic", Offer("", None, "That's okay. I'm here.", "I'm listening. What's on your mind?"))
        if feeling == kinds.DISAPPOINTED:
            return Caring(_pick([
                f"I'm sorry{name}. That hurts, and it says nothing about your worth. When you're ready, I can show your applications "
                "so we can line up the next one. Shall I?",
                f"That's disappointing, and you're allowed to feel it{name}. Want me to pull up your applications so we can plan the next step?",
            ], n), "sympathetic", Offer("", Action("list_applications", {}), "No rush. I'm here when you're ready."))
        if feeling == kinds.WORRIED:
            return Caring(f"That's a lot to carry{name}. Let's look at what you can control right now. Do you want to tell me the worry in one sentence?",
                          "sympathetic", Offer("", None, "Okay. I'm here if it helps.", "Go on. One sentence is enough."))
        if feeling == kinds.HAPPY:
            note = Offer("", Action("add_note", {"text": intent.text.strip().rstrip(".!")}), "Okay. Enjoy the moment.")
            return Caring(_pick([
                f"That's wonderful news{name}! Congratulations, you earned it. Shall I save that as a note?",
                f"Brilliant{name}! I'm really glad for you. Want me to note it down so you remember today?",
            ], n), "happy", note)
        return Caring(f"I hear you{name}. Tell me more, or tell me what would help.", "sympathetic")

    # ------------------------------------------------------------------ when NEO is the problem
    def _frustrated(self, name: str, streak: int, n: int) -> Caring:
        if streak >= 3:
            return Caring(_pick([
                f"I keep missing it{name}, and I'm sorry. Let's reset. Say 'clear the conversation', then tell me what you need in "
                "one short sentence. If speaking isn't working, you can type it instead.",
                f"I'm still getting this wrong{name}. Say 'clear the conversation' and we'll start fresh, or type what you need, "
                "or say just the action and the thing, like 'open Astro'.",
                f"Sorry{name}, I haven't helped yet. Say 'clear the conversation' to start over, or type it instead. If it's "
                "something I can't do, say 'what can you do' and I'll tell you honestly.",
            ], streak - 3), "apologetic")
        if streak == 2:
            return Caring(f"You're right{name}, I should have got that by now. Let me slow down. What is the one thing you want me to do?",
                          "apologetic")
        return Caring(_pick([
            f"I'm sorry{name}. That's on me, not you. Tell me what you want, and I'll get it right.",
            f"You're right to be annoyed{name}. I'll listen properly this time. What do you need?",
        ], n), "apologetic")

    # ------------------------------------------------------------------ the offer
    @staticmethod
    def ask(offer: Offer) -> str:
        return offer.question
