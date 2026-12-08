"""On-device faces: find faces (OpenCV YuNet), turn an enrolled person's face into a template (OpenCV SFace), blur everyone else.

Privacy rules (docs/CAMERA_PRIVACY_DESIGN.md): models are pinned by SHA-256 and run on the processor; nothing here touches the network
or the disk except reading the two model files. A template is 128 numbers, not a picture, and only `PeopleRegistry.enrol` keeps one.
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

MODELS = {
    "detector": ("face_detection_yunet_2023mar.onnx", "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "recogniser": ("face_recognition_sface_2021dec.onnx", "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}
MATCH_THRESHOLD = 0.40        # SFace cosine similarity; OpenCV suggests 0.363, a little stricter means fewer wrong names


class FaceError(Exception):
    """The face models are missing, altered, or could not run."""


@dataclass(frozen=True)
class Face:
    box: tuple[int, int, int, int]     # x, y, width, height
    score: float
    row: np.ndarray                    # YuNet's raw row (box + 5 landmarks + score), needed to align the face


def _verified(folder: Path, key: str) -> Path:
    name, digest = MODELS[key]
    path = Path(folder) / name
    if not path.is_file():
        raise FaceError(f"the face model {name} is missing from {folder}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise FaceError(f"the face model {name} does not match its pinned checksum, so I won't load it")
    return path


class FaceEngine:
    def __init__(self, folder: Path, min_score: float = 0.8):
        self.folder, self.min_score = Path(folder), min_score
        self._detector = self._recogniser = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return all((self.folder / name).is_file() for name, _ in MODELS.values())

    def _load(self):
        if self._detector is None:
            import cv2
            detector = cv2.FaceDetectorYN.create(str(_verified(self.folder, "detector")), "", (320, 320), self.min_score)
            self._recogniser = cv2.FaceRecognizerSF.create(str(_verified(self.folder, "recogniser")), "")
            self._detector = detector

    def detect(self, frame: np.ndarray) -> list[Face]:
        with self._lock:
            self._load()
            h, w = frame.shape[:2]
            self._detector.setInputSize((w, h))
            _, rows = self._detector.detect(frame)
            if rows is None:
                return []
            return [Face(tuple(int(v) for v in row[:4]), float(row[-1]), row.copy()) for row in rows]

    def embed(self, frame: np.ndarray, face: Face) -> np.ndarray:
        with self._lock:
            self._load()
            aligned = self._recogniser.alignCrop(frame, face.row)
            vector = self._recogniser.feature(aligned).flatten().astype(np.float32)
        return vector / (np.linalg.norm(vector) or 1.0)


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    a, b = np.asarray(a, np.float32), np.asarray(b, np.float32)
    return float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) or 1.0))


def blur(frame: np.ndarray, boxes, margin: float = 0.25) -> np.ndarray:
    """A copy with each box pixelated beyond recognition (a coarse mosaic, then blurred), boxes grown a little to cover hair and chin."""
    import cv2
    out = frame.copy()
    h, w = out.shape[:2]
    for x, y, bw, bh in boxes:
        mx, my = int(bw * margin), int(bh * margin)
        x1, y1, x2, y2 = max(0, x - mx), max(0, y - my), min(w, x + bw + mx), min(h, y + bh + my)
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        region = out[y1:y2, x1:x2]
        small = cv2.resize(region, (max(1, (x2 - x1) // 16), max(1, (y2 - y1) // 16)), interpolation=cv2.INTER_LINEAR)
        out[y1:y2, x1:x2] = cv2.GaussianBlur(cv2.resize(small, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST), (0, 0), 3)
    return out
