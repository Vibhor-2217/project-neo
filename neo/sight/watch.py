"""Watching the screen for a change, or for some text to appear, for a limited time.

Nothing is stored: each look at the screen is compared and thrown away. Watching registers with the kill switch ("stand down"
stops it), is limited to a few minutes, and looks no more than once a second.
"""

import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from neo.core.tasks import Cancelled, JobControl
from neo.sight.compare import compare

MAX_WATCH_S = 600.0
MIN_INTERVAL_S = 1.0


def capture_screen_array() -> np.ndarray:
    """The screen as a BGR picture. The capture file exists for a moment and is always deleted."""
    import os
    import tempfile
    from pathlib import Path

    import cv2

    from neo.vision import capture_screen

    handle, name = tempfile.mkstemp(prefix="neo_watch_", suffix=".png")
    os.close(handle)
    path = Path(name)
    try:
        capture_screen(path, 640)
        image = cv2.imread(str(path))
        if image is None:
            raise WatchError("I could not capture the screen")
        return image
    finally:
        path.unlink(missing_ok=True)


class WatchError(Exception):
    """The watch was refused or ended without an answer."""


@dataclass
class WatchResult:
    happened: bool
    seconds: float
    detail: str = ""


class ScreenWatcher:
    """`capture()` returns the screen as a BGR array; `read_text()` returns the text on screen (OCR). Both are injected."""

    def __init__(self, capture: Callable[[], np.ndarray], read_text: Callable[[], str] | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep, registry=None):
        self.capture, self.read_text, self.clock, self.sleep, self.registry = capture, read_text, clock, sleep, registry

    def _limits(self, seconds: float, interval: float) -> tuple[float, float]:
        return max(1.0, min(float(seconds), MAX_WATCH_S)), max(MIN_INTERVAL_S, float(interval))

    def _loop(self, seconds: float, interval: float, check: Callable[[], str | None], control: JobControl | None) -> WatchResult:
        seconds, interval = self._limits(seconds, interval)
        control = control or JobControl()
        started = self.clock()
        if self.registry is not None:
            self.registry.register("screen-watch", control)
        try:
            while self.clock() - started < seconds:
                try:
                    control.checkpoint()
                except Cancelled:
                    return WatchResult(False, self.clock() - started, "stopped")
                found = check()
                if found:
                    return WatchResult(True, self.clock() - started, found)
                self.sleep(interval)
            return WatchResult(False, self.clock() - started, "nothing happened in time")
        finally:
            if self.registry is not None:
                self.registry.unregister("screen-watch")

    def wait_for_change(self, seconds: float = 60, interval: float = 1.0, sensitivity: float = 0.04, control: JobControl | None = None) -> WatchResult:
        """Return when about `sensitivity` of the screen has changed from how it looked when the watch began."""
        baseline = self.capture()

        def check():
            diff = compare(baseline, self.capture())
            return f"The screen changed ({diff.sentence()})" if diff.changed_fraction >= sensitivity else None

        return self._loop(seconds, interval, check, control)

    def wait_for_text(self, text: str, seconds: float = 60, interval: float = 2.0, control: JobControl | None = None) -> WatchResult:
        if self.read_text is None:
            raise WatchError("reading the screen is not available")
        wanted = text.lower().strip()
        if not wanted:
            raise WatchError("what text should I wait for?")

        def check():
            return f"'{text}' appeared on the screen" if wanted in self.read_text().lower() else None

        return self._loop(seconds, interval, check, control)
