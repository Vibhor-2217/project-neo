"""A speaker that uses Windows' newer voices (Heera and Ravi for Indian English) and plays them itself.

It has the same interface as `WindowsSpeaker` (speak, stop, pause, resume, last_seconds ...), so NEO does not care which one it
has. Because it owns the playback it can pause and resume mid-sentence, and it can play on any output device.
"""

import threading
import time

import numpy as np

from neo.persona import MOODS
from neo.voice import onecore


def _speed_for(sapi_rate: int) -> float:
    """SAPI's -10..10 speed scale as a speaking-rate multiplier (0.5x to 2x; 0 is normal)."""
    return float(2 ** (max(-10, min(10, sapi_rate)) / 10))


class Playback:
    """What a player reads while it plays: should it stop, is it paused."""

    def __init__(self, stop: threading.Event, pause: threading.Event):
        self._stop, self._pause = stop, pause

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    @property
    def paused(self) -> bool:
        return self._pause.is_set()


def play_with_sounddevice(samples: np.ndarray, rate: int, control: Playback, device=None) -> None:
    import sounddevice as sd

    position = [0]
    done = threading.Event()
    data = samples.astype(np.float32)

    def callback(out, frames, time_info, status):
        if control.stopped:
            out.fill(0)
            raise sd.CallbackStop
        if control.paused:
            out.fill(0)
            return
        chunk = data[position[0]:position[0] + frames]
        out[:len(chunk), 0] = chunk
        out[len(chunk):, 0] = 0
        position[0] += frames
        if position[0] >= len(data):
            raise sd.CallbackStop

    stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32", device=device, callback=callback,
                             finished_callback=done.set)
    with stream:
        done.wait(len(data) / rate + 30)


class OneCoreSpeaker:
    def __init__(self, rate: int = 0, voice_hint: str | None = None, device: str | None = None, language: str | None = None,
                 player=None):
        self.rate = max(-10, min(10, int(rate)))
        self.voice_hint = voice_hint
        self.device = device
        self.language = language
        self.player = player or (lambda samples, sr, control: play_with_sounddevice(samples, sr, control, self.device))
        self.speaking = threading.Event()
        self.last_seconds = 0.0
        self.last_text = ""
        self.interrupted = False
        self._stop = threading.Event()
        self._pause = threading.Event()

    @property
    def is_speaking(self) -> bool:
        return self.speaking.is_set()

    @property
    def paused(self) -> bool:
        return self._pause.is_set()

    can_pause = True

    def warm_up(self) -> None:
        onecore.synthesize("ok", self.voice_hint, self.language)

    def available_voices(self) -> list[str]:
        return [f"{name} ({lang})" for name, lang in onecore.voices()]

    def available_outputs(self) -> list[str]:
        return []

    def stop(self) -> None:
        if self.speaking.is_set():
            self._stop.set()
            self._pause.clear()

    def pause(self) -> None:
        if self.speaking.is_set():
            self._pause.set()

    def resume(self) -> None:
        self._pause.clear()

    def speak(self, text: str, mood: str = "", style=None) -> None:
        text = " ".join(text.split())
        if not text:
            return
        self._stop.clear()
        self._pause.clear()
        self.interrupted = False
        self.speaking.set()
        started = time.perf_counter()
        try:
            tweak = MOODS.get(mood, {})
            rate = self.rate + tweak.get("rate", 0) + (style.rate if style else 0)
            pitch = 1.0 + 0.05 * (tweak.get("pitch", 0) + (style.pitch if style else 0))
            volume = (style.volume if style else 100) / 100.0
            samples, sample_rate = onecore.synthesize(text, self.voice_hint, self.language, _speed_for(rate), max(0.0, min(2.0, pitch)))
            if volume < 1.0:
                samples = samples * volume
            if not self._stop.is_set():
                self.player(samples, sample_rate, Playback(self._stop, self._pause))
        except Exception:
            pass                                        # a broken output must not crash NEO: it just stays quiet
        finally:
            self.interrupted = self._stop.is_set()
            self.last_seconds = time.perf_counter() - started
            self.last_text = text
            self.speaking.clear()
