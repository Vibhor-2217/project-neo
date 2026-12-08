"""What the conversation is doing right now: the state that lets "yes", "no, the other one" and "that" mean something."""

import time
from dataclasses import dataclass, field

from neo.understanding.companion import Offer
from neo.understanding.intent import Intent

OFFER_LIFETIME_S = 90.0        # a "want me to...?" is forgotten after a minute and a half
CLARIFY_LIFETIME_S = 90.0
MAX_TURNS = 12


@dataclass
class Clarification:
    """NEO asked what the user meant and is waiting for the answer."""
    obj: str                   # what the user said, e.g. "the mood"
    verb: str
    asked_at: float = field(default_factory=time.monotonic)


@dataclass
class LastAction:
    tool: str
    args: dict
    request: str
    verb: str
    ok: bool
    at: float = field(default_factory=time.monotonic)


class DialogState:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.turns: list[Intent] = []
        self.frustration_streak = 0
        self._offer: Offer | None = None
        self._offer_at = 0.0
        self._clarify: Clarification | None = None
        self.last_action: LastAction | None = None

    # ------------------------------------------------------------------ the offer NEO just made
    def offer(self, offer: Offer | None) -> None:
        self._offer, self._offer_at = offer, self.clock()

    def take_offer(self) -> Offer | None:
        """The standing offer, if it is still fresh. It is consumed: an offer is answered once."""
        offer, self._offer = self._offer, None
        if offer is None or self.clock() - self._offer_at > OFFER_LIFETIME_S:
            return None
        return offer

    @property
    def has_offer(self) -> bool:
        return self._offer is not None and self.clock() - self._offer_at <= OFFER_LIFETIME_S

    # ------------------------------------------------------------------ a clarifying question NEO asked
    def clarify(self, clarification: Clarification | None) -> None:
        self._clarify = clarification

    def take_clarification(self) -> Clarification | None:
        pending, self._clarify = self._clarify, None
        if pending is None or self.clock() - pending.asked_at > CLARIFY_LIFETIME_S:
            return None
        return pending

    @property
    def has_clarification(self) -> bool:
        return self._clarify is not None and self.clock() - self._clarify.asked_at <= CLARIFY_LIFETIME_S

    # ------------------------------------------------------------------ the thread of the conversation
    def note(self, intent: Intent) -> None:
        self.turns.append(intent)
        del self.turns[:-MAX_TURNS]
        self.frustration_streak = self.frustration_streak + 1 if intent.emotion == "frustrated" else 0

    def reset(self) -> None:
        self.turns.clear()
        self.frustration_streak = 0
        self._offer = self._clarify = self.last_action = None
