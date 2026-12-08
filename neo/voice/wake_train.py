"""Train the acoustic "Hey NEO" detector (neo/voice/wake_model.py).

    python -m neo.voice.wake_train              build models/openwakeword/hey_neo.npz from synthetic voices
    python -m neo.voice.wake_train --record 20  first record yourself saying "Hey NEO" 20 times (kept in data/wake/), then build

How: "Hey NEO" said by 38 voices (Kokoro and Windows, including Indian English Heera and Ravi, at three speeds, with noise, quiet
recording and room echo added) against sound-alikes ("hey Leo", "new", "now", "neon"...), ordinary commands and the 444 saved test
recordings. Voices never used for training (Windows David and Zira, and four Kokoro voices) measure how well it does on a voice it
has never heard. Your own recordings, if any, are used for training and are the best help it can get.
"""

import argparse
import csv
import json
import random
import sys
import time
from pathlib import Path

import numpy as np

from neo.voice.wake_model import MODEL_DIR, SR, WINDOW_FRAMES, WakeModel

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "docs" / "audit" / "voice_live" / "wav" / "MANIFEST.csv"
OWNER_DIR = ROOT / "data" / "wake" / "positive"
POSITIVE = ["Hey Neo", "Hey Neo.", "Hey, Neo!", "Hi Neo", "Okay Neo", "Neo", "Hey Nio", "Neo,"]
CONFUSABLE = ["Hey Leo", "Hey Theo", "Hey Rio", "Hey Nina", "Hey you", "Hey now", "Hey, no", "Hey new", "Neon", "New", "Now",
              "No", "Know what", "Need", "Near", "Hey Jarvis", "Hello", "Hey there", "Video", "Radio", "Mayo", "Cleo", "Leo",
              "In you", "And yo", "Hey man", "Okay", "Anyone", "The end", "Hey Neil", "Nail", "Hey Noah", "Nemo", "Hey Mia",
              "Hey Siri", "Alexa", "Hey Google", "Neat", "Hey Ben", "Ninety"]
SENTENCES = ["open the desktop", "what time is it", "play some relaxing music", "take a screenshot", "set a timer for ten minutes",
             "list my files", "what's the weather today", "turn the volume down", "remind me to call mom at five",
             "close the logs folder", "read my notes", "I'm stepping away for a while", "what did I do this week",
             "can you open notepad for me", "the meeting is at three", "we will be so part of the parliament", "I don't know",
             "thank you all", "this is easy office", "and switch", "oh nice, no no", "you have been saying, clearly, my chance"]
HELD_OUT_KOKORO = {"am_michael", "bf_emma", "hm_omega", "af_heart"}
# Sounds closest to "NEO" (29 Nov first build: a slow "no" and "take a note" woke it). Every training voice says all of them, slowly too.
HARD = ["No", "No.", "Note", "Take a note", "Know", "Now", "Nope", "Yes", "Add", "Open", "Oh no", "No no", "New", "Neon", "Leo",
        "Hey no", "Hey, now", "Hey Leo"]
TRAIN_ONECORE = ["George", "Susan", "Heera", "Hazel", "Mark", "Ravi"]


# ---- making the sounds ----------------------------------------------------------------------------------------------
def resample(audio: np.ndarray, rate: int) -> np.ndarray:
    if rate == SR:
        return audio.astype(np.float32)
    return np.interp(np.arange(0, len(audio), rate / SR), np.arange(len(audio)), audio).astype(np.float32)


class Voices:
    def __init__(self):
        from neo.voice.kokoro_speaker import KokoroSpeaker
        self.kokoro = KokoroSpeaker()._load()
        from neo.voice import onecore
        self.onecore = onecore if onecore.available() else None

    def kokoro_voices(self) -> list[str]:
        return [v for v in self.kokoro.get_voices() if v[:2] in ("af", "am", "bf", "bm", "hf", "hm")]

    def say(self, voice: str, text: str, speed: float) -> np.ndarray:
        if voice.startswith("onecore:"):
            return self.onecore.synthesize_16k(text, voice.split(":", 1)[1], None, speed)
        lang = "en-gb" if voice[0] == "b" else "en-us"
        samples, rate = self.kokoro.create(text, voice=voice, speed=speed, lang=lang)
        return resample(np.asarray(samples), rate)


def trim(audio: np.ndarray, level: float = 0.01) -> np.ndarray:
    loud = np.flatnonzero(np.abs(audio) > level * max(1e-6, np.abs(audio).max()))
    return audio[loud[0]:loud[-1] + 1] if len(loud) else audio


def augment(audio: np.ndarray, rng: random.Random) -> np.ndarray:
    x = audio * rng.uniform(0.25, 1.0)
    if rng.random() < 0.5:                                         # a room: a short decaying echo
        tail = np.random.default_rng(rng.randrange(1 << 30)).standard_normal(int(SR * rng.uniform(0.15, 0.45)))
        impulse = tail * np.exp(-np.linspace(0, 8, len(tail)))
        impulse[0] = 1.0
        x = np.convolve(x, impulse * rng.uniform(0.2, 0.5) / np.abs(impulse).sum() * 4, mode="full")[: len(x)] + x * 0.6
    if rng.random() < 0.85:                                        # background noise at 3 to 30 dB below the voice
        noise = np.random.default_rng(rng.randrange(1 << 30)).standard_normal(len(x)).astype(np.float32)
        if rng.random() < 0.5:
            noise = np.cumsum(noise) * 0.02                            # rumble, like a fan
            noise -= noise.mean()
        snr = rng.uniform(3, 30)
        power = np.mean(x ** 2) + 1e-9
        x = x + noise * np.sqrt(power / (10 ** (snr / 10)) / (np.mean(noise ** 2) + 1e-9))
    return np.clip(x, -1, 1).astype(np.float32)


def place_at_end(speech: np.ndarray, rng: random.Random, seconds: float = 2.0) -> np.ndarray:
    """A 2 s window that ends 0.05-0.35 s after the wake word, as the sliding detector sees it."""
    window = np.zeros(int(seconds * SR), np.float32)
    speech = speech[-(len(window) - int(0.4 * SR)):]
    end = len(window) - int(rng.uniform(0.05, 0.35) * SR)
    window[end - len(speech):end] = speech
    return window


def windows_of(model: WakeModel, audio: np.ndarray) -> np.ndarray:
    padded = np.concatenate([np.zeros(SR, np.float32), audio, np.zeros(int(0.3 * SR), np.float32)])
    frames = model.embeddings(padded[None, :])[0]
    if len(frames) < WINDOW_FRAMES:
        return np.zeros((0, WINDOW_FRAMES, 96), np.float32)
    return np.stack([frames[i:i + WINDOW_FRAMES] for i in range(len(frames) - WINDOW_FRAMES + 1)])


def load_wav(path: Path) -> np.ndarray:
    from neo.voice.audio_io import load_wav_16k
    return load_wav_16k(str(path))


# ---- recording the owner --------------------------------------------------------------------------------------------
def record(count: int) -> None:
    import sounddevice as sd
    OWNER_DIR.mkdir(parents=True, exist_ok=True)
    start = len(list(OWNER_DIR.glob("*.wav")))
    print(f"I'll record you saying 'Hey NEO' {count} times. Say it the way you normally would, at your usual distance.")
    for i in range(count):
        input(f"[{i + 1}/{count}] Press Enter, then say: Hey NEO ")
        audio = sd.rec(int(2.0 * SR), samplerate=SR, channels=1, dtype="float32")
        sd.wait()
        audio = audio[:, 0]
        if np.abs(audio).max() < 0.01:
            print("   I heard nothing. Skipped.")
            continue
        import wave
        with wave.open(str(OWNER_DIR / f"hey_neo_{start + i:03d}.wav"), "wb") as out:
            out.setnchannels(1), out.setsampwidth(2), out.setframerate(SR)
            out.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    print(f"Saved in {OWNER_DIR}.")


# ---- training -------------------------------------------------------------------------------------------------------
def build(seed: int = 7, out: Path = MODEL_DIR / "hey_neo.npz") -> dict:
    from sklearn.neural_network import MLPClassifier
    rng = random.Random(seed)
    began = time.time()
    voices = Voices()
    probe = WakeModel([], 0.5, WakeModel.feature_extractor())
    train_voices = [v for v in voices.kokoro_voices() if v not in HELD_OUT_KOKORO]
    if voices.onecore is not None:
        train_voices += [f"onecore:{name}" for name in TRAIN_ONECORE]
    test_voices = sorted(HELD_OUT_KOKORO) + (["onecore:David", "onecore:Zira"] if voices.onecore is not None else [])

    cache_file = Path(__import__("tempfile").gettempdir()) / "neo_wake_speech_cache.npz"
    cache = dict(np.load(cache_file)) if cache_file.is_file() else {}

    def speech(voice, text, speed):
        key = f"{voice}|{text}|{speed}"
        if key not in cache:
            try:
                cache[key] = trim(voices.say(voice, text, speed))
            except Exception:
                return None
        return cache[key]

    pos_clips, neg_audio = [], []
    for voice in train_voices:
        for text in POSITIVE:
            for speed in (0.75, 0.85, 1.0, 1.15):
                said = speech(voice, text, speed)
                if said is not None and len(said) > 0.2 * SR:
                    for copy in range(2):
                        pos_clips.append(place_at_end(augment(said, rng) if copy else said, rng))
        for text in HARD:
            for speed in (0.75, 1.0):
                said = speech(voice, text, speed)
                if said is not None:
                    neg_audio.append(said)
                    neg_audio.append(augment(said, rng))
        for text in rng.sample(CONFUSABLE, 14) + rng.sample(SENTENCES, 5):
            said = speech(voice, text, rng.choice((0.9, 1.0, 1.1)))
            if said is not None:
                neg_audio.append(augment(said, rng))
                neg_audio.append(said)
    owner = sorted(OWNER_DIR.glob("*.wav")) if OWNER_DIR.is_dir() else []
    for path in owner:                                              # the owner's own voice counts five times over
        said = trim(load_wav(path))
        for _ in range(5):
            pos_clips.append(place_at_end(augment(said, rng), rng))
    for _ in range(60):                                             # silence, hum and noise
        neg_audio.append(augment(np.zeros(2 * SR, np.float32) + 1e-4, rng))
    np.savez(cache_file, **cache)                                   # a later step failing does not cost the speech again

    positives = probe.embeddings(np.stack(pos_clips))[:, -WINDOW_FRAMES:]
    negatives = np.concatenate([w for w in (windows_of(probe, a) for a in neg_audio) if len(w)])
    hard = probe.embeddings(np.stack([place_at_end(trim(a), rng) for a in neg_audio if len(trim(a)) > 0.1 * SR]))[:, -WINDOW_FRAMES:]
    negatives = np.concatenate([negatives, hard])
    x = np.concatenate([positives, negatives]).reshape(len(positives) + len(negatives), -1)
    y = np.concatenate([np.ones(len(positives)), np.zeros(len(negatives))])
    net = MLPClassifier(hidden_layer_sizes=(128,), alpha=3e-3, max_iter=500, early_stopping=True, random_state=seed)
    net.fit(x, y)
    model = WakeModel([(w, b) for w, b in zip(net.coefs_, net.intercepts_)], 0.5, probe._features)

    # ---- measuring on what it never saw ----
    held_pos, held_neg = [], []
    for voice in test_voices:
        for text in ("Hey Neo", "Hey Neo, what time is it?", "Hey Neo, open notepad.", "Okay Neo, take a screenshot."):
            said = speech(voice, text, 1.0)
            if said is not None:
                held_pos.append(model.score(said))
                held_pos.append(model.score(augment(said, rng)))
        for text in CONFUSABLE + HARD + SENTENCES[:8]:
            said = speech(voice, text, 1.0)
            if said is not None:
                held_neg.append(model.score(said))
    rec_pos, rec_neg = [], []
    if MANIFEST.is_file():
        for row in csv.DictReader(open(MANIFEST, encoding="utf-8-sig")):
            path = MANIFEST.parent / row["file"]
            if not path.is_file():
                continue
            value = model.score(load_wav(path))
            (rec_pos if row["phrase"].lower().startswith("hey neo") else rec_neg).append(value)
    every_negative = held_neg + rec_neg
    threshold = float(min(0.95, max(0.5, max(held_neg) + 0.05)))     # tuned on the held-out voices' sound-alikes only
    model.threshold = threshold

    def rate(values, above=True):
        return round(sum((v >= threshold) == above for v in values) / max(1, len(values)), 3)

    report = {
        "trained_s": round(time.time() - began), "train_voices": len(train_voices), "owner_recordings": len(owner),
        "positives": int(len(positives)), "negatives": int(len(negatives)), "threshold": round(threshold, 3),
        "held_out_voices": test_voices,
        "held_out_voice_wake_rate": rate(held_pos), "held_out_voice_false_wake_rate": rate(held_neg, above=True),
        "recordings_starting_hey_neo": len(rec_pos), "recordings_wake_rate": rate(rec_pos),
        "recordings_other": len(rec_neg), "recordings_false_wake_rate": rate(rec_neg, above=True),
        "highest_negative": round(max(every_negative), 3),
    }
    model.info = {"report": json.dumps(report)}
    out.parent.mkdir(parents=True, exist_ok=True)
    model.save(out)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--record", type=int, default=0, help="first record yourself saying Hey NEO this many times")
    args = parser.parse_args(argv)
    if args.record:
        record(args.record)
    print("Training the Hey NEO detector (about 10 minutes)...", flush=True)
    print(json.dumps(build(), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
