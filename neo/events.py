"""A live feed of what NEO is doing: its state, the conversation, alerts.

The assistant publishes here; the HUD (dashboard) reads a snapshot every half second. It is the only
thing the two share, so the dashboard can never block or crash the assistant.
"""

import threading
import time
from collections import deque
from typing import Callable

STATES = ("starting", "idle", "listening", "thinking", "speaking", "standby")


class EventHub:
    def __init__(self, max_log: int = 300, clock: Callable[[], float] = time.time):
        self._lock = threading.Lock()
        self._clock = clock
        self._log: deque[dict] = deque(maxlen=max_log)
        self._next_id = 1
        self._state, self._since = "starting", clock()
        self._info: dict = {}
        self.started = clock()
        self.on_alert: Callable[[str], None] | None = None      # the notification centre listens here

    @property
    def state(self) -> str:
        return self._state

    def set_state(self, state: str) -> None:
        if state not in STATES:
            raise ValueError(f"unknown state {state!r}")
        with self._lock:
            if state != self._state:
                self._state, self._since = state, self._clock()

    def log(self, who: str, text: str, kind: str = "chat") -> None:
        """who: "you", "neo" or "system". kind: "chat", "ignored", "alert" or "action"."""
        with self._lock:
            self._log.append({"id": self._next_id, "time": time.strftime("%H:%M:%S", time.localtime(self._clock())),
                              "who": who, "text": text, "kind": kind})
            self._next_id += 1
        if kind == "alert" and self.on_alert is not None:
            try:
                self.on_alert(text)
            except Exception:                                    # a broken listener must never stop NEO from speaking
                pass

    def set_info(self, key: str, value) -> None:
        with self._lock:
            self._info[key] = value

    def snapshot(self, after: int = 0) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "state_seconds": round(self._clock() - self._since, 1),
                "uptime_seconds": round(self._clock() - self.started),
                "log": [entry for entry in self._log if entry["id"] > after],
                "info": dict(self._info),
            }
