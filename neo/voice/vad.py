"""Voice activity detection (VAD): knowing when someone is speaking.

This is the simplest possible version: measure the loudness (RMS energy) of
each short frame of audio and compare it to a threshold. Frames above the
threshold count as speech.

It's deliberately simple so you can understand it. A later upgrade (Silero VAD,
a small neural network) handles background noise much better.

EndpointDetector is a tiny state machine:
    WAITING  -> nothing said yet, keep listening
    SPEAKING -> speech started, keep recording
    DONE     -> speech started and then went quiet long enough: stop
"""

from collections import deque
from dataclasses import dataclass, field
from enum import Enum

import numpy as np


def frame_rms(frame: np.ndarray) -> float:
    """Root-mean-square loudness of one frame. Silence is ~0, speech is much higher."""
    if frame.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(frame, dtype=np.float64))))


def frame_levels(audio: np.ndarray, frame_len: int = 480) -> np.ndarray:
    """Loudness (RMS) of each 30 ms frame of a clip."""
    count = audio.size // frame_len
    if count == 0:
        return np.zeros(0)
    return np.sqrt(np.mean(np.square(audio[: count * frame_len].astype(np.float64).reshape(count, frame_len)), axis=1))


def is_steady_noise(audio: np.ndarray, frame_len: int = 480, min_seconds: float = 2.5,
                    max_variation: float = 0.55, burst_ratio: float = 4.0, sample_rate: int = 16000) -> bool:
    """A fan, an air conditioner or a hum stays at one loudness for seconds. Speech rises and falls with every syllable
    and pause, so its frame-to-frame variation (standard deviation divided by the mean) is much larger.
    Only judges clips of `min_seconds` or more; a shorter clip cannot be told apart this way."""
    if audio.size < min_seconds * sample_rate:
        return False
    levels = frame_levels(audio, frame_len)
    if levels.size and float(np.max(levels)) > burst_ratio * max(float(np.median(levels)), 1e-9):
        return False                            # something clearly louder than the rest stood out: a voice, not a hum
    edge = 15                                   # skip the quiet pre-roll at the start and the trailing edge: they look like pauses
    if levels.size > 4 * edge:
        levels = levels[edge:-edge // 2]
    mean = float(np.mean(levels)) if levels.size else 0.0
    if mean <= 0.0:
        return True
    return float(np.std(levels)) / mean < max_variation


class State(str, Enum):
    WAITING = "waiting"
    SPEAKING = "speaking"
    DONE = "done"


@dataclass
class EndpointDetector:
    threshold: float = 0.01      # RMS above this counts as speech
    frame_ms: int = 30           # length of each audio frame
    silence_ms: int = 800        # quiet time that means "finished talking"
    max_seconds: float = 15.0    # hard limit so we never record forever
    state: State = field(default=State.WAITING, init=False)
    _silent_frames: int = field(default=0, init=False)
    _total_frames: int = field(default=0, init=False)

    @property
    def max_frames(self) -> int:
        return int(self.max_seconds * 1000 / self.frame_ms)

    @property
    def silence_frames(self) -> int:
        return max(1, self.silence_ms // self.frame_ms)

    def feed(self, rms: float) -> State:
        """Feed the loudness of the next frame. Returns the new state."""
        if self.state == State.DONE:
            return self.state
        self._total_frames += 1

        is_speech = rms > self.threshold
        if self.state == State.WAITING:
            if is_speech:
                self.state = State.SPEAKING
                self._silent_frames = 0
        elif self.state == State.SPEAKING:
            self._silent_frames = 0 if is_speech else self._silent_frames + 1
            if self._silent_frames >= self.silence_frames:
                self.state = State.DONE

        if self._total_frames >= self.max_frames:
            self.state = State.DONE  # time limit reached
        return self.state


class Ev(str, Enum):
    """What happened when a frame was fed to the UtteranceSegmenter."""
    NONE = "none"
    START = "start"    # speech began
    PAUSE = "pause"    # a short silence: maybe finished, maybe thinking
    END = "end"        # a long silence, or the time limit: definitely finished


class UtteranceSegmenter:
    """Cuts one spoken sentence out of a continuous stream of audio frames.

    It keeps a short pre-roll, so the first syllable is never lost. After speech
    it reports PAUSE once the quiet lasts `pause_ms` (the assistant can then check
    if the sentence is complete) and END after `end_ms`. If you start speaking again
    after a PAUSE, the pause is forgotten and a later one is reported.
    """

    def __init__(self, threshold: float, frame_ms: int = 30, start_ms: int = 90, pause_ms: int = 700,
                 end_ms: int = 1800, max_seconds: float = 20.0, preroll_ms: int = 450, trail_ms: int = 300,
                 noise_floor: float = 0.0, noise_ratio: float = 4.0):
        self.threshold = threshold
        self.noise = noise_floor                # the room's background level, learned while nobody speaks
        self.noise_ratio = noise_ratio          # speech must be this many times louder than the room
        self.start_frames = max(1, start_ms // frame_ms)
        self.pause_frames = max(1, pause_ms // frame_ms)
        self.end_frames = max(self.pause_frames + 1, end_ms // frame_ms)
        self.max_frames = int(max_seconds * 1000 / frame_ms)
        self.trail_frames = max(1, trail_ms // frame_ms)
        self.state = State.WAITING
        self.last_loud = 0                      # number of frames up to the last loud one
        self._preroll: deque[np.ndarray] = deque(maxlen=max(1, preroll_ms // frame_ms))
        self._frames: list[np.ndarray] = []
        self._loud_run = 0
        self._silent = 0
        self._pause_reported = False

    def feed(self, frame: np.ndarray) -> Ev:
        if self.state == State.DONE:
            return Ev.NONE
        level = frame_rms(frame)
        # The threshold only ever rises with the room: a louder room (a fan switched on, a window opened) is not speech.
        loud = level > max(self.threshold, self.noise_ratio * self.noise)
        if self.state == State.WAITING and not loud:
            self.noise = level if self.noise == 0.0 else 0.97 * self.noise + 0.03 * level

        if self.state == State.WAITING:
            self._preroll.append(frame)
            self._loud_run = self._loud_run + 1 if loud else 0
            if self._loud_run < self.start_frames:     # a single click is not speech
                return Ev.NONE
            self.state = State.SPEAKING
            self._frames = list(self._preroll)
            self.last_loud = len(self._frames)
            self._silent = 0
            self._pause_reported = False
            return Ev.START

        self._frames.append(frame)
        if loud:
            self._silent = 0
            self._pause_reported = False
            self.last_loud = len(self._frames)
        else:
            self._silent += 1

        if len(self._frames) >= self.max_frames or self._silent >= self.end_frames:
            self.state = State.DONE
            return Ev.END
        if self._silent >= self.pause_frames and not self._pause_reported:
            self._pause_reported = True
            return Ev.PAUSE
        return Ev.NONE

    def audio(self) -> np.ndarray:
        """The sentence so far, with the silence after it trimmed to `trail_ms`."""
        if not self._frames:
            return np.zeros(0, dtype=np.float32)
        keep = self.last_loud + self.trail_frames
        return np.concatenate(self._frames[:keep]).astype(np.float32)


def has_speech(samples: np.ndarray, rate: int = 16000, threshold: float = 0.01, frame_ms: int = 30) -> bool:
    """Convenience check for a whole clip: does it contain any speech at all?"""
    frame_len = int(rate * frame_ms / 1000)
    for start in range(0, len(samples) - frame_len + 1, frame_len):
        if frame_rms(samples[start:start + frame_len]) > threshold:
            return True
    return False
