"""Interactive Voice Audition & Picker for NEO (`python -m neo.voice_picker`).

    python -m neo.voice_picker           list voices, preview any live through your speakers, and save your pick
    python -m neo.voice_picker --list    print all available voices and exit
    python -m neo.voice_picker --set emma  switch directly to a voice by name/style
"""

from __future__ import annotations

import argparse
import sys

from neo.config import Settings
from neo.voice.factory import make_speaker
from neo.voice.voices import VOICES, find_voice, settings_for

SAMPLE = "Good afternoon, boss. NEO online. All systems nominal."


def preview(profile) -> None:
    overrides = settings_for(profile)
    base = Settings.load()
    for k, v in overrides.items():
        setattr(base, k, v)
    speaker = make_speaker(base, text_replies=False)
    print(f"Playing preview: {profile.label}...", flush=True)
    speaker.speak(SAMPLE)


def apply_voice(profile) -> str:
    Settings.load().save_overrides(**settings_for(profile))
    return f"Saved voice: {profile.label}. Restart NEO (or it takes effect on your next session)."


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Audition and choose NEO's local voice.")
    parser.add_argument("--list", action="store_true", help="list all available voices")
    parser.add_argument("--set", default="", help="set voice by name or style (e.g. george, emma, indian, female)")
    args = parser.parse_args(argv)

    if args.list:
        for i, v in enumerate(VOICES, 1):
            print(f"{i:2d}. {v.key:8s} | {v.engine:7s} | {v.label}")
        return 0

    if args.set:
        prof = find_voice(args.set)
        if prof is None:
            print(f"Unknown voice '{args.set}'. Run: python -m neo.voice_picker --list")
            return 1
        print(apply_voice(prof))
        return 0

    print("\nNEO Voice Picker (100% Local Voices)\n" + "=" * 54)
    for i, v in enumerate(VOICES, 1):
        print(f"{i:2d}. {v.key:8s} | {v.label}")
    print("\nType 'p <name or #>' to preview a voice, '<name or #>' to select and save, or 'q' to quit.")
    while True:
        raw = input("\nVoice > ").strip()
        if not raw or raw.lower() in ("q", "quit", "exit"):
            return 0
        do_preview = raw.lower().startswith("p ")
        target = raw[2:].strip() if do_preview else raw
        prof = VOICES[int(target) - 1] if target.isdigit() and 1 <= int(target) <= len(VOICES) else find_voice(target)
        if prof is None:
            print("Not recognised. Enter a number (1-15) or a voice name like 'george', 'emma', 'heera'.")
            continue
        if do_preview:
            preview(prof)
        else:
            print(apply_voice(prof))
            return 0


if __name__ == "__main__":
    sys.exit(main())
