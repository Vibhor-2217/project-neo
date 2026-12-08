"""Short beeps that tell you what NEO is doing without a word.

A tone when NEO starts listening means you can speak now. Instant audible feedback
makes a voice assistant feel faster than it is. Windows only (uses winsound).
"""

import sys


class Earcons:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled and sys.platform == "win32"

    def _beep(self, frequency: int, milliseconds: int) -> None:
        if not self.enabled:
            return
        try:
            import winsound
            winsound.Beep(frequency, milliseconds)
        except Exception:
            self.enabled = False  # no usable sound device: stay silent from now on

    def listening(self) -> None:
        self._beep(880, 70)

    def problem(self) -> None:
        self._beep(220, 200)

    def timer(self) -> None:
        for _ in range(3):
            self._beep(1000, 150)
