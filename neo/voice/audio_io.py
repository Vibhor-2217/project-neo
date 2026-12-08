"""Microphone input. Listens continuously and cuts out one spoken sentence at a time.

A `FrameSource` hands out small blocks of audio (30 ms each). The real one reads the
microphone; tests use a canned list. The Recorder feeds the blocks to an
UtteranceSegmenter and stops when you have finished speaking.
"""

import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Protocol

import numpy as np

from neo.voice.vad import Ev, State, UtteranceSegmenter, frame_levels, frame_rms, is_steady_noise

SAMPLE_RATE = 16000  # speech models expect 16 kHz mono audio
FRAME_MS = 30


@dataclass
class Utterance:
    audio: np.ndarray
    last_loud: int  # frames up to the last loud one: identifies "the same speech" between checks
    steady: bool = False  # the level never varied, like a fan: probably not speech unless the recogniser is sure


class FrameSource(Protocol):
    def read(self, timeout: float) -> np.ndarray | None: ...
    def drain(self) -> None: ...


class MicSource:
    """Reads the microphone in the background. The audio callback only queues frames,
    so a slow transcription never makes the microphone drop audio."""

    def __init__(self, device: int | None = None, frame_ms: int = FRAME_MS, sample_rate: int = SAMPLE_RATE):
        self.device = device
        self.frame_len = sample_rate * frame_ms // 1000
        self.sample_rate = sample_rate
        self._frames: queue.Queue[np.ndarray] = queue.Queue(maxsize=600)  # about 18 seconds
        self._stream = None

    def start(self) -> None:
        import sounddevice as sd  # imported here so the rest of NEO works without a mic

        self._stream = sd.InputStream(samplerate=self.sample_rate, channels=1, dtype="float32",
                                      blocksize=self.frame_len, device=self.device, callback=self._on_audio)
        self._stream.start()

    def _on_audio(self, indata, frames, time_info, status) -> None:
        try:
            self._frames.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass  # nobody is listening right now: drop the audio

    def read(self, timeout: float) -> np.ndarray | None:
        try:
            return self._frames.get(timeout=timeout)
        except queue.Empty:
            return None

    def drain(self) -> None:
        while True:
            try:
                self._frames.get_nowait()
            except queue.Empty:
                return

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class ListSource:
    """Plays back a fixed list of frames. Used by tests. Raises EOFError when it runs out."""

    def __init__(self, frames: list[np.ndarray]):
        self._frames = list(frames)

    def read(self, timeout: float) -> np.ndarray | None:
        if not self._frames:
            raise EOFError
        return self._frames.pop(0)

    def drain(self) -> None:
        pass


class Recorder:
    def __init__(self, source: FrameSource, threshold: float, frame_ms: int = FRAME_MS,
                 pause_ms: int = 700, end_ms: int = 1800, max_seconds: float = 20.0):
        self.source = source
        self.noise_floor = 0.0                       # learned from the room while listening
        self.settings = dict(threshold=threshold, frame_ms=frame_ms, pause_ms=pause_ms,
                             end_ms=end_ms, max_seconds=max_seconds)

    def listen(self, on_pause: Callable[[Utterance], bool] | None = None, idle_timeout: float | None = None,
               stop: threading.Event | None = None, preroll: list[np.ndarray] | None = None) -> Utterance | None:
        """Wait for one spoken sentence and return it, or None if nobody spoke.

        `on_pause` is called after a short silence with the speech so far. It should
        return True if the sentence looks finished, so listening can end early instead
        of waiting for the full silence. That is what makes replies faster.

        `preroll` is audio that was already recorded when the user interrupted NEO: it starts the
        sentence, and nothing is thrown away, so the first words are not lost.
        """
        segmenter = UtteranceSegmenter(noise_floor=self.noise_floor, **self.settings)
        if preroll:
            for frame in preroll:
                segmenter.feed(frame)
        else:
            self.source.drain()                  # forget anything heard while NEO was speaking
        started = time.monotonic()
        while True:
            if stop is not None and stop.is_set():
                return None
            if idle_timeout and segmenter.state == State.WAITING and time.monotonic() - started > idle_timeout:
                return None                          # nobody started speaking in time (a live microphone never sends "nothing")
            try:
                frame = self.source.read(0.2)
            except EOFError:
                break
            if frame is None:
                continue
            event = segmenter.feed(frame)
            if event == Ev.PAUSE and on_pause is not None:
                if on_pause(Utterance(segmenter.audio(), segmenter.last_loud)):
                    break
            elif event == Ev.END:
                break
        self.noise_floor = segmenter.noise          # remember the room's level for the next sentence
        if segmenter.state == State.WAITING:
            return None
        audio = segmenter.audio()
        if is_steady_noise(audio):
            # A fan or a hum, not a person: raise the floor above it so it stops triggering, and ignore it.
            # But a person talking over a fan sounds the same to the level check, so the sentence is still passed on, marked, and
            # the assistant keeps it only if the recogniser is clearly sure it is speech.
            self.noise_floor = max(self.noise_floor, float(np.median(frame_levels(audio))))
            return Utterance(audio, segmenter.last_loud, steady=True)
        return Utterance(audio, segmenter.last_loud)


def calibrate_threshold(device: int | None = None, seconds: float = 1.0, floor: float = 0.002) -> float:
    """Measure the room's background noise and pick a speech threshold just above it.

    Ask the user to stay quiet for a second. Speech is much louder than the room,
    so a threshold of several times the background level separates them well.
    """
    import sounddevice as sd

    noise = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1,
                   dtype="float32", device=device)
    sd.wait()
    return threshold_from_noise(noise[:, 0], floor)


def threshold_from_noise(noise: np.ndarray, floor: float = 0.002, ratio: float = 6.0) -> float:
    """The speech threshold for a room, from a recording of the room.

    The median 30 ms frame is used, not the average of the whole second: one cough, clap or door during
    the measurement used to set the threshold 20 times too high (0.04) and left NEO deaf to normal speech."""
    levels = frame_levels(noise)
    background = float(np.median(levels)) if levels.size else frame_rms(noise)
    return max(floor, background * ratio)


def load_wav_16k(path: str) -> np.ndarray:
    """Load a WAV file as float32 mono at 16 kHz, for testing without a microphone.

    Uses only the standard library. Resampling is simple linear interpolation,
    which is fine for tests.
    """
    import wave

    with wave.open(path, "rb") as wav:
        rate = wav.getframerate()
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())

    if width != 2:
        raise ValueError("only 16-bit WAV files are supported")
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if rate != SAMPLE_RATE:
        target_len = int(len(samples) * SAMPLE_RATE / rate)
        samples = np.interp(np.linspace(0, len(samples) - 1, target_len),
                            np.arange(len(samples)), samples).astype(np.float32)
    return samples
