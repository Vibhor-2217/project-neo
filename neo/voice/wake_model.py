"""V1.2: an acoustic "Hey NEO" detector. It listens to the sound itself, so it does not depend on Whisper writing something NEO-like
("Anya", "In you", "Peer Neil" were all missed on 29 Nov).

openWakeWord's two feature models (a mel spectrogram, then Google's speech embedding: 96 numbers every 80 ms) turn audio into
features. On top sits a small network trained here for "Hey NEO" (`python -m neo.voice.wake_train`), stored as plain numbers in
models/openwakeword/hey_neo.npz (no pickle, nothing that can run code). Everything runs on the CPU, about 25 ms per sentence.
"""

from pathlib import Path

import numpy as np

MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "openwakeword"
WINDOW_FRAMES = 16          # 16 embedding frames = the last 1.28 s of a 2 s window
SR = 16000


class WakeModel:
    def __init__(self, layers: list[tuple[np.ndarray, np.ndarray]], threshold: float, features=None, info: dict | None = None):
        self.layers = layers
        self.threshold = float(threshold)
        self.info = info or {}
        self._features = features

    # ---- loading ------------------------------------------------------------------------------------------------
    @staticmethod
    def feature_extractor(model_dir: Path = MODEL_DIR):
        from openwakeword.utils import AudioFeatures
        return AudioFeatures(str(Path(model_dir) / "melspectrogram.onnx"), str(Path(model_dir) / "embedding_model.onnx"),
                             inference_framework="onnx")

    @classmethod
    def load(cls, model_dir: Path = MODEL_DIR) -> "WakeModel | None":
        """The trained detector, or None if it (or openWakeWord) is missing: NEO then wakes on the words alone, as before."""
        path = Path(model_dir) / "hey_neo.npz"
        if not path.is_file():
            return None
        try:
            data = np.load(path, allow_pickle=False)
            count = int(data["layers"])
            layers = [(data[f"w{i}"], data[f"b{i}"]) for i in range(count)]
            info = {k[5:]: data[k].item() for k in data.files if k.startswith("info_")}
            return cls(layers, float(data["threshold"]), cls.feature_extractor(model_dir), info)
        except Exception:
            return None

    def save(self, path: Path) -> None:
        arrays = {"layers": np.array(len(self.layers)), "threshold": np.array(self.threshold)}
        for i, (w, b) in enumerate(self.layers):
            arrays[f"w{i}"], arrays[f"b{i}"] = w.astype(np.float32), b.astype(np.float32)
        for key, value in self.info.items():
            arrays[f"info_{key}"] = np.array(value)
        np.savez(path, **arrays)

    # ---- scoring ------------------------------------------------------------------------------------------------
    def probability(self, windows: np.ndarray) -> np.ndarray:
        """windows: (n, 16, 96) embeddings -> (n,) probability that each window ends with "Hey NEO"."""
        x = windows.reshape(len(windows), -1).astype(np.float32)
        for i, (w, b) in enumerate(self.layers):
            x = x @ w + b
            if i < len(self.layers) - 1:
                x = np.maximum(x, 0.0)
        return 1.0 / (1.0 + np.exp(-x[:, 0]))

    def embeddings(self, clips: np.ndarray) -> np.ndarray:
        """(n, samples) float audio at 16 kHz -> (n, frames, 96)."""
        pcm = (np.clip(clips, -1.0, 1.0) * 32767).astype(np.int16)
        extra = (-pcm.shape[1]) % 1280                 # whole 80 ms frames: openWakeWord's batch code breaks on other lengths
        if extra:
            pcm = np.pad(pcm, ((0, 0), (0, extra)))
        return self._features.embed_clips(pcm, batch_size=min(64, len(pcm)))

    def score(self, audio: np.ndarray, seconds: float = 3.0, start_s: float = 1.4) -> float:
        """The highest chance that the sentence STARTS with "Hey NEO": only windows ending within `start_s` of the first sound
        count, so "open project NEO" (the name later in the sentence) does not wake NEO."""
        if self._features is None or audio is None or len(audio) == 0:
            return 0.0
        audio = np.asarray(audio, dtype=np.float32)[: int(seconds * SR)]
        envelope = np.abs(audio)
        loud = np.flatnonzero(envelope > max(0.02, 0.15 * envelope.max()))
        onset = int(loud[0]) if len(loud) else 0
        lead = int(1.0 * SR)
        audio = np.concatenate([np.zeros(lead, np.float32), audio, np.zeros(int(0.3 * SR), np.float32)])
        frames = self.embeddings(audio[None, :])[0]
        if len(frames) < WINDOW_FRAMES:
            return 0.0
        last = (lead + onset + int(start_s * SR) - 12160) // 1280      # the k-th embedding covers audio up to ~12160 + 1280 k
        ends = range(WINDOW_FRAMES - 1, min(len(frames), max(WINDOW_FRAMES, last + 1)))
        windows = np.stack([frames[j - WINDOW_FRAMES + 1:j + 1] for j in ends])
        return float(self.probability(windows).max())

    def heard(self, audio: np.ndarray) -> tuple[bool, float]:
        value = self.score(audio)
        return value >= self.threshold, value


def spoken_seconds(audio: np.ndarray) -> float:
    """From the first to the last loud moment: how long the person actually spoke (the recording also holds the silence after)."""
    audio = np.asarray(audio, dtype=np.float32)
    if audio.size == 0:
        return 0.0
    hop = SR // 100
    frames = np.sqrt(np.mean(audio[: len(audio) // hop * hop].reshape(-1, hop) ** 2, axis=1)) if len(audio) >= hop else np.zeros(1)
    loud = np.flatnonzero(frames > max(0.01, 0.12 * frames.max()))
    return float((loud[-1] - loud[0] + 1) / 100) if len(loud) else 0.0
