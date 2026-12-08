"""Meeting notes: transcription only with everyone's consent, a visible indicator, and only the words kept (never the audio).

Before it starts NEO states clearly that it will record and transcribe, and waits for you to say "I confirm" (the highest tier: it is about
other people's privacy too). While it runs, the indicator on the dashboard says RECORDING. It stops on "stop recording", on "stand down",
or after a time limit. The audio is turned into words in small pieces and thrown away; the transcript is saved to data/meetings/.
"""

import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np

MAX_MINUTES = 120
CHUNK_SECONDS = 20
CONSENT_TEXT = ("I'm about to record and transcribe this meeting. Only the words are kept, not the audio. "
                "Everyone present must agree. Say I confirm if they do.")


class MeetingError(Exception):
    """The meeting recording was refused or failed."""


@dataclass
class Transcript:
    title: str
    started: datetime
    lines: list[tuple[float, str]]            # (seconds from the start, words)
    path: Path | None = None

    def text(self) -> str:
        return "\n".join(f"[{int(t // 60):02d}:{int(t % 60):02d}] {words}" for t, words in self.lines)


class MeetingRecorder:
    """`frames()` yields audio blocks (16 kHz float arrays) and `transcribe(audio)` turns a chunk into words. Both are injected."""

    def __init__(self, folder: Path, frames: Callable[[], np.ndarray | None], transcribe: Callable[[np.ndarray], str],
                 indicator: Callable[[bool], None] | None = None, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = datetime.now, audit=None, registry=None, chunk_seconds: float = CHUNK_SECONDS):
        self.folder, self.frames, self.transcribe = Path(folder), frames, transcribe
        self.indicator = indicator or (lambda on: None)
        self.clock, self.now, self.audit, self.registry, self.chunk_seconds = clock, now, audit, registry, chunk_seconds
        self.recording = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.current: Transcript | None = None
        self._consented = False

    def consent(self, confirm: Callable[[str], bool]) -> bool:
        """Ask in the strictest way. Without a clear "I confirm" nothing starts."""
        self._consented = bool(confirm(CONSENT_TEXT))
        if self.audit:
            self.audit.record("meeting_consent", granted=self._consented)
        return self._consented

    def start(self, title: str = "meeting") -> None:
        if self.recording:
            raise MeetingError("I'm already recording")
        if not self._consented:
            raise MeetingError("I need everyone's consent first")
        self._consented = False                              # consent is for this one meeting only
        self._stop.clear()
        self.recording = True
        self.indicator(True)
        self.current = Transcript(title.strip() or "meeting", self.now(), [])
        if self.registry is not None:
            self.registry.add_hook("meeting-recording", self.stop)
        if self.audit:
            self.audit.record("meeting_recording", state="started", title=self.current.title)
        self._thread = threading.Thread(target=self._run, name="meeting", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        began, buffer, buffered = self.clock(), [], 0.0
        try:
            while not self._stop.is_set() and self.clock() - began < MAX_MINUTES * 60:
                block = self.frames()
                if block is None:
                    time.sleep(0.02)
                    continue
                buffer.append(block)
                buffered += len(block) / 16000
                if buffered >= self.chunk_seconds:
                    self._flush(buffer, self.clock() - began - buffered)
                    buffer, buffered = [], 0.0
            if buffer:
                self._flush(buffer, self.clock() - began - buffered)
        finally:
            self.recording = False
            self.indicator(False)

    def _flush(self, buffer: list[np.ndarray], offset: float) -> None:
        try:
            words = self.transcribe(np.concatenate(buffer)).strip()
        except Exception:
            words = ""
        if words:
            self.current.lines.append((max(0.0, offset), words))                 # the audio is dropped as soon as this returns

    def stop(self) -> Transcript | None:
        """Stop recording and save the transcript. Safe to call from "stand down"."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(10)
        self.recording = False
        self.indicator(False)
        if self.registry is not None:
            self.registry.remove_hook("meeting-recording")
        transcript, self.current = self.current, None
        if transcript is None:
            return None
        self.folder.mkdir(parents=True, exist_ok=True)
        name = f"{transcript.started:%Y-%m-%d_%H%M}_{''.join(c for c in transcript.title.lower().replace(' ', '-') if c.isalnum() or c == '-')[:30]}.txt"
        transcript.path = self.folder / name
        transcript.path.write_text(f"{transcript.title} ({transcript.started:%A %d %B %Y, %I:%M %p})\n\n{transcript.text()}\n", encoding="utf-8")
        if self.audit:
            self.audit.record("meeting_recording", state="stopped", lines=len(transcript.lines))
        return transcript
