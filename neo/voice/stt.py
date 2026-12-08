"""Speech-to-text: audio samples in, text out.

We use faster-whisper, an optimised version of OpenAI's Whisper model, which is
trained on hundreds of thousands of hours of speech. This is the practical
choice for daily use. Your own STT model (from the learning plan) can replace
this class later without changing anything else: it only needs `transcribe`.

Speed notes (measured on an RTX 3050 Ti):
  * greedy decoding (beam 1) is as accurate as beam 5 on short commands, and faster
  * the first call after loading takes ~1.1 s; warm_up() pays that at startup

Accent notes (30 Nov, tools/stt_bench: ~700 held-out clips of Indian, British, American, African and other L2 English):
  * large-v3-turbo beat distil-large-v3 on short commands (87% -> ~91% exact on held-out) and on "Hey NEO" (68% -> 88%)
    at about the same median latency; beam 5, temperature, VAD and prompt variants changed little (see the bench results)
  * after decoding, near-misses of NEO's own words are snapped by neo/voice/phrasebook.py; Transcript.heard keeps the original
"""

import math
import re
import zlib
from collections import Counter
from dataclasses import dataclass

import numpy as np

from neo.voice.vocab import BASE as HOTWORDS    # words NEO's commands use, when no context list is given. Whisper is told to
                                                # expect these, which fixes many near-misses ("Neil" for "NEO", "new open" for "open").


def normalise_volume(audio: np.ndarray, target_peak: float = 0.9, max_gain: float = 300.0,
                     noise_floor: float = 3e-4) -> np.ndarray:
    """Scale quiet audio up so speech is loud enough for the model.

    Your microphone's speech peaks were around 0.001, far below what Whisper
    expects. The gain is capped, and clips quieter than the noise floor are left
    alone, so background hiss is not blown up into noise. A better fix is to
    raise the mic input level in Windows sound settings.
    """
    if audio.size == 0:
        return audio.astype(np.float32)
    peak = float(np.max(np.abs(audio)))
    if peak < noise_floor:
        return audio.astype(np.float32)
    gain = min(target_peak / peak, max_gain)
    return np.clip(audio * gain, -1.0, 1.0).astype(np.float32)


def clean_for_recogniser(audio: np.ndarray, rate: int = 16000) -> np.ndarray:
    """Take the steady room sound (fan, hum, hiss) out of a quiet recording before the model hears it.

    The noise level at every pitch is measured from the quietest stretches of the clip itself and subtracted, never below a small
    floor, so speech is not hollowed out. Deep rumble under 80 Hz is removed too. Clips too short or too quiet to measure are returned
    unchanged."""
    if audio.size < rate // 2:
        return audio
    frame, hop = 512, 256
    window = np.hanning(frame).astype(np.float32)
    count = 1 + (audio.size - frame) // hop
    if count < 8:
        return audio
    index = np.arange(frame)[None, :] + hop * np.arange(count)[:, None]
    spectra = np.fft.rfft(audio[index] * window, axis=1)
    power = np.abs(spectra) ** 2
    energy = power.sum(axis=1)
    quiet = energy <= np.quantile(energy, 0.2)                        # the pauses between words
    noise = power[quiet].mean(axis=0)
    cleaned = np.sqrt(np.maximum(power - 1.5 * noise, 0.12 * power)) # over-subtract a little, keep at least 35% of the amplitude
    freqs = np.fft.rfftfreq(frame, 1 / rate)
    cleaned[:, freqs < 80] *= 0.1
    spectra = spectra * (cleaned / (np.sqrt(power) + 1e-12))
    frames = np.fft.irfft(spectra, frame, axis=1) * window
    out = np.zeros(audio.size, dtype=np.float32)
    norm = np.zeros(audio.size, dtype=np.float32)
    for i in range(count):
        start = i * hop
        out[start:start + frame] += frames[i]
        norm[start:start + frame] += window ** 2
    return (out / np.maximum(norm, 1e-6)).astype(np.float32)


@dataclass(frozen=True)
class Transcript:
    text: str
    confidence: float   # 0 to 1: how sure the model is. Clear speech scores about 0.8 to 0.95.
    language: str = "en"
    heard: str = ""     # what the model wrote, when `text` is a correction of it (neo/voice/phrasebook.py); else empty


_SNAPPER = None


def _snapper():
    global _SNAPPER
    if _SNAPPER is None:
        from neo.voice.phrasebook import Snapper
        _SNAPPER = Snapper()
    return _SNAPPER


# What Whisper "hears" in silence and room noise: sign-offs from the subtitles it was trained on. A clear, confident
# "thank you" is real speech; the same words at low confidence are almost always noise.
_PHANTOM_PHRASES = {
    "thank you", "thanks", "thank you very much", "thanks for watching", "thank you for watching",
    "thanks for watching this video", "please subscribe", "subscribe", "like and subscribe",
    "see you in the next video", "i'll see you in the next video", "i'll see you in my next video",
    "see you next time", "you", "the end",
}
# Not listed on purpose: "okay", "yes", "no", "goodbye", "bye". They are real commands and confirmations in NEO.
_PHANTOM_FRAGMENTS = ("amara.org", "subtitles by", "subtitled by", "captions by", "links in the description",
                      "click that subscribe", "leave a link")
PHANTOM_CONFIDENCE = 0.70       # a phantom phrase must be this sure to count as real speech


def _plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9' ]", " ", text.lower()).split())


def looks_like_phantom(text: str, confidence: float) -> bool:
    """True if the transcript is what Whisper makes up from noise, not what someone said."""
    plain = _plain(text)
    if not plain:
        return True
    if any(fragment in text.lower() for fragment in _PHANTOM_FRAGMENTS):
        return True
    if plain in _PHANTOM_PHRASES and confidence < PHANTOM_CONFIDENCE:
        return True
    words = plain.split()
    if len(words) >= 6 and max(Counter(words).values()) / len(words) > 0.4:      # "bye bye bye bye ..."
        return True
    if len(text) >= 40:                                                           # the same sentence over and over
        raw = text.encode("utf-8")
        if len(raw) / max(1, len(zlib.compress(raw))) > 2.4:
            return True
    return False


def keep_segment(segment) -> bool:
    """Whisper's own quality numbers: a segment that is probably silence, or a poor guess, is dropped."""
    no_speech = getattr(segment, "no_speech_prob", 0.0)
    logprob = getattr(segment, "avg_logprob", 0.0)
    ratio = getattr(segment, "compression_ratio", 1.0)
    if no_speech > 0.6 and logprob < -0.5:
        return False
    return logprob >= -1.2 and ratio <= 2.4


def confidence_of(segments) -> float:
    """One number for "how sure was Whisper": the average word probability, weighted by how long
    each part was, lowered when the part may not be speech at all."""
    segments = list(segments)
    if not segments:
        return 0.0
    weights = [max(getattr(s, "end", 0) - getattr(s, "start", 0), 0.01) for s in segments]
    average = sum(s.avg_logprob * w for s, w in zip(segments, weights)) / sum(weights)
    not_speech = max(getattr(s, "no_speech_prob", 0.0) for s in segments)
    return math.exp(average) * (1.0 - not_speech)


MIN_SPEECH_MS = 100      # less voiced sound than this (a cough, a door, a fan) is never sent to Whisper, which would invent words.
                         # The shortest real word in the 444 test recordings ("no", fast) has 192 ms; noise and silence have 0.


def speech_ms(audio: np.ndarray) -> float | None:
    """How many milliseconds of the recording the Silero voice detector (shipped inside faster-whisper, run on the CPU) hears as
    speech. None if the detector is not available, so the caller lets the audio through."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        options = VadOptions(threshold=0.5, min_speech_duration_ms=0, min_silence_duration_ms=100, speech_pad_ms=0)
        spans = get_speech_timestamps(np.asarray(audio, dtype=np.float32), options)
    except Exception:
        return None
    return sum(s["end"] - s["start"] for s in spans) / 16.0


class WhisperTranscriber:
    # How each utterance is decoded. Class-level defaults, so a transcriber built without __init__ (tests) behaves the same;
    # tools/stt_bench overrides them per instance to compare settings.
    beam_size = 1                       # greedy: fastest, and accurate enough for commands
    temperature: float | tuple = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)   # faster-whisper's fallback ladder for poor first guesses
    vad_filter = True                   # ignore long stretches of silence
    bias = "hotwords"                   # how expected words reach the model: "hotwords", "prompt", "both" or "none"
    prompt: str | None = None           # example sentence(s) used as the prompt when bias is "prompt"/"both" (default: the words)
    preprocess = True                   # noise cleaning and volume normalising before the model
    without_timestamps = False
    snap = True                         # near-misses of NEO's own words are put right (neo/voice/phrasebook.py)

    def __init__(self, model_size: str = "small", device: str = "cuda", compute_type: str = "float16",
                 language: str | None = "en", task: str = "transcribe", languages: tuple[str, ...] = ("en",)):
        from faster_whisper import WhisperModel  # heavy import, so load it lazily

        # base ~150 MB, small ~500 MB. Both fit in 4 GB VRAM next to Ollama.
        self.model = WhisperModel(model_size, device=device, compute_type=compute_type)
        self.language = language
        self.task = task  # "translate" turns speech in any language into English text
        # Languages NEO should understand. With more than one ("en", "hi") the model decides per sentence, and a guess outside
        # this list (Whisper sometimes hears Welsh in a mumble) is redone as the first language.
        self.languages = tuple(languages) or ("en",)

    def transcribe_detailed(self, audio: np.ndarray, hotwords: str | None = None, language: str | None = None) -> Transcript:
        if audio.size == 0:
            return Transcript("", 0.0)
        voiced = speech_ms(audio)
        self.last_speech_ms = voiced
        if voiced is not None and voiced < MIN_SPEECH_MS:
            return Transcript("", 0.0)                      # no speech in it: Whisper is not asked, so it cannot make words up
        multilingual = len(self.languages) > 1 and language is None and self.language in (None, "auto")
        wanted = None if multilingual else (language or self.language)
        text, confidence, found = self._run(audio, wanted, hotwords)
        if multilingual and found not in self.languages:
            text, confidence, found = self._run(audio, self.languages[0], hotwords)
        if self.snap and text and found == "en":
            fixed = _snapper().correct(text, confidence, hotwords or HOTWORDS)
            if fixed != text:
                return Transcript(fixed, confidence, found, heard=text)
        return Transcript(text, confidence, found)

    def _run(self, audio: np.ndarray, language: str | None, hotwords: str | None) -> tuple[str, float, str]:
        words = hotwords or HOTWORDS            # bias the model toward the words that matter right now
        options = dict(language=language, task=self.task, beam_size=self.beam_size, vad_filter=self.vad_filter,
                       condition_on_previous_text=False,     # one command never depends on the previous one
                       temperature=self.temperature, without_timestamps=self.without_timestamps)
        if self.bias in ("hotwords", "both"):
            options["hotwords"] = words
        if self.bias in ("prompt", "both"):
            options["initial_prompt"] = self.prompt or words
        sound = normalise_volume(clean_for_recogniser(audio)) if self.preprocess else normalise_volume(audio)
        segments, info = self.model.transcribe(sound, **options)
        segments = [segment for segment in segments if keep_segment(segment)]
        text = " ".join(segment.text.strip() for segment in segments).strip()
        confidence = confidence_of(segments)
        if looks_like_phantom(text, confidence):
            return "", 0.0, getattr(info, "language", None) or language or "en"
        return text, confidence, getattr(info, "language", None) or language or "en"

    def transcribe(self, audio: np.ndarray) -> str:
        return self.transcribe_detailed(audio).text

    def warm_up(self) -> None:
        """Run one tiny transcription now, so the first real command is not slow."""
        noise = (np.random.default_rng(0).standard_normal(16000) * 0.05).astype(np.float32)
        segments, _ = self.model.transcribe(noise, language=self.language, beam_size=1, vad_filter=False)
        list(segments)
