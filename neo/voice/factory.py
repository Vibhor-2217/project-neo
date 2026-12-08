"""Putting the voice pieces together from the settings (one place, so voice_cli stays short and the choices can be tested)."""

import functools
import re

from neo.config import Settings
from neo.voice import onecore
from neo.voice.speakers import SpeakerProfiles
from neo.voice.tts import PrintSpeaker, WindowsSpeaker
from neo.voice.vocab import ContextVocabulary


def say_names_as_words(text: str) -> str:
    """"NEO" in capitals is read as an acronym (en-ee-oh) by the voices. Spoken, it is the word "Neo"; on screen it stays NEO."""
    return re.sub(r"\bN\.?E\.?O\b(?=\W|$)", "Neo", str(text))


def _pronounce_names(speaker):
    original = speaker.speak

    @functools.wraps(original)
    def speak(text, *args, **kwargs):
        return original(say_names_as_words(text), *args, **kwargs)

    speaker.speak = speak
    return speaker


def make_speaker(settings: Settings, text_replies: bool = False):
    if text_replies:
        return PrintSpeaker()
    return _pronounce_names(_make_speaker(settings))


def _make_speaker(settings: Settings):
    """The voice NEO speaks with. "onecore" gives Indian English voices (Heera, Ravi); if the packages are missing it quietly
    falls back to the classic Windows voices."""
    classic = WindowsSpeaker(settings.tts_rate, settings.tts_voice_hint, settings.tts_output_hint, settings.tts_output_device)
    if settings.tts_engine == "kokoro":
        from neo.voice import kokoro_speaker
        from neo.voice.voices import kokoro_lang
        if kokoro_speaker.available():
            voice_id = getattr(settings, "kokoro_voice", "bm_george")
            return kokoro_speaker.KokoroSpeaker(settings.tts_rate, voice_id,
                                                settings.tts_output_device, language=kokoro_lang(voice_id), fallback=classic)
        return classic
    if settings.tts_engine == "onecore" and onecore.available():
        from neo.voice.onecore_speaker import OneCoreSpeaker

        return OneCoreSpeaker(settings.tts_rate, settings.tts_voice_hint or "Heera", settings.tts_output_device)
    return classic


def make_transcriber(settings: Settings):
    from neo.voice.stt import WhisperTranscriber

    languages = tuple(settings.stt_languages) or ("en",)
    language = settings.stt_language if len(languages) == 1 else None      # more than one language: the model decides per sentence
    return WhisperTranscriber(settings.whisper_model, settings.whisper_device, settings.whisper_compute_type,
                              language or ("auto" if len(languages) > 1 else None), settings.stt_task, languages)


def attach_voice_features(assistant, app, settings: Settings) -> None:
    """Context-aware words, your own corrections, and (if turned on) voice profiles."""
    orchestrator = app.orchestrator
    memory = orchestrator.long_memory
    pronunciation = orchestrator.pronunciation
    assistant.vocabulary = ContextVocabulary(
        apps=list(settings.apps), sites=list(settings.sites),
        listing=lambda: [entry.name for entry in orchestrator.last_listing],
        people=lambda: memory.graph.people() if memory is not None else [],
        project=lambda: memory.project if memory is not None else "",
        # corrections the owner accepted ("always hear 'by mail' as 'buy milk'") become words the recogniser expects
        extra=lambda: [e["to"] for e in getattr(pronunciation, "entries", {}).values() if e.get("status") == "accepted"][-8:])
    assistant.pronunciation = pronunciation
    if settings.voice_profiles or settings.voice_auth:
        assistant.speakers = SpeakerProfiles(settings.data_dir / "voices.json")
