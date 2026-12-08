"""Text-to-speech: NEO speaks its replies.

Uses the Windows speech engine (SAPI) directly: offline, no downloads, and the call returns only when the
sentence has really been spoken.

Two ways to reach the speakers:
  * the default: SAPI plays on the Windows default output. Fast, but it can only reach what Windows has selected.
  * a chosen device: SAPI draws the sentence into a sound file and NEO plays it on the output you picked. That reaches
    any connected output, such as a monitor's speakers or a Bluetooth headset, which SAPI cannot target itself.
    `python -m neo.audio_check` finds the output you can hear and saves it.

Why not pyttsx3: its reusable engine silently cut every sentence after the first to about a second.

`speaking` is set while NEO talks, so the microphone can ignore NEO's own voice.
"""

import os
import re
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np
from xml.sax.saxutils import escape as xml_escape

from neo.persona import MOODS as MOOD_VOICE

SVS_ASYNC, SVS_PURGE, SVS_XML = 1, 2, 8   # SAPI speak flags: return at once / drop what is queued / text contains tags

# A voice never speaks faster than about 5 words a second. A reply that "finished" in much less
# than that was not spoken, so NEO can warn that the audio output is wrong.
MIN_SECONDS_PER_WORD = 0.12


def looks_unspoken(text: str, seconds: float) -> bool:
    """True if speaking `text` finished too quickly to have been spoken aloud."""
    words = len(text.split())
    return words >= 4 and seconds < words * MIN_SECONDS_PER_WORD


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """A 16-bit WAV file as (float samples, sample rate). Stereo is kept as two columns."""
    with wave.open(str(path), "rb") as wav:
        rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())
    if width != 2:
        raise ValueError("only 16-bit speech files are supported")
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return (samples.reshape(-1, channels) if channels > 1 else samples), rate


class WindowsSpeaker:
    def __init__(self, rate: int = 3, voice_hint: str | None = None, output_hint: str | None = None,
                 device: str | None = None):
        self.rate = max(-10, min(10, int(rate)))
        self.voice_hint = voice_hint
        self.output_hint = output_hint     # a SAPI output name (reaches only what SAPI lists)
        self.device = device               # a sounddevice output such as "Speakers (Realtek(R) Audio), MME" (reaches any output)
        self.speaking = threading.Event()
        self.last_seconds = 0.0
        self.last_text = ""
        self.interrupted = False           # True if the last sentence was cut off by the user talking over it
        self._interrupt = threading.Event()
        self._pause = threading.Event()
        self._voice = None

    @property
    def is_speaking(self) -> bool:
        return self.speaking.is_set()

    def _create_voice(self):
        import comtypes.client  # installed with the speech packages; Windows only

        voice = comtypes.client.CreateObject("SAPI.SpVoice")
        voice.Rate = self.rate
        _choose(voice.GetVoices(), self.voice_hint, lambda item: setattr(voice, "Voice", item))
        if not self.device:
            _choose(voice.GetAudioOutputs(), self.output_hint, lambda item: setattr(voice, "AudioOutput", item))
        return voice

    def warm_up(self) -> None:
        if self._voice is None:
            self._voice = self._create_voice()

    def stop(self) -> None:
        """Cut the voice off right now. Safe to call from another thread (the microphone thread does, to be interrupted)."""
        if self.speaking.is_set():
            self._interrupt.set()
            self._pause.clear()

    @property
    def can_pause(self) -> bool:
        """The default output can hold a sentence mid-word. A chosen output device plays a finished recording, which cannot."""
        return not self.device

    def pause(self) -> None:
        """Hold the sentence where it is ("hold on"). `resume()` carries on from the same word."""
        if self.speaking.is_set():
            self._pause.set()

    def resume(self) -> None:
        self._pause.clear()

    @property
    def paused(self) -> bool:
        return self._pause.is_set()

    def speak(self, text: str, mood: str = "", style=None) -> None:
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return
        self._interrupt.clear()
        self._pause.clear()
        self.interrupted = False
        self.speaking.set()
        started = time.perf_counter()
        markup, flags = self._markup(text, mood, style)
        try:
            for attempt in range(2):
                try:
                    self.warm_up()
                    if self.device:
                        self._speak_on_device(markup, flags)
                    else:
                        self._voice.Speak(markup, flags | SVS_ASYNC)
                        held = False
                        while not self._voice.WaitUntilDone(40):          # wait for the end, but stay interruptible
                            if self._interrupt.is_set():
                                if held:
                                    self._voice.Resume()
                                self._voice.Speak("", SVS_ASYNC | SVS_PURGE)   # purge: stop mid-sentence
                                break
                            if self._pause.is_set() != held:                   # pause and resume happen here, on the voice's own thread
                                held = self._pause.is_set()
                                (self._voice.Pause if held else self._voice.Resume)()
                    break
                except Exception as exc:
                    self._voice = None               # a broken voice is recreated once, then we give up quietly
                    if self.device and isinstance(exc, ValueError):
                        from neo.voice.devices import default_is_cable
                        if default_is_cable("output"):
                            raise RuntimeError("The chosen speaker failed; refusing to send the reply to VB-CABLE.") from exc
                        self.device = None           # the chosen speaker was unplugged: use the Windows default instead
        finally:
            self.interrupted = self._interrupt.is_set()
            self.last_seconds = time.perf_counter() - started
            self.last_text = text
            self.speaking.clear()

    def _markup(self, text: str, mood: str, style=None) -> tuple[str, int]:
        """The text with the mood's and the style's pitch, speed and volume applied (SAPI's own XML tags), and the flags to use."""
        tweak = MOOD_VOICE.get(mood, {})
        rate_shift = tweak.get("rate", 0) + (style.rate if style else 0)
        pitch = max(-10, min(10, tweak.get("pitch", 0) + (style.pitch if style else 0)))
        volume = style.volume if style else 100
        if not tweak and not rate_shift and not pitch and volume == 100:
            return text, 0
        rate = max(-10, min(10, self.rate + rate_shift))
        body = f'<rate absspeed="{rate}"><pitch absmiddle="{pitch}">{xml_escape(text)}</pitch></rate>'
        if volume != 100:
            body = f'<volume level="{max(0, min(100, volume))}">{body}</volume>'
        return body, SVS_XML

    def render(self, text: str, mood: str = "") -> tuple[np.ndarray, int]:
        """The sentence as samples instead of sound, for an output SAPI cannot reach (a phone line)."""
        self.warm_up()
        markup, flags = self._markup(re.sub(r"\s+", " ", text).strip(), mood)
        return self._render(markup, flags)

    def _render(self, markup: str, flags: int) -> tuple[np.ndarray, int]:
        import comtypes.client

        handle, name = tempfile.mkstemp(prefix="neo_speech_", suffix=".wav")
        os.close(handle)
        path = Path(name)
        try:
            stream = comtypes.client.CreateObject("SAPI.SpFileStream")
            stream.Open(str(path), 3)                  # 3 = create a file for writing
            self._voice.AudioOutputStream = stream     # draw the sentence into the file instead of the default speakers
            self._voice.Speak(markup, flags)
            stream.Close()
            return read_wav(path)
        finally:
            path.unlink(missing_ok=True)

    def _speak_on_device(self, markup: str, flags: int) -> None:
        import sounddevice as sd

        samples, rate = self._render(markup, flags)
        sd.play(samples, rate, device=self.device)
        end = time.monotonic() + len(samples) / rate + 0.6
        while time.monotonic() < end:
            if self._interrupt.is_set():
                sd.stop()
                return
            time.sleep(0.03)
        sd.wait()

    def available_voices(self) -> list[str]:
        self.warm_up()
        return _descriptions(self._voice.GetVoices())

    def available_outputs(self) -> list[str]:
        self.warm_up()
        return _descriptions(self._voice.GetAudioOutputs())


def _descriptions(tokens) -> list[str]:
    return [tokens.Item(i).GetDescription() for i in range(tokens.Count)]


def _choose(tokens, hint: str | None, apply) -> None:
    """Pick the first voice or output whose name contains `hint`."""
    if not hint:
        return
    for index in range(tokens.Count):
        item = tokens.Item(index)
        if hint.lower() in item.GetDescription().lower():
            apply(item)
            return


class AudioKeepAlive:
    """Holds a silent stream open on the speakers.

    Laptop sound chips go to sleep between sounds, and waking up costs about 0.9 seconds
    (measured: a 2-word reply took 2.27 s, or 1.39 s with a silent stream open). It also
    clips the first syllable of short replies such as "Yes?". The stream plays silence only.
    """

    def __init__(self, output_hint: str | None = None, device: str | None = None):
        self.output_hint = output_hint
        self.device = device           # an exact sounddevice output, as for WindowsSpeaker
        self._stream = None

    @staticmethod
    def find_device(devices: list[dict], hint: str | None) -> int | None:
        """Index of the first output device whose name contains `hint`. None means "the default"."""
        if not hint:
            return None
        for index, device in enumerate(devices):
            if device["max_output_channels"] > 0 and hint.lower() in device["name"].lower():
                return index
        return None

    def start(self) -> bool:
        try:
            import sounddevice as sd

            device = self.device if self.device else self.find_device(list(sd.query_devices()), self.output_hint)
            info = sd.query_devices(device, "output")
            self._stream = sd.OutputStream(
                device=device, samplerate=info["default_samplerate"], dtype="float32",
                channels=min(2, info["max_output_channels"]), callback=lambda out, frames, t, status: out.fill(0))
            self._stream.start()
            return True
        except Exception:
            self._stream = None       # no usable output: NEO simply works without the keep-alive
            return False

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None


class PrintSpeaker:
    """Used when speech output is turned off: just prints what would have been said."""

    def __init__(self):
        self.speaking = threading.Event()
        self.last_seconds = 0.0
        self.last_text = ""
        self.interrupted = False

    @property
    def is_speaking(self) -> bool:
        return False

    def warm_up(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def speak(self, text: str, mood: str = "") -> None:
        if text.strip():
            print(f"[spoken] {text}")
