"""The phone line: a call that Phone Link has put on this laptop, as audio NEO can hear and speak into.

When a call is on the PC, Windows carries it over the phone's Bluetooth hands-free link, through two endpoints:
  * "Microphone (<phone> Hands-Free HF Audio)": the caller's voice, and only the caller's. Measured 1 Dec on a live call: speech at
    -13 to -30 dBFS, pauses exact digital silence.
  * "Speakers (<phone> Hands-Free HF Audio)": what the caller hears. Phone Link sends the laptop microphone there too; NEO's voice is
    mixed in next to it, and is not played on the laptop speakers.
Windows hides both from ordinary device lists (PortAudio and EnumAudioEndpoints skip them), but they open in shared mode by their
endpoint ID, next to Phone Link, without interrupting the call. They are found by name in the MMDevices registry, because the IDs
change when the phone is paired again. Exclusive (WDM-KS) access is never used: it could take the call audio away from Phone Link.

Between NEO's sentences the line carries a very quiet room tone instead of digital silence. In the 1 Dec tests the caller heard a hiss
that came and went while the laptop sent pure zeros (its microphone's noise gate): most likely the mobile network's "comfort noise",
which fills a silent uplink. Not yet confirmed by a caller comparing the two; `call_room_tone_db = None` in the settings sends silence.

Reads: the MMDevices registry (endpoint names and states). Records: nothing; caller audio is held in memory only until it is
transcribed. Needs the soundcard package (WASAPI by endpoint ID).
"""

from __future__ import annotations

import itertools
import math
import queue
import re
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

import numpy as np

LINE_RATE = 16000                 # the hands-free link runs at 16 kHz (wideband); everything on the line is mono at this rate
FRAME = 480                       # 30 ms: the frame size of neo/voice/vad.py
CHUNK = 320                       # 20 ms: what the sender hands to the line at a time
SEND_BUFFER = 3200                # 200 ms of output buffer: enough to ride out a busy moment without a gap the caller would hear
FRAMES_KEPT = 1000                # 30 s of caller audio waiting to be read, at most; older frames are dropped
FLOW_WAIT_S = 2.0                 # on opening, the call's output must start taking audio within this time, or there is no call
STALL_S = 1.5                     # the output took nothing for this long: the call has ended (the caller hung up)
NO_CALL = ("There's no call on the laptop right now. Answer it in Phone Link first, so it shows as a call on the PC, then ask me "
           "again.")
HF_MARK = "hands-free hf audio"   # the phone's call endpoints; a Bluetooth headset's are named "Hands-Free" without "HF Audio"
MMDEVICES = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio"
_NAME_KEYS = ("{b3f8fa53-0004-438e-9003-51a46e139bfc},6",     # the device's own name: "Asha's Phone Hands-Free HF Audio"
              "{a45c254e-df1c-4efd-8020-67d146a850e0},2")     # the endpoint's short name, as a fallback
_ID_PREFIX = {"Capture": "{0.0.1.00000000}.", "Render": "{0.0.0.00000000}."}


class LineError(RuntimeError):
    """The phone line could not be opened or stopped working."""


@dataclass(frozen=True)
class Endpoint:
    flow: str       # "capture" or "render"
    id: str         # the WASAPI endpoint ID
    name: str
    active: bool


@dataclass(frozen=True)
class CallEndpoints:
    phone: str      # "Asha's Phone"
    capture: str    # the caller's voice
    render: str     # what the caller hears


def registry_endpoints() -> list[Endpoint]:
    """Every audio endpoint Windows knows, hidden ones included. Empty off Windows."""
    if sys.platform != "win32":
        return []
    import winreg

    found = []
    for flow in ("Capture", "Render"):
        try:
            root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{MMDEVICES}\\{flow}")
        except OSError:
            continue
        with root:
            for index in itertools.count():
                try:
                    guid = winreg.EnumKey(root, index)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root, guid) as key:
                        state = winreg.QueryValueEx(key, "DeviceState")[0]
                    with winreg.OpenKey(root, guid + r"\Properties") as props:
                        name = _first_value(props, _NAME_KEYS)
                except OSError:
                    continue
                found.append(Endpoint(flow.lower(), _ID_PREFIX[flow] + guid, name, state == 1))
    return found


def _first_value(key, names) -> str:
    import winreg

    for name in names:
        try:
            value = winreg.QueryValueEx(key, name)[0]
        except OSError:
            continue
        if isinstance(value, str) and value:
            return value
    return ""


def find_call_endpoints(hint: str = "", endpoints: list[Endpoint] | None = None) -> CallEndpoints | None:
    """The connected phone's call endpoints, both directions, or None. `hint` picks one phone by part of its name.

    Windows keeps them "active" for as long as the phone is connected, not only during a call, so this says a call *can* be on the
    laptop, not that one is."""
    items = registry_endpoints() if endpoints is None else endpoints
    phones: dict[str, dict[str, str]] = {}
    for item in items:
        if not item.active or HF_MARK not in item.name.lower() or (hint and hint.lower() not in item.name.lower()):
            continue
        phones.setdefault(item.name, {})[item.flow] = item.id
    for name, pair in sorted(phones.items()):
        if "capture" in pair and "render" in pair:
            phone = re.sub(r"\s*hands-free hf audio\s*$", "", name, flags=re.I).strip() or name
            return CallEndpoints(phone, pair["capture"], pair["render"])
    return None


def room_tone(db: float = -58.0, seconds: float = 2.0, rate: int = LINE_RATE, seed: int = 7) -> np.ndarray:
    """A soft, even background sound (pink noise, rolled off above 3.4 kHz) at `db` dBFS RMS. Made in the frequency domain, so it
    loops without a seam."""
    count = int(seconds * rate)
    rng = np.random.default_rng(seed)
    freqs = np.fft.rfftfreq(count, 1 / rate)
    shape = 1.0 / np.sqrt(np.maximum(freqs, 60.0))
    shape[freqs > 3400] *= np.exp(-(freqs[freqs > 3400] - 3400) / 600)
    shape[0] = 0.0
    spectrum = (rng.standard_normal(freqs.size) + 1j * rng.standard_normal(freqs.size)) * shape
    tone = np.fft.irfft(spectrum, count)
    tone *= 10 ** (db / 20) / max(float(np.sqrt(np.mean(tone ** 2))), 1e-12)
    return tone.astype(np.float32)


def to_line(samples, rate: int) -> np.ndarray:
    """Mono float32 at the line's 16 kHz, kept inside full scale."""
    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if int(rate) != LINE_RATE and audio.size:
        try:
            from scipy.signal import resample_poly           # filters before thinning, so 24 kHz speech does not alias
            step = math.gcd(int(rate), LINE_RATE)
            audio = resample_poly(audio, LINE_RATE // step, int(rate) // step)
        except ImportError:
            positions = np.arange(0, audio.size, int(rate) / LINE_RATE)
            audio = np.interp(positions, np.arange(audio.size), audio)
    return np.clip(audio, -0.95, 0.95).astype(np.float32)


def _soundcard_streams(endpoints: CallEndpoints):
    """(recorder, player) context managers for the two hidden endpoints, opened in shared mode by ID.

    soundcard's public lookup only searches the visible device list, so its device classes are used directly (tested with
    soundcard 0.4.6)."""
    try:
        import soundcard.mediafoundation as mf
        microphone = mf._Microphone(mf._Device(endpoints.capture))
        speaker = mf._Speaker(mf._Device(endpoints.render))
    except (ImportError, AttributeError) as exc:
        raise LineError("The phone line needs the soundcard package (pip install soundcard).") from exc
    return (microphone.recorder(samplerate=LINE_RATE, channels=1),
            speaker.player(samplerate=LINE_RATE, channels=1, blocksize=SEND_BUFFER))


class PhoneLine:
    """Both directions of one call. `open()` starts a listening thread and a sending thread; `close()` stops both.

    Half duplex: what the caller says while NEO is speaking is dropped, so NEO never answers an echo of itself.
    The output to the caller only takes audio while a call is on the PC (measured 1 Dec: with no call it fills once and stops, while
    the caller's side keeps delivering silence). So `open()` fails with NO_CALL when nothing flows, and a stall later means the
    caller hung up: the line closes with `hung_up` set."""

    def __init__(self, endpoints: CallEndpoints, room_tone_db: float | None = -58.0,
                 opener: Callable[[CallEndpoints], tuple] = _soundcard_streams, tail_s: float = 0.3):
        self.endpoints = endpoints
        self.tone = room_tone(room_tone_db) if room_tone_db is not None else None
        self.opener = opener
        self.tail_s = tail_s                     # listening resumes this long after NEO's last word has left the buffer
        self.latency_s = SEND_BUFFER / LINE_RATE
        self.error = ""
        self.hung_up = False
        self.dropped = 0                         # caller frames dropped while NEO spoke
        self._frames: queue.Queue = queue.Queue(maxsize=FRAMES_KEPT)
        self._outgoing: deque = deque()
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._flowing = threading.Event()
        self._ready = threading.Barrier(3)
        self._deaf_until = 0.0                   # monotonic time until which caller audio is dropped
        self._speaking = False
        self._tone_at = 0
        self._threads: list[threading.Thread] = []

    # ---- life ----------------------------------------------------------------------------------------------------------
    def open(self) -> None:
        """Open both directions and check a call is really there. Opening an open line does nothing."""
        if self._threads:
            return
        recorder, player = self.opener(self.endpoints)
        self._threads = [threading.Thread(target=self._listen, args=(recorder,), name="call-listen", daemon=True),
                         threading.Thread(target=self._send, args=(player,), name="call-send", daemon=True)]
        for thread in self._threads:
            thread.start()
        try:
            self._ready.wait(timeout=5)
        except threading.BrokenBarrierError:
            self.close()
            raise LineError(self.error or "The phone line did not open in time.") from None
        if not self._flowing.wait(FLOW_WAIT_S) and not self.error:
            self.close()
            raise LineError(NO_CALL)
        if self.error:
            self.close()
            raise LineError(self.error)

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            self._outgoing.clear()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=2)

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    # ---- hearing the caller --------------------------------------------------------------------------------------------
    def frame(self, timeout: float = 0.2) -> np.ndarray | None:
        """The next 30 ms of the caller, or None if nothing arrived in time."""
        try:
            return self._frames.get(timeout=timeout)
        except queue.Empty:
            return None

    def discard(self) -> None:
        """Forget what the caller said so far (used after NEO has spoken)."""
        while True:
            try:
                self._frames.get_nowait()
            except queue.Empty:
                return

    def _listen(self, recorder) -> None:
        import warnings

        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")       # soundcard warns about every gap in the stream; the frames are still usable
                with recorder as stream:
                    self._arrive()
                    while not self._closed.is_set():
                        data = np.asarray(stream.record(numframes=FRAME), dtype=np.float32)
                        frame = data[:, 0] if data.ndim > 1 else data
                        if self._speaking or time.monotonic() < self._deaf_until:
                            self.dropped += 1
                            continue
                        if self._frames.full():
                            try:
                                self._frames.get_nowait()
                            except queue.Empty:
                                pass
                        self._frames.put_nowait(frame)
        except Exception as exc:
            self._fail(f"Listening to the call stopped: {exc}")

    # ---- speaking to the caller ----------------------------------------------------------------------------------------
    def play(self, samples, rate: int, control=None) -> None:
        """Send NEO's sentence to the caller and return once it has been heard (or `control.stopped` / close() cut it short).
        The signature is the one KokoroSpeaker uses for its player."""
        audio = to_line(samples, rate)
        if self._closed.is_set() or not audio.size:
            return
        with self._lock:
            self._speaking = True
            for start in range(0, audio.size, CHUNK):
                self._outgoing.append(audio[start:start + CHUNK])
        try:
            while not self._closed.is_set():
                if control is not None and getattr(control, "stopped", False):
                    self.stop_speaking()
                    break
                with self._lock:
                    if not self._outgoing:
                        break
                time.sleep(0.01)
            if not self._closed.is_set():
                time.sleep(self.latency_s)            # the last chunk is still in the output buffer
        finally:
            self._deaf_until = time.monotonic() + self.tail_s
            self._speaking = False
            self.discard()

    def stop_speaking(self) -> None:
        with self._lock:
            self._outgoing.clear()

    def _next_chunk(self) -> np.ndarray:
        with self._lock:
            if self._outgoing:
                return self._outgoing.popleft()
        if self.tone is None:
            return np.zeros(CHUNK, dtype=np.float32)
        start = self._tone_at
        self._tone_at = (start + CHUNK) % self.tone.size
        return np.take(self.tone, range(start, start + CHUNK), mode="wrap")

    def _send(self, player) -> None:
        try:
            with player as stream:
                room = getattr(stream, "_render_available_frames", None)    # soundcard: free space in the output buffer
                started = getattr(stream, "buffersize", SEND_BUFFER) + 4 * CHUNK
                self._arrive()
                written, progress = 0, time.monotonic()
                while not self._closed.is_set():
                    if room is not None and room() < CHUNK:                 # never block in play(): it would wait forever
                        if time.monotonic() - progress > STALL_S:
                            self.hung_up = True
                            self._closed.set()
                            return
                        time.sleep(0.005)
                        continue
                    stream.play(self._next_chunk())
                    written, progress = written + CHUNK, time.monotonic()
                    if written > started:                                    # more than the buffer holds: the call is taking it
                        self._flowing.set()
        except Exception as exc:
            self._fail(f"Speaking to the call stopped: {exc}")

    # ---- errors ----------------------------------------------------------------------------------------------------------
    def _arrive(self) -> None:
        try:
            self._ready.wait(timeout=5)
        except threading.BrokenBarrierError:
            pass

    def _fail(self, message: str) -> None:
        self.error = self.error or message
        self._ready.abort()
        self._closed.set()
