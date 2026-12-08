"""Teach NEO a voice, from a terminal:   python -m neo.voice_enroll NAME [--owner] [--address boss] [--passphrase "blue falcon"]

You read a few different sentences aloud; NEO keeps only a voice fingerprint (never the recordings). Enrolling is done here, at the
keyboard, and not by voice, so nobody can add themselves as the owner by speaking.
"""

import argparse
import getpass
import sys

import numpy as np

from neo.config import Settings
from neo.voice.speakers import MIN_ENROLL, EnrollmentError, SpeakerProfiles

SENTENCES = [
    "Open the first folder on my desktop.",
    "What time is it, and what is the weather like today?",
    "Set a timer for ten minutes and remind me to stretch.",
    "Read my notes and tell me what I did yesterday.",
    "The quick brown fox jumps over the lazy dog.",
]


def record_from_microphone(seconds: float = 5.0) -> np.ndarray:
    import sounddevice as sd

    audio = sd.rec(int(seconds * 16000), samplerate=16000, channels=1, dtype="float32")
    sd.wait()
    return audio[:, 0]


def run(argv: list[str], settings: Settings, record=record_from_microphone, ask=input, secret=getpass.getpass, out=print) -> int:
    parser = argparse.ArgumentParser(prog="python -m neo.voice_enroll")
    parser.add_argument("name")
    parser.add_argument("--owner", action="store_true", help="this person may approve the highest-risk actions")
    parser.add_argument("--address", default="", help="how NEO should address them")
    parser.add_argument("--passphrase", action="store_true", help="also set a spoken passphrase (asked for privately)")
    parser.add_argument("--remove", action="store_true", help="forget this voice")
    args = parser.parse_args(argv)
    profiles = SpeakerProfiles(settings.data_dir / "voices.json")
    if args.remove:
        out("Removed." if profiles.remove(args.name) else "I don't know that voice.")
        return 0
    recordings = []
    for number, sentence in enumerate(SENTENCES[:max(MIN_ENROLL + 1, 4)], 1):
        ask(f"\nRecording {number}: press Enter, then read aloud:\n  {sentence}\n")
        recordings.append(record())
    try:
        profile = profiles.enroll(args.name, recordings, address=args.address, owner=args.owner)
    except EnrollmentError as exc:
        out(f"Enrolment failed: {exc}. Try again in a quieter place, closer to the microphone.")
        return 1
    if args.passphrase:
        phrase = secret("Choose a passphrase of two or more words (typed privately, stored only as a salted hash): ")
        try:
            profiles.set_passphrase(args.name, phrase)
        except EnrollmentError as exc:
            out(str(exc))
            return 1
    out(f"Learned the voice of {profile.name} from {profile.count} recordings."
        + (" Set voice_profiles to true in data/settings.json to use it." if not settings.voice_profiles else ""))
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:], Settings.load()))
