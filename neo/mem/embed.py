"""Turning text into vectors, so memory can be searched by meaning ("who is my boss?" finds "my manager is Priya").

`FastEmbedEmbedder` runs a small model (BAAI/bge-small-en-v1.5, about 70 MB) on the CPU through ONNX, so it never competes with
the chat model for the GPU. It loads lazily, because the first load takes about 12 seconds, and memory falls back to keyword
search until it is ready. `HashingEmbedder` needs nothing: it is the offline fallback and what the tests use.
"""

import hashlib
import re
import threading
from pathlib import Path

import numpy as np


def _normalise(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


class HashingEmbedder:
    """Character trigrams and words hashed into a fixed number of buckets. Similar spellings give similar vectors."""

    name = "hashing"
    threshold = 0.42               # cosine above this counts as "about the same thing"
    ready = True

    def __init__(self, dim: int = 512):
        self.dim = dim

    def warm_up(self) -> None:
        pass

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            words = re.findall(r"[a-z0-9']+", text.lower())
            grams = [f" {w} " for w in words]
            for w in words:
                padded = f"  {w}  "
                grams += [padded[i:i + 3] for i in range(len(padded) - 2)]
            for gram in grams:
                digest = hashlib.md5(gram.encode("utf-8"), usedforsecurity=False).digest()
                index = int.from_bytes(digest[:4], "little") % self.dim
                out[row, index] += 1.0 if digest[4] & 1 else -1.0      # signed hashing: unrelated texts average out to zero
        return _normalise(out)


class FastEmbedEmbedder:
    name = "bge-small-en-v1.5"
    threshold = 0.62               # measured: related sentences about 0.73, unrelated about 0.49

    def __init__(self, cache_dir: Path | str, model: str = "BAAI/bge-small-en-v1.5"):
        self.cache_dir = str(cache_dir)
        self.model_name = model
        self._model = None
        self._lock = threading.Lock()
        self._failed = False

    @property
    def ready(self) -> bool:
        return self._model is not None

    def warm_up(self) -> None:
        """Load the model (about 12 s the first time, downloading it once). Safe to call from a background thread."""
        with self._lock:
            if self._model is not None or self._failed:
                return
            try:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(self.model_name, cache_dir=self.cache_dir)
            except Exception:
                self._failed = True            # no network or no package: memory keeps using keyword search

    def embed(self, texts: list[str]) -> np.ndarray:
        if self._model is None:
            raise RuntimeError("the embedding model is not loaded")
        vectors = np.array(list(self._model.embed(texts)), dtype=np.float32)
        return _normalise(vectors)


def default_embedder(cache_dir: Path | str):
    return FastEmbedEmbedder(cache_dir)
