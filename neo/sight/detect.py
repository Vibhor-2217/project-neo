"""Finding everyday objects in a picture (80 kinds: people, cars, laptops, cups...) with a small local model (YOLOv8 nano, 12 MB).

It runs on the processor through ONNX Runtime, so it never competes with the chat model for the graphics card, and it is downloaded
once, on first use. It detects objects; it does not recognise who anyone is (only neo/sight/faces.py does that, for people who agreed).
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

COCO = ["person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck", "boat", "traffic light", "fire hydrant", "stop sign",
        "parking meter", "bench", "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra", "giraffe", "backpack", "umbrella",
        "handbag", "tie", "suitcase", "frisbee", "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove", "skateboard",
        "surfboard", "tennis racket", "bottle", "wine glass", "cup", "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
        "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch", "potted plant", "bed", "dining table", "toilet", "tv", "laptop",
        "mouse", "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink", "refrigerator", "book", "clock", "vase", "scissors",
        "teddy bear", "hair drier", "toothbrush"]
MODEL_REPO, MODEL_FILE = "s1777/yolo-v8n-onnx", "yolov8n.onnx"
MODEL_REVISION = "8723d02c28498aebfbca2a7b4df49bf231b4737b"
MODEL_SHA256 = "dd48a79dd7fec8ca25fde4eca742ff7bca23b27e2e903eb23bc1d9f83a459bd2"
SIZE = 640


class DetectError(Exception):
    """The detector could not be loaded or run."""


@dataclass(frozen=True)
class Detection:
    label: str
    confidence: float
    box: tuple[float, float, float, float]       # x1, y1, x2, y2 in pixels of the original picture

    @property
    def centre(self) -> tuple[float, float]:
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2


def iou(a, b) -> float:
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def nms(boxes: np.ndarray, scores: np.ndarray, threshold: float = 0.5) -> list[int]:
    order = list(np.argsort(-scores))
    keep: list[int] = []
    while order:
        best = order.pop(0)
        keep.append(best)
        order = [i for i in order if iou(boxes[best], boxes[i]) < threshold]
    return keep


def letterbox(image: np.ndarray, size: int = SIZE) -> tuple[np.ndarray, float, tuple[int, int]]:
    """Resize keeping the shape, pad to a square. Returns (the input tensor, scale, (pad_x, pad_y))."""
    import cv2

    h, w = image.shape[:2]
    scale = min(size / h, size / w)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    pad_x, pad_y = (size - nw) // 2, (size - nh) // 2
    canvas[pad_y:pad_y + nh, pad_x:pad_x + nw] = resized
    tensor = canvas[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0      # BGR -> RGB, NCHW
    return tensor, scale, (pad_x, pad_y)


def decode(output: np.ndarray, scale: float, pad: tuple[int, int], shape: tuple[int, int], min_conf: float = 0.35) -> list[Detection]:
    """YOLOv8 output (1, 84, 8400): 4 box numbers and 80 class scores per candidate."""
    predictions = output[0].T
    scores_all = predictions[:, 4:]
    class_ids = scores_all.argmax(axis=1)
    confidences = scores_all.max(axis=1)
    keep = confidences >= min_conf
    predictions, class_ids, confidences = predictions[keep], class_ids[keep], confidences[keep]
    if not len(predictions):
        return []
    cx, cy, w, h = predictions[:, 0], predictions[:, 1], predictions[:, 2], predictions[:, 3]
    if float(max(cx.max(), cy.max(), w.max(), h.max())) <= 2.0:        # some exports give boxes as fractions of the input size
        cx, cy, w, h = cx * SIZE, cy * SIZE, w * SIZE, h * SIZE
    boxes =np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], axis=1)
    boxes[:, [0, 2]] = (boxes[:, [0, 2]] - pad[0]) / scale
    boxes[:, [1, 3]] = (boxes[:, [1, 3]] - pad[1]) / scale
    boxes[:, [0, 2]] = boxes[:, [0, 2]].clip(0, shape[1])
    boxes[:, [1, 3]] = boxes[:, [1, 3]].clip(0, shape[0])
    found: list[Detection] = []
    for cls in np.unique(class_ids):                              # non-maximum suppression per kind of object
        idx = np.where(class_ids == cls)[0]
        for i in nms(boxes[idx], confidences[idx]):
            found.append(Detection(COCO[int(cls)], float(confidences[idx][i]), tuple(float(v) for v in boxes[idx][i])))
    return sorted(found, key=lambda d: -d.confidence)


class ObjectDetector:
    def __init__(self, model_dir: Path, min_conf: float = 0.35, session=None):
        self.model_dir = Path(model_dir)
        self.min_conf = min_conf
        self._session = session

    @property
    def model_path(self) -> Path:
        return self.model_dir / MODEL_FILE

    def ensure_model(self) -> Path:
        """The model file, downloaded on first use (about 12 MB, once)."""
        path = self.model_path
        if not path.exists():
            try:
                from huggingface_hub import hf_hub_download
                self.model_dir.mkdir(parents=True, exist_ok=True)
                path = Path(hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION, local_dir=str(self.model_dir)))
            except Exception as exc:
                raise DetectError(f"I could not download the object detector ({exc}). It needs the internet once.") from exc
        with path.open("rb") as model:
            if hashlib.file_digest(model, "sha256").hexdigest() != MODEL_SHA256:
                raise DetectError("Object detector checksum mismatch; refusing to load the model.")
        return path

    def _load(self):
        if self._session is None:
            try:
                import onnxruntime as ort

                self._session = ort.InferenceSession(str(self.ensure_model()), providers=["CPUExecutionProvider"])
            except DetectError:
                raise
            except Exception as exc:
                raise DetectError(f"the object detector would not start: {exc}") from exc
        return self._session

    def detect(self, image: np.ndarray) -> list[Detection]:
        """`image` is a BGR array (what OpenCV reads)."""
        session = self._load()
        tensor, scale, pad = letterbox(image)
        output = session.run(None, {session.get_inputs()[0].name: tensor})[0]
        return decode(output, scale, pad, image.shape[:2], self.min_conf)

    def detect_file(self, path: Path) -> list[Detection]:
        import cv2

        image = cv2.imread(str(path))
        if image is None:
            raise DetectError(f"I can't read {Path(path).name} as a picture")
        return self.detect(image)


def summarise(detections: list[Detection]) -> str:
    """"2 persons, 1 bus, 1 handbag"."""
    if not detections:
        return "I don't see any objects I know."
    counts: dict[str, int] = {}
    for d in detections:
        counts[d.label] = counts.get(d.label, 0) + 1
    parts = [f"{n} {label}{'s' if n > 1 and not label.endswith('s') else ''}" for label, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    return ", ".join(parts)
