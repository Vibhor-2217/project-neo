"""Short-term conversation memory: the last few exchanges.

This is what lets NEO understand "that folder", "it", or "the one you opened".
It is kept in RAM only, so it is forgotten when NEO stops. Long-term memory
(a profile, preferences) is a later phase. Only the last few turns are kept,
because a longer history makes the LLM slower.
"""

from collections import deque

MAX_ASSISTANT_CHARS = 300  # keep old replies short so the model's context stays small


class ConversationMemory:
    def __init__(self, max_turns: int = 4):
        self.turns: deque[tuple[str, str]] = deque(maxlen=max_turns)

    def add(self, user_text: str, assistant_text: str) -> None:
        self.turns.append((user_text, assistant_text[:MAX_ASSISTANT_CHARS]))

    def clear(self) -> None:
        self.turns.clear()

    def messages(self) -> list[dict]:
        """The history in the format chat models expect."""
        out: list[dict] = []
        for user_text, assistant_text in self.turns:
            out.append({"role": "user", "content": user_text})
            out.append({"role": "assistant", "content": assistant_text})
        return out
