"""Sound processing in plain numpy: noise suppression, voice features and pitch.

Nothing here needs a model or a download, and all of it runs in a few milliseconds on a one-sentence recording.
"""

import numpy as np

SAMPLE_RATE = 16000
FRAME = 512
HOP = 128


# ---- short-time Fourier transform ------------------------------------------------------------------------------------------

def stft(audio: np.ndarray, frame: int = FRAME, hop: int = HOP) -> np.ndarray:
    window = np.hanning(frame).astype(np.float32)
    padded = np.pad(audio.astype(np.float32), (frame, frame))
    count = 1 + (len(padded) - frame) // hop
    index = np.arange(frame)[None, :] + hop * np.arange(count)[:, None]
    return np.fft.rfft(padded[index] * window, axis=1)


def istft(spectrum: np.ndarray, length: int, frame: int = FRAME, hop: int = HOP) -> np.ndarray:
    window = np.hanning(frame).astype(np.float32)
    frames = np.fft.irfft(spectrum, n=frame, axis=1) * window
    out = np.zeros(hop * (len(frames) - 1) + frame, dtype=np.float32)
    norm = np.zeros_like(out)
    for i, chunk in enumerate(frames):
        out[i * hop:i * hop + frame] += chunk
        norm[i * hop:i * hop + frame] += window ** 2
    out /= np.maximum(norm, 1e-6)
    return out[frame:frame + length]


# ---- noise suppression -----------------------------------------------------------------------------------------------------

def noise_profile(audio: np.ndarray, quietest: float = 0.15) -> np.ndarray:
    """The average spectrum of the quietest part of a recording (or of a second of room noise)."""
    magnitude = np.abs(stft(audio))
    energy = magnitude.sum(axis=1)
    count = max(2, int(len(energy) * quietest))
    return magnitude[np.argsort(energy)[:count]].mean(axis=0)


def estimate_snr_db(audio: np.ndarray) -> float:
    """A rough signal-to-noise ratio: loud frames against the quietest frames. High means a clean recording."""
    magnitude = np.abs(stft(audio))
    energy = (magnitude ** 2).sum(axis=1)
    quiet = np.mean(np.sort(energy)[: max(2, len(energy) // 8)]) + 1e-12
    loud = np.mean(np.sort(energy)[-max(2, len(energy) // 8):]) + 1e-12
    return float(10 * np.log10(loud / quiet))


def denoise(audio: np.ndarray, profile: np.ndarray | None = None, strength: float = 1.6, floor: float = 0.12) -> np.ndarray:
    """Spectral subtraction: take the noise spectrum away from every frame, keeping a small floor so the result does not
    turn into watery "musical noise". `profile` is the noise spectrum (see noise_profile); by default it is estimated from
    the quietest part of the recording itself."""
    if audio.size < FRAME:
        return audio.astype(np.float32)
    spectrum = stft(audio)
    magnitude = np.abs(spectrum)
    noise = noise_profile(audio) if profile is None else profile
    cleaned = np.maximum(magnitude - strength * noise[None, :], floor * magnitude)
    # a light smoothing across time removes the isolated bins that spectral subtraction leaves behind
    kernel = np.array([0.25, 0.5, 0.25], dtype=np.float32)
    cleaned = np.apply_along_axis(lambda column: np.convolve(column, kernel, mode="same"), 0, cleaned)
    out = istft(cleaned * np.exp(1j * np.angle(spectrum)), len(audio))
    peak = float(np.max(np.abs(audio))) or 1.0
    scale = peak / (float(np.max(np.abs(out))) or 1.0)
    return (out * min(scale, 4.0)).astype(np.float32)


def snr_against(clean: np.ndarray, noisy: np.ndarray) -> float:
    """How close `noisy` is to `clean`, in dB (higher is better). For tests: it needs the original."""
    n = min(len(clean), len(noisy))
    clean, noisy = clean[:n], noisy[:n]
    gain = float(np.dot(clean, noisy) / (np.dot(clean, clean) + 1e-12))
    error = noisy - gain * clean
    return float(10 * np.log10((np.sum((gain * clean) ** 2) + 1e-12) / (np.sum(error ** 2) + 1e-12)))


# ---- voice features -------------------------------------------------------------------------------------------------------------

def mel_filterbank(bands: int = 26, n_fft: int = FRAME, sr: int = SAMPLE_RATE) -> np.ndarray:
    def to_mel(f):
        return 2595 * np.log10(1 + f / 700)

    def to_hz(m):
        return 700 * (10 ** (m / 2595) - 1)

    points = to_hz(np.linspace(to_mel(80), to_mel(sr / 2), bands + 2))
    bins = np.floor((n_fft + 1) * points / sr).astype(int)
    bank = np.zeros((bands, n_fft // 2 + 1), dtype=np.float32)
    for b in range(bands):
        left, centre, right = bins[b], bins[b + 1], bins[b + 2]
        for k in range(left, centre):
            bank[b, k] = (k - left) / max(centre - left, 1)
        for k in range(centre, right):
            bank[b, k] = (right - k) / max(right - centre, 1)
    return bank


_BANK = None
_DCT = None
CEPSTRA = 13
PITCH_WEIGHT = 6.0          # pitch separates voices better than anything else in a short clip, so it counts for more


def speech_power(audio: np.ndarray, keep: float = 0.4) -> np.ndarray:
    """The power spectrum of the louder frames (the speech, not the pauses), with the room's noise taken out.

    The noise is estimated from the quietest frames of the same recording, so a hum or a hiss is not mistaken for part of the voice.
    """
    magnitude = np.abs(stft(audio))
    energy = (magnitude ** 2).sum(axis=1)
    quiet = np.argsort(energy)[: max(3, len(energy) // 7)]
    noise = (magnitude[quiet] ** 2).mean(axis=0)
    loud = magnitude[energy >= np.quantile(energy, 1 - keep)] ** 2
    return np.maximum(loud - noise[None, :], 0.02 * loud)


def pitch_hz(audio: np.ndarray, sr: int = SAMPLE_RATE) -> tuple[float, float]:
    """(median pitch, how steady it is) of the voiced parts, from autocorrelation. (0, 0) when there is no voiced speech."""
    frame, hop = 1024, 512
    lo, hi = int(sr / 400), int(sr / 70)                    # human voices: 70 to 400 Hz
    found = []
    energy_limit = np.quantile(np.abs(audio), 0.6) if audio.size else 0
    for start in range(0, max(len(audio) - frame, 0), hop):
        chunk = audio[start:start + frame].astype(np.float32)
        if np.abs(chunk).mean() < energy_limit * 0.7:
            continue
        chunk = chunk - chunk.mean()
        corr = np.correlate(chunk, chunk, mode="full")[frame - 1:]
        if corr[0] <= 0:
            continue
        lag = lo + int(np.argmax(corr[lo:hi]))
        if corr[lag] / corr[0] > 0.35:
            found.append(sr / lag)
    if len(found) < 3:
        return 0.0, 0.0
    return float(np.median(found)), float(np.std(found))


def voice_features(audio: np.ndarray) -> np.ndarray:
    """A fixed-length fingerprint of how a voice sounds: the average and spread of its mel-spectrum shape, plus pitch.

    This is a simple statistical signature, not a neural speaker model. It separates different voices well in clean
    conditions, but it can be fooled by a recording of the same person, so it is one factor, never the only one.
    """
    global _BANK, _DCT
    if _BANK is None:
        _BANK = mel_filterbank()
        k, n = np.arange(CEPSTRA + 1)[:, None], np.arange(_BANK.shape[0])[None, :]
        _DCT = np.cos(np.pi * k * (n + 0.5) / _BANK.shape[0]) * np.sqrt(2 / _BANK.shape[0])
    power = speech_power(audio)
    if len(power) < 4:
        return np.zeros(CEPSTRA + 1, dtype=np.float32)
    cepstra = np.log(power @ _BANK.T + 1e-8) @ _DCT.T       # mel cepstrum: the shape of the voice's spectrum
    median, _ = pitch_hz(audio)
    # c0 (loudness) is dropped; what is left is the average vocal-tract shape, plus the pitch
    return np.concatenate([cepstra.mean(axis=0)[1:], [PITCH_WEIGHT * np.log(max(median, 1.0))]]).astype(np.float32)
