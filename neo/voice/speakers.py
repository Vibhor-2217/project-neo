"""Voice profiles: who is speaking, and a spoken passphrase for the highest-risk actions.

Each person NEO knows has a profile: a few enrolled recordings reduced to a voice fingerprint (see voice.dsp.voice_features) and
nothing else. NEO never stores the recordings. A profile can be used to greet the right person, keep preferences apart, and, for
the highest-risk actions, to require the right voice saying the right passphrase.

Be clear about what this is. A fingerprint like this tells different voices apart, but a recording of the owner could fool it,
and a similar voice may score close. So it is a second factor next to "I confirm", never a replacement for it, and the
passphrase is stored only as a salted hash.
"""

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from neo.voice.dsp import voice_features

MIN_ENROLL = 3                 # recordings needed to enrol a voice
# Distances between fingerprints, measured with the three Windows voices (David, Zira, Hazel) saying 12 different sentences:
# the same voice is 1.5 to 4.4 from its own centroid, a different voice is 3.8 to 7.7. They overlap a little (Zira and Hazel
# are similar), so a name needs a clear winner, and the strict check used for authentication is stricter still.
IDENTIFY_MAX = 4.6             # farther than this from every profile: nobody enrolled
VERIFY_MAX = 3.6               # "this is really the owner" for the highest-risk actions
RATIO = 1.25                   # the best profile must be this much closer than the runner-up
_SCALE = 8.0                   # only for the 0-1 score shown to people


class EnrollmentError(Exception):
    """The recordings were not enough or not usable."""


@dataclass
class Profile:
    name: str
    centroid: list[float]
    count: int
    address: str = ""                  # how NEO addresses this person ("boss", "Asha")
    passphrase_hash: str = ""
    salt: str = ""
    owner: bool = False


@dataclass
class Match:
    name: str | None                   # None: nobody enrolled sounds like this
    score: float                       # 0 to 1, higher is closer (for display; decisions use the distances)
    distance: float = 99.0
    runner_up_distance: float = 99.0


def _has_voice(features: np.ndarray) -> bool:
    """A recording with no voiced speech has no pitch (that part of the fingerprint is exactly zero)."""
    return bool(features.size and features[-1] > 1.0)


def _distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.linalg.norm(a - b))


def _normalise_phrase(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


class SpeakerProfiles:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else None
        self.profiles: dict[str, Profile] = {}
        if self.path:
            self._load()

    # ------------------------------------------------------------------ enrolling
    def enroll(self, name: str, recordings: list[np.ndarray], address: str = "", owner: bool = False) -> Profile:
        """Create or update a profile from several recordings of the person speaking (different sentences are best)."""
        features = [voice_features(r) for r in recordings if r is not None and len(r) > 4000]
        features = [f for f in features if _has_voice(f)]
        if len(features) < MIN_ENROLL:
            raise EnrollmentError(f"I need at least {MIN_ENROLL} clear recordings to learn a voice, and I got {len(features)}")
        key = name.strip().lower()
        previous = self.profiles.get(key)
        centroid = np.mean(features, axis=0)
        if previous is not None:
            total = previous.count + len(features)
            centroid = (np.array(previous.centroid) * previous.count + centroid * len(features)) / total
        profile = Profile(name.strip(), [round(float(x), 5) for x in centroid], (previous.count if previous else 0) + len(features),
                          address or (previous.address if previous else ""), previous.passphrase_hash if previous else "",
                          previous.salt if previous else "", owner or (previous.owner if previous else False))
        self.profiles[key] = profile
        self._save()
        return profile

    def remove(self, name: str) -> bool:
        removed = self.profiles.pop(name.strip().lower(), None) is not None
        if removed:
            self._save()
        return removed

    # ------------------------------------------------------------------ recognising
    def identify(self, audio: np.ndarray) -> Match:
        """Who this sounds like, or nobody. Needs a clear winner: close scores mean "not sure", not a guess."""
        if not self.profiles:
            return Match(None, 0.0)
        features = voice_features(audio)
        if not _has_voice(features):
            return Match(None, 0.0)
        ranked = sorted((_distance(features, np.array(p.centroid)), p.name) for p in self.profiles.values())
        best, name = ranked[0]
        runner = ranked[1][0] if len(ranked) > 1 else 99.0
        score = float(max(0.0, 1 - best / _SCALE))
        if best <= IDENTIFY_MAX and runner / max(best, 1e-6) >= RATIO:
            return Match(name, score, best, runner)
        return Match(None, score, best, runner)

    def verify(self, audio: np.ndarray, name: str) -> bool:
        """Is this recording really `name`? Stricter than identify: it must be close to that profile AND clearly closer than to anyone else."""
        profile = self.profiles.get(name.strip().lower())
        if profile is None:
            return False
        match = self.identify(audio)
        return match.name is not None and match.name.lower() == profile.name.lower() and match.distance <= VERIFY_MAX

    def owner(self) -> Profile | None:
        return next((p for p in self.profiles.values() if p.owner), None)

    # ------------------------------------------------------------------ the passphrase
    def set_passphrase(self, name: str, phrase: str) -> None:
        profile = self.profiles[name.strip().lower()]
        words = _normalise_phrase(phrase).split()
        if len(words) < 2:
            raise EnrollmentError("a passphrase needs at least two words")
        profile.salt = os.urandom(8).hex()
        profile.passphrase_hash = self._hash(profile.salt, " ".join(words))
        self._save()

    @staticmethod
    def _hash(salt: str, phrase: str) -> str:
        return hashlib.pbkdf2_hmac("sha256", phrase.encode("utf-8"), bytes.fromhex(salt), 120_000).hex()

    def check_passphrase(self, name: str, spoken_text: str) -> bool:
        profile = self.profiles.get(name.strip().lower())
        if profile is None or not profile.passphrase_hash:
            return False
        heard = _normalise_phrase(spoken_text)
        # the passphrase may be said inside a longer sentence ("I confirm, blue falcon seven"): try every run of words
        words = heard.split()
        for start in range(len(words)):
            for end in range(start + 2, len(words) + 1):
                if hmac.compare_digest(self._hash(profile.salt, " ".join(words[start:end])), profile.passphrase_hash):
                    return True
        return False

    def authenticate(self, name: str, audio: np.ndarray, spoken_text: str) -> bool:
        """Both factors: the right voice AND the right words."""
        return self.verify(audio, name) and self.check_passphrase(name, spoken_text)

    # ------------------------------------------------------------------ storage
    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = [p.__dict__ for p in self.profiles.values()]
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for raw in data if isinstance(data, list) else []:
            try:
                profile = Profile(**raw)
            except TypeError:
                continue
            self.profiles[profile.name.lower()] = profile
