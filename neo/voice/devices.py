"""Finding the microphone and speakers that really work.

Windows keeps a long list of audio devices (yours has dozens of Bluetooth headsets) and picks a "default" that
is often wrong for a laptop: the default can be the headset jack with nothing plugged into it. On this
laptop that meant NEO listened to a dead input and spoke to the headphone jack. So NEO checks:
a microphone that records pure digital silence is not working, and another one is used instead.
"""

import time

import numpy as np

SAMPLE_RATE = 16000
# Even a quiet room gives a real microphone a noise floor (peaks of 0.0005 or more). Below this it is not delivering sound.
DEAD_PEAK = 0.0003


def is_vb_cable(name: str) -> bool:
    return "vb-audio" in name.lower() and name.lower().startswith(("cable input", "cable output", "cable in "))


def default_is_cable(kind: str) -> bool:
    import sounddevice as sd

    return is_vb_cable(sd.query_devices(kind=kind)["name"])


def _mme_devices(kind: str) -> list[dict]:
    import sounddevice as sd

    apis = sd.query_hostapis()
    channels = "max_input_channels" if kind == "input" else "max_output_channels"
    return [d for d in sd.query_devices()
            if d[channels] > 0 and apis[d["hostapi"]]["name"] == "MME" and "sound mapper" not in d["name"].lower()]


def input_devices() -> list[tuple[str, str]]:
    """(display name, value to use) for each microphone Windows lists."""
    return [(d["name"], f"{d['name']}, MME") for d in _mme_devices("input")]


def output_devices() -> list[tuple[str, str]]:
    """(display name, value to use) for each speaker, headphone and monitor output that is currently connected."""
    return [(d["name"], f"{d['name']}, MME") for d in _mme_devices("output")]


def resolve_saved(value, devices, label: str):
    """A saved device that is no longer plugged in (the monitor was disconnected, the headset is off) falls back to the
    Windows default instead of leaving NEO silent or crashing. Returns (device to use, a sentence for the user or None)."""
    if value is None or isinstance(value, int) or value in {v for _, v in devices()}:
        return value, None
    name = str(value).rsplit(", ", 1)[0]
    return None, (f"The {label} you chose ('{name}') is not connected, so I am using the Windows default. "
                  "Run python -m neo.audio_check to choose again.")


def measure_peak(device, seconds: float = 1.0) -> float:
    """The loudest sample from a microphone over a short recording. 0.0 if it cannot be opened."""
    import sounddevice as sd

    frames: list[np.ndarray] = []
    try:
        with sd.InputStream(device=device, samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                            callback=lambda indata, n, t, s: frames.append(indata[:, 0].copy())):
            time.sleep(seconds)
    except Exception:
        return 0.0
    return float(np.max(np.abs(np.concatenate(frames)))) if frames else 0.0


def pick_live_microphone(current, measure=measure_peak, devices=input_devices):
    """Keep the chosen microphone if it records any sound, otherwise switch to one that does.

    Returns (device to use, a sentence to show the user or None).
    """
    current_peak = measure(current)
    if current_peak > 0.0:
        # It opened and recorded samples. A quiet room's noise floor sits near DEAD_PEAK, so a peak-based cut-off
        # switched the user's working array to the headset at random. Only a mic that cannot be opened is replaced.
        return current, None
    best, best_name, best_peak = current, None, current_peak
    for name, value in devices():
        if value == current or is_vb_cable(name):
            continue
        peak = measure(value)
        if peak > best_peak:
            best, best_name, best_peak = value, name, peak
    # A silent room gives every microphone tiny peaks, so only switch when another one is clearly stronger.
    if best_name is not None and best_peak >= DEAD_PEAK and best_peak >= current_peak * 2:
        return best, (f"The microphone Windows chose records no sound at all (it is probably the headset jack), "
                      f"so I am listening with '{best_name}' instead.")
    return current, ("No microphone is recording any sound. Check the microphone mute key (many laptops have one) "
                     "and run: python -m neo.audio_check")
