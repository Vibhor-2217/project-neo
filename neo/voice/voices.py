"""Curated voice catalog for NEO (100% local: Kokoro neural on CPU, Windows OneCore Indian English, and classic SAPI)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VoiceProfile:
    key: str             # short name ("george", "emma", "heera")
    label: str           # human label
    engine: str          # "kokoro", "onecore", or "sapi"
    voice_id: str        # e.g. "bm_george", "Heera", "David"
    language: str        # "en-gb", "en-us", "en-in"
    gender: str          # "male" or "female"
    accent: str          # "british", "american", "indian"
    style: str           # brief description


VOICES: tuple[VoiceProfile, ...] = (
    VoiceProfile("george", "George — Crisp British Male (JARVIS-style, default)", "kokoro", "bm_george", "en-gb", "male", "british", "crisp, composed"),
    VoiceProfile("daniel", "Daniel — Calm British Male", "kokoro", "bm_daniel", "en-gb", "male", "british", "calm, authoritative"),
    VoiceProfile("lewis", "Lewis — Deep British Male", "kokoro", "bm_lewis", "en-gb", "male", "british", "deep, steady"),
    VoiceProfile("michael", "Michael — Warm American Male", "kokoro", "am_michael", "en-us", "male", "american", "warm, conversational"),
    VoiceProfile("adam", "Adam — Clear American Male", "kokoro", "am_adam", "en-us", "male", "american", "clear, direct"),
    VoiceProfile("emma", "Emma — Refined British Female", "kokoro", "bf_emma", "en-gb", "female", "british", "refined, articulate"),
    VoiceProfile("alice", "Alice — Bright British Female", "kokoro", "bf_alice", "en-gb", "female", "british", "bright, friendly"),
    VoiceProfile("heart", "Heart — Natural American Female", "kokoro", "af_heart", "en-us", "female", "american", "natural, expressive"),
    VoiceProfile("nova", "Nova — Modern American Female", "kokoro", "af_nova", "en-us", "female", "american", "modern, crisp"),
    VoiceProfile("omega", "Omega — Indian-Accented Male (Neural)", "kokoro", "hm_omega", "en-us", "male", "indian", "neural, Indian-accented"),
    VoiceProfile("alpha", "Alpha — Indian-Accented Female (Neural)", "kokoro", "hf_alpha", "en-us", "female", "indian", "neural, Indian-accented"),
    VoiceProfile("heera", "Heera — Windows Indian English Female (Instant)", "onecore", "Heera", "en-in", "female", "indian", "instant Windows voice"),
    VoiceProfile("ravi", "Ravi — Windows Indian English Male (Instant)", "onecore", "Ravi", "en-in", "male", "indian", "instant Windows voice"),
    VoiceProfile("david", "David — Classic Windows Male (Instant)", "sapi", "David", "en-us", "male", "american", "instant classic SAPI"),
    VoiceProfile("zira", "Zira — Classic Windows Female (Instant)", "sapi", "Zira", "en-us", "female", "american", "instant classic SAPI"),
)

BY_KEY = {v.key: v for v in VOICES}


def kokoro_lang(voice_id: str) -> str:
    """Kokoro language code for a voice id: 'b*' -> en-gb, others -> en-us."""
    return "en-gb" if str(voice_id).lower().startswith("b") else "en-us"


def find_voice(query: str) -> VoiceProfile | None:
    """Match a voice by name ('emma', 'bm_daniel'), gender ('female', 'male'), accent ('indian', 'british', 'american'), or engine ('fast', 'windows')."""
    q = " ".join(str(query or "").lower().split()).strip(" .?!")
    if not q:
        return None
    if q in BY_KEY:
        return BY_KEY[q]
    for v in VOICES:
        if q == v.voice_id.lower() or q in v.key or v.key in q.split():
            return v
    if "indian" in q and "female" in q:
        return BY_KEY["heera"]
    if "indian" in q and "male" in q:
        return BY_KEY["ravi"]
    if "indian" in q:
        return BY_KEY["heera"]
    if "british" in q and "female" in q:
        return BY_KEY["emma"]
    if "british" in q:
        return BY_KEY["george"]
    if "american" in q and "female" in q:
        return BY_KEY["heart"]
    if "american" in q:
        return BY_KEY["michael"]
    if "female" in q or "woman" in q or "girl" in q:
        return BY_KEY["emma"]
    if "male" in q or "man" in q or "jarvis" in q:
        return BY_KEY["george"]
    if "fast" in q or "instant" in q or "windows" in q or "classic" in q:
        return BY_KEY["david"]
    return None


def settings_for(profile: VoiceProfile) -> dict:
    """The `data/settings.json` overrides that activate `profile`."""
    if profile.engine == "kokoro":
        return {"tts_engine": "kokoro", "kokoro_voice": profile.voice_id}
    return {"tts_engine": profile.engine, "tts_voice_hint": profile.voice_id}
