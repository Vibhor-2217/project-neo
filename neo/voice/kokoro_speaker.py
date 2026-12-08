"""V1.2: a natural-sounding voice (Kokoro-82M, int8, through onnxruntime on the CPU: no GPU memory, so Whisper and the model keep it).

* Long answers are split into sentences. While one sentence plays, the next is being made, so NEO starts talking after the first
  sentence is ready (about 0.4 s for a short one) instead of after the whole answer.
* Pause, resume and stop work as with the other voices, so talking over NEO still works.
* If the model cannot be loaded or a sentence cannot be made, the Windows voice says it instead: NEO never goes silent because of it.
* Short fixed phrases ("Yes?", "Standing by...") are kept once made, so they are instant the next time.
"""

import queue
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np

from neo.persona import MOODS
from neo.voice.onecore_speaker import Playback

MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "kokoro"
MODEL_FILE, VOICES_FILE = "kokoro-v1.0.int8.onnx", "voices-v1.0.bin"
CACHE_CHARS, CACHE_SIZE = 60, 64
GAP_S = 0.06                       # a short breath between sentences


def available(model_dir: Path = MODEL_DIR) -> bool:
    try:
        import kokoro_onnx  # noqa: F401
    except Exception:
        return False
    return (Path(model_dir) / MODEL_FILE).is_file() and (Path(model_dir) / VOICES_FILE).is_file()


def speed_for(rate: int) -> float:
    """The Windows rate scale (-10..10) as a Kokoro speed. Rate 2 or 3 (the usual) is a little quicker than normal."""
    return round(max(0.6, min(1.6, 1.0 + 0.04 * rate)), 2)


MAX_WORDS = 11                     # measured 29 Nov: short phrases are made at 0.6x real time, long sentences at 0.95x


def _split_long(part: str, limit: int = MAX_WORDS) -> list[str]:
    """A long sentence in pieces at commas, then before "and/but/which/because...", so each piece is made faster than it plays."""
    if len(part.split()) <= limit:
        return [part]
    pieces = [p.strip() for p in re.split(r"(?<=[,;:\u2014])\s+", part) if p.strip()]
    if len(pieces) == 1:
        pieces = [p.strip() for p in re.split(r"\s+(?=(?:and|but|which|because|while|so|that|who|where|when|after|before|with)\s)", part) if p.strip()]
    out: list[str] = []
    for piece in pieces:
        words = piece.split()
        if len(words) > limit + 4:                      # no natural break: cut into even halves
            half = (len(words) + 1) // 2
            out += [" ".join(words[:half]), " ".join(words[half:])]
        elif out and len(out[-1].split()) + len(words) <= limit:
            out[-1] = out[-1] + " " + piece             # keep tiny fragments together, so it never sounds word by word
        else:
            out.append(piece)
    return out


def chunks(text: str, first_words: int = 7) -> list[str]:
    """Pieces to speak: sentences, with long ones split at natural breaks; the first piece short so the first sound comes soon."""
    parts = [p.strip() for line in text.splitlines() for p in re.split(r"(?<=[^\d\s][.!?;:])\s+", line) if p.strip()]
    if parts and len(parts[0].split()) > first_words and "," in parts[0]:
        head, _, tail = parts[0].partition(",")
        if len(head.split()) >= 3 and tail.strip():
            parts[:1] = [head + ",", tail.strip()]
    return [piece for part in parts for piece in _split_long(part)]


class KokoroSpeaker:
    def __init__(self, rate: int = 3, voice: str = "bm_george", device: str | None = None, model_dir: Path = MODEL_DIR,
                 language: str = "en-gb", fallback=None, player=None, engine=None):
        self.rate = max(-10, min(10, int(rate)))
        self.voice = voice
        self.device = device
        self.model_dir = Path(model_dir)
        self.language = language
        self.fallback = fallback
        self.player = player               # None: one continuous audio stream per answer (see _stream_play)
        self._engine = engine
        self._engine_lock = threading.Lock()
        self._cache: OrderedDict = OrderedDict()
        self.speaking = threading.Event()
        self._stop = threading.Event()
        self._pause = threading.Event()
        self.last_seconds = 0.0
        self.last_text = ""
        self.interrupted = False
        self.failures = 0
        self.first_sound_s = 0.0             # how long the last answer took to start sounding
        self._said = 0                       # sentences already handed to the sound card

    can_pause = True

    @property
    def is_speaking(self) -> bool:
        return self.speaking.is_set()

    @property
    def paused(self) -> bool:
        return self._pause.is_set()

    # ---- the model --------------------------------------------------------------------------------------------
    def _load(self):
        with self._engine_lock:
            if self._engine is None:
                import onnxruntime as ort
                from kokoro_onnx import Kokoro
                options = ort.SessionOptions()
                options.intra_op_num_threads = 8          # measured: 0.46 x real time, the same as all 16 and as the full-size model
                session = ort.InferenceSession(str(self.model_dir / MODEL_FILE), options, providers=["CPUExecutionProvider"])
                self._engine = Kokoro.from_session(session, str(self.model_dir / VOICES_FILE))
            return self._engine

    def _make(self, text: str, speed: float) -> tuple[np.ndarray, int]:
        key = (text, self.voice, speed)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        engine = self._load()
        with self._engine_lock:                          # one sentence at a time through the model
            samples, rate = engine.create(text, voice=self.voice, speed=speed, lang=self.language)
        result = (np.asarray(samples, dtype=np.float32), int(rate))
        if len(text) <= CACHE_CHARS:
            self._cache[key] = result
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return result

    def warm_up(self) -> None:
        self._make("Okay.", speed_for(self.rate))

    def reset(self) -> None:
        """After "I can't hear you": stop anything held, and build the model again on the next sentence."""
        self.stop()
        self._pause.clear()
        with self._engine_lock:
            self._engine = None

    def available_voices(self) -> list[str]:
        try:
            return list(self._load().get_voices())
        except Exception:
            return []

    def available_outputs(self) -> list[str]:
        return []

    # ---- control ---------------------------------------------------------------------------------------------
    def stop(self) -> None:
        if self.speaking.is_set():
            self._stop.set()
            self._pause.clear()
        if self.fallback is not None and getattr(self.fallback, "is_speaking", False):
            self.fallback.stop()

    def pause(self) -> None:
        if self.speaking.is_set():
            self._pause.set()

    def resume(self) -> None:
        self._pause.clear()

    # ---- speaking --------------------------------------------------------------------------------------------
    def speak(self, text: str, mood: str = "", style=None) -> None:
        parts = chunks(text)
        if not parts:
            return
        self._stop.clear()
        self._pause.clear()
        self.interrupted = False
        self.speaking.set()
        started = time.perf_counter()
        tweak = MOODS.get(mood, {})
        speed = speed_for(self.rate + tweak.get("rate", 0) + (style.rate if style else 0))
        volume = (style.volume if style else 100) / 100.0
        made: queue.Queue = queue.Queue(maxsize=2)
        said_upto = [0]

        def produce():
            for index, part in enumerate(parts):
                if self._stop.is_set():
                    break
                try:
                    made.put((index, self._make(part, speed)))
                except Exception:
                    made.put((index, None))
                    return
            made.put(None)

        threading.Thread(target=produce, name="kokoro", daemon=True).start()
        if self.player is None:
            try:
                self._stream_play(made, parts, mood, volume, started)
            except Exception:
                self.failures += 1
                self._say_with_fallback(" ".join(parts[self._said:]), mood)
            finally:
                self.interrupted = self._stop.is_set()
                self.last_seconds = time.perf_counter() - started
                self.last_text = " ".join(parts)
                self.speaking.clear()
            return
        try:
            first = True
            while not self._stop.is_set():
                item = made.get(timeout=30)
                if item is None:
                    break
                index, sound = item
                if sound is None:                       # the model failed: the Windows voice says the rest
                    self.failures += 1
                    self._say_with_fallback(" ".join(parts[index:]), mood)
                    break
                while self._pause.is_set() and not self._stop.is_set():
                    time.sleep(0.05)
                samples, rate = sound
                if volume < 1.0:
                    samples = samples * volume
                if first:
                    self.first_sound_s, first = time.perf_counter() - started, False
                if index:
                    samples = np.concatenate([np.zeros(int(GAP_S * rate), np.float32), samples])
                self.player(samples, rate, Playback(self._stop, self._pause))
                said_upto[0] = index + 1
        except Exception:
            self.failures += 1
            self._say_with_fallback(" ".join(parts[said_upto[0]:]), mood)
        finally:
            self.interrupted = self._stop.is_set()
            self.last_seconds = time.perf_counter() - started
            self.last_text = " ".join(parts)
            self.speaking.clear()

    def _stream_play(self, made: queue.Queue, parts: list[str], mood: str, volume: float, started: float) -> None:
        """One output stream for the whole answer, opened while the first sentence is still being made (opening a stream costs
        about 1.5 s on this laptop, which was paid for every sentence before). Sentences are added to it as they are ready."""
        import sounddevice as sd

        rate = 24000
        pending: list[np.ndarray] = []
        lock = threading.Lock()
        finished, done = threading.Event(), threading.Event()
        self._said = 0

        def callback(out, frames, time_info, status):
            out.fill(0)
            if self._stop.is_set():
                raise sd.CallbackStop
            if self._pause.is_set():
                return
            filled = 0
            with lock:
                while filled < frames and pending:
                    chunk = pending[0]
                    take = min(frames - filled, len(chunk))
                    out[filled:filled + take, 0] = chunk[:take]
                    filled += take
                    if take == len(chunk):
                        pending.pop(0)
                    else:
                        pending[0] = chunk[take:]
                empty = not pending
            if empty and finished.is_set():
                raise sd.CallbackStop

        stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32", device=self.device, callback=callback,
                                 finished_callback=done.set, blocksize=1024)
        with stream:
            first = True
            while not self._stop.is_set():
                item = made.get(timeout=30)
                if item is None:
                    break
                index, sound = item
                if sound is None:                                  # the model failed: the Windows voice says the rest
                    self.failures += 1
                    finished.set()
                    done.wait(30)
                    self._say_with_fallback(" ".join(parts[index:]), mood)
                    return
                samples, sample_rate = sound
                if sample_rate != rate:
                    samples = np.interp(np.arange(0, len(samples), sample_rate / rate), np.arange(len(samples)), samples)
                samples = samples.astype(np.float32) * volume
                if index:
                    samples = np.concatenate([np.zeros(int(GAP_S * rate), np.float32), samples])
                with lock:
                    pending.append(samples)
                if first:
                    self.first_sound_s, first = time.perf_counter() - started, False
                self._said = index + 1
            finished.set()
            while not done.wait(0.1):
                if self._stop.is_set():
                    break

    def _say_with_fallback(self, text: str, mood: str) -> None:
        if self.fallback is None or not text or self._stop.is_set():
            return
        try:
            self.fallback.speak(text, mood) if mood else self.fallback.speak(text)
        except Exception:
            pass
