"""Proactive health alerts: NEO speaks up when something needs attention.

Every minute it looks at the machine. A problem is announced once, not every minute:
it is repeated only after a cool-down, and forgotten when it goes away (so unplugging the
charger again later raises a fresh alert).
"""

import time
from typing import Callable

from neo.system_info import Status, collect_status


class HealthMonitor:
    def __init__(self, collect: Callable[[], Status] = collect_status, interval_s: float = 60.0,
                 cooldown_s: float = 900.0, clock: Callable[[], float] = time.monotonic):
        self.collect = collect
        self.interval_s = interval_s
        self.cooldown_s = cooldown_s
        self.clock = clock
        self.last_status: Status | None = None
        self._next_check = 0.0
        self._announced: dict[str, float] = {}

    def due(self) -> bool:
        return self.clock() >= self._next_check

    @staticmethod
    def _key(issue: str) -> str:
        """"battery is low at 19 percent" and "...at 18 percent" are the same problem."""
        return " ".join(word for word in issue.split() if not any(c.isdigit() for c in word))

    def check(self) -> list[str]:
        """Look now. Returns the warnings that are new (or whose cool-down has ended)."""
        now = self.clock()
        self._next_check = now + self.interval_s
        self.last_status = self.collect()
        current = {self._key(issue): issue for issue in self.last_status.issues}
        for key in list(self._announced):
            if key not in current:
                del self._announced[key]                      # it went away: warn again if it comes back
        fresh = []
        for key, issue in current.items():
            if key not in self._announced or now - self._announced[key] >= self.cooldown_s:
                self._announced[key] = now
                fresh.append(issue)
        return fresh
