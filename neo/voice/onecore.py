"""Windows' newer ("OneCore") voices, such as Microsoft Heera and Ravi (Indian English), through the WinRT speech API.

The older SAPI interface only sees three voices on this laptop (David, Zira, Hazel). The newer interface also has Indian English
voices, which suit this user far better. It speaks into memory, and NEO plays the samples itself, so the same output-device
choice, interruption and mood styling work for both kinds of voice.

Needs the winrt packages (see requirements.txt). If they are missing, `available()` is False and NEO uses SAPI.
"""

import asyncio

import numpy as np

_RATE_FOR_STYLE = {}


def available() -> bool:
    try:
        import winrt.windows.media.speechsynthesis  # noqa: F401
        return True
    except Exception:
        return False


def voices() -> list[tuple[str, str]]:
    """(display name, language) for every installed OneCore voice."""
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer

    return [(v.display_name, v.language) for v in SpeechSynthesizer.all_voices]


def _find(hint: str | None, language: str | None):
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer

    found = list(SpeechSynthesizer.all_voices)
    if hint:
        for voice in found:
            if hint.lower() in voice.display_name.lower():
                return voice
    if language:
        for voice in found:
            if voice.language.lower().startswith(language.lower()):
                return voice
    return None


async def _synthesize(text: str, hint: str | None, language: str | None, rate: float, pitch: float) -> tuple[np.ndarray, int]:
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer
    from winrt.windows.storage.streams import DataReader

    synth = SpeechSynthesizer()
    voice = _find(hint, language)
    if voice is not None:
        synth.voice = voice
    synth.options.speaking_rate = rate
    synth.options.audio_pitch = pitch
    stream = await synth.synthesize_text_to_stream_async(text)
    reader = DataReader(stream.get_input_stream_at(0))
    await reader.load_async(stream.size)
    data = bytearray(stream.size)
    reader.read_bytes(data)
    return _wav_to_samples(bytes(data))


def _wav_to_samples(data: bytes) -> tuple[np.ndarray, int]:
    import io
    import wave

    with wave.open(io.BytesIO(data), "rb") as wav:
        rate, channels, width = wav.getframerate(), wav.getnchannels(), wav.getsampwidth()
        raw = wav.readframes(wav.getnframes())
    if width != 2:
        raise ValueError("unexpected sample width from the speech engine")
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return (samples.reshape(-1, channels).mean(axis=1) if channels > 1 else samples), rate


def synthesize(text: str, voice_hint: str | None = None, language: str | None = None, rate: float = 1.0,
               pitch: float = 1.0) -> tuple[np.ndarray, int]:
    """Samples and sample rate for `text`. `rate` 0.5 to 2.0 (1 is normal), `pitch` 0 to 2 (1 is normal)."""
    return asyncio.run(_synthesize(text, voice_hint, language, rate, pitch))


def synthesize_16k(text: str, voice_hint: str | None = None, language: str | None = None, rate: float = 1.0) -> np.ndarray:
    """The same, resampled to 16 kHz for the speech recogniser (used in tests: a person with an Indian English accent, in effect)."""
    samples, rate_hz = synthesize(text, voice_hint, language, rate)
    if rate_hz == 16000:
        return samples
    target = int(len(samples) * 16000 / rate_hz)
    return np.interp(np.linspace(0, len(samples) - 1, target), np.arange(len(samples)), samples).astype(np.float32)
