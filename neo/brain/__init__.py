"""The brain: turns a sentence into either a tool call or a plain reply.

Any object with a `decide(text, tools, history)` method is a valid brain. That is
what lets us swap the rule-based brain (offline, predictable) for the LLM brain
(understands more phrasings) without changing anything else.
"""

from dataclasses import dataclass, field
from typing import Protocol

from neo.tools import Tool


class BrainError(Exception):
    """The brain could not produce a usable decision (e.g. the LLM is offline)."""


@dataclass(frozen=True)
class Action:
    tool: str
    args: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Reply:
    text: str
    mood: str = ""   # how it should sound: happy, playful, sympathetic, apologetic (empty = neutral)


Decision = Action | Reply


class Brain(Protocol):
    def decide(self, text: str, tools: list[Tool], history: list[dict] | None = None) -> Decision: ...
