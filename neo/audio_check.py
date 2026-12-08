"""First-run audio check. Run it once:   python -m neo.audio_check

It finds out which speakers you can actually hear, and which microphone picks you up
best, then remembers both in data/settings.json. Windows can have several outputs
(Speakers, Headphones, a Bluetooth headset) and the default is not always the one
you are listening to: this is the quickest way to find out why NEO seems silent.
"""

import time
from typing import Callable

import numpy as np

from neo.config import Settings
from neo.voice.audio_io import SAMPLE_RATE
from neo.voice.devices import input_devices, output_devices
from neo.voice.tts import WindowsSpeaker, looks_unspoken
from neo.voice.vad import frame_rms

TEST_SENTENCE = "Hello, this is NEO. If you can hear me, answer yes."
MIC_GOOD_PEAK = 0.05      # speech peaks above this are comfortably loud
MIC_QUIET_PEAK = 0.01     # below this the microphone is barely hearing you


def verdict_for_mic(peak: float) -> str:
    if peak >= MIC_GOOD_PEAK:
        return "good"
    if peak >= MIC_QUIET_PEAK:
        return "quiet but usable"
    return "very quiet"


def check_speakers(settings: Settings, ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
                   make_speaker: Callable[..., WindowsSpeaker] = WindowsSpeaker,
                   outputs: Callable = output_devices) -> str | None:
    """Try the Windows default output, then every connected output (laptop speakers, a monitor's speakers,
    headphones...). Returns the output to save, "" for the Windows default, or None if nothing was heard."""
    found = outputs()
    say("Audio outputs I can use: " + ", ".join(name for name, _ in found))
    for name, value in [("the Windows default output", "")] + found:
        say(f"\nPlaying a test sentence on {name}...")
        speaker = make_speaker(settings.tts_rate, settings.tts_voice_hint, None, value or None)
        speaker.speak(TEST_SENTENCE)
        if looks_unspoken(TEST_SENTENCE, speaker.last_seconds):
            say(f"  (it finished in {speaker.last_seconds:.1f}s, far too fast to be speech: this output probably does not work)")
        answer = ask("Did you hear it? [y = yes, n = no, q = quit] ").strip().lower()
        if answer.startswith("y"):
            return value
        if answer.startswith("q"):
            return None
    say("\nNo output was heard. Check that the volume is not muted, the headphones or speakers are connected, "
        "and Windows is playing sound to the device you expect (Settings > System > Sound > Output).")
    return None


def check_speed(settings: Settings, device: str, ask: Callable[[str], str] = input,
                say: Callable[[str], None] = print, make_speaker: Callable[..., WindowsSpeaker] = WindowsSpeaker) -> int:
    """Let the user make the voice faster or slower. Returns the speed to save."""
    rate = settings.tts_rate
    while True:
        speaker = make_speaker(rate, settings.tts_voice_hint, None, device or None)
        say(f"\nSpeaking at speed {rate}...")
        speaker.speak("This is how fast I will talk. I can also go faster or slower.")
        answer = ask("Speed OK? [y = yes, f = faster, s = slower] ").strip().lower()
        if answer.startswith("f") and rate < 10:
            rate += 1
        elif answer.startswith("s") and rate > -10:
            rate -= 1
        else:
            return rate


def measure_mic(device, seconds: float = 3.0) -> tuple[float, float]:
    """Record for a few seconds. Returns (loudest peak, average loudness of the loud parts)."""
    import sounddevice as sd

    audio = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=device)
    sd.wait()
    samples = audio[:, 0]
    frames = [frame_rms(samples[i:i + 480]) for i in range(0, len(samples) - 480, 480)]
    loud = [f for f in frames if f > 0.002]
    return float(np.max(np.abs(samples))), float(np.mean(loud)) if loud else 0.0


def check_microphone(settings: Settings, ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
                     measure: Callable = measure_mic, devices: Callable = input_devices):
    """Test the default microphone, and the others if it is too quiet. Returns the device to save
    (None = the Windows default) and the verdict."""
    ask("\nMICROPHONE: press Enter, then keep saying 'testing one two three' for 3 seconds. ")
    peak, _ = measure(None)
    say(f"Default microphone: loudest peak {peak:.3f}  ->  {verdict_for_mic(peak)}")
    if peak >= MIC_GOOD_PEAK:
        return None, "good"

    best, best_peak = None, peak
    for name, value in devices():
        ask(f"\nTrying '{name}'. Press Enter and keep talking for 3 seconds. ")
        other, _ = measure(value)
        say(f"  {name}: peak {other:.3f}  ->  {verdict_for_mic(other)}")
        if other > best_peak * 1.5:
            best, best_peak = value, other
    if best is not None:
        say(f"\nBest microphone: {best} (peak {best_peak:.3f}).")
    if best_peak < MIC_QUIET_PEAK:
        say("Every microphone is very quiet. Raise the input level: Settings > System > Sound > Input > your microphone > Volume, "
            "or use a headset microphone close to your mouth.")
    return best, verdict_for_mic(best_peak)


def main() -> None:
    settings = Settings.load()
    print("NEO audio check. It takes about a minute.\n")
    changes: dict = {}

    choice = check_speakers(settings)
    if choice is not None:
        changes["tts_output_device"] = choice or None
        changes["tts_output_hint"] = None
        changes["audio_checked"] = True
        changes["tts_rate"] = check_speed(settings, choice)
    else:
        print("Speaker settings were not changed.")

    device, verdict = check_microphone(settings)
    if device is not None:
        changes["mic_device"] = device
    print(f"Microphone: {verdict}.")

    if changes:
        path = settings.save_overrides(**changes)
        print(f"\nSaved to {path}:\n  {changes}\nNow run: python -m neo.voice_cli")
    time.sleep(0.1)


if __name__ == "__main__":
    main()
