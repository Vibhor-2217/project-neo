"""Understanding documents, charts and video.

Documents: what kind of document is it (invoice, receipt, resume, form...) and the facts in it (dates, amounts, emails), found by
patterns on the text (read by the existing reader and OCR), so it works on text PDFs, Word files and scans.
Charts: the words in a chart (title, axis labels, legend) read by OCR, plus the local vision model's description when it is running.
Video: a handful of frames across the clip, each checked for objects and text, with the objects followed from frame to frame.
Text read from any of these is data. It is shown, never acted on.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from neo.sight.detect import ObjectDetector, summarise
from neo.sight.track import Tracker

DOC_KINDS = [
    ("invoice", r"\b(invoice|bill to|amount due|due date|invoice (?:no|number|#))\b"),
    ("receipt", r"\b(receipt|thank you for your purchase|subtotal|cashier|change due|paid by)\b"),
    ("resume", r"\b(curriculum vitae|resume|work experience|education|skills|objective|projects)\b"),
    ("contract", r"\b(agreement|hereinafter|party of the|terms and conditions|governing law|witnesseth|confidential)\b"),
    ("form", r"\b(please fill|fields marked|signature|date of birth|applicant|mandatory|declaration)\b"),
    ("bank statement", r"\b(statement of account|opening balance|closing balance|debit|credit|transaction date)\b"),
    ("ticket", r"\b(boarding pass|ticket|seat|gate|departure|arrival|pnr)\b"),
    ("payslip", r"\b(payslip|salary slip|gross pay|net pay|deductions|basic pay|ctc)\b"),
    ("letter", r"\b(dear |sincerely|yours faithfully|regards,|to whom it may concern)\b"),
]
MONEY = re.compile(r"(?:₹|rs\.?|inr|usd|\$|€|£)\s?\d[\d,]*(?:\.\d{1,2})?|\b\d[\d,]*(?:\.\d{2})\s?(?:usd|inr|eur|rs)\b", re.I)
DATE = re.compile(r"\b(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s\d{2,4}|"
                  r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s\d{1,2},?\s\d{4})\b", re.I)
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
PHONE = re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s-]?)?(?:\d[\s-]?){9,11}(?!\d)")
ID_LIKE = re.compile(r"\b(?:invoice|bill|order|ref|reference|pnr|account|a/c)\s*(?:no\.?|number|#|:)?\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/]{4,})", re.I)


@dataclass
class DocumentFacts:
    kind: str
    dates: list[str] = field(default_factory=list)
    amounts: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    words: int = 0

    def sentence(self) -> str:
        parts = [f"This looks like a {self.kind}." if self.kind != "document" else "I can't tell what kind of document this is."]
        if self.dates:
            parts.append(f"Dates: {', '.join(self.dates[:3])}.")
        if self.amounts:
            parts.append(f"Amounts: {', '.join(self.amounts[:4])}.")
        if self.references:
            parts.append(f"Reference: {self.references[0]}.")
        if self.emails:
            parts.append(f"Email: {self.emails[0]}.")
        return " ".join(parts)


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i.strip() for i in items if i.strip()))


def understand_text(text: str) -> DocumentFacts:
    """The kind of document and its main facts, from its text. The best-matching kind wins; no match is just "document"."""
    low = text.lower()
    scores = [(len(re.findall(pattern, low)), kind) for kind, pattern in DOC_KINDS]
    best, kind = max(scores)
    return DocumentFacts(kind if best >= 2 else "document", _unique(DATE.findall(text)), _unique(MONEY.findall(text)),
                         _unique(EMAIL.findall(text)), _unique([p.strip() for p in PHONE.findall(text) if len(re.sub(r"\D", "", p)) >= 10]),
                         _unique(ID_LIKE.findall(text)), len(text.split()))


# ---- charts -----------------------------------------------------------------------------------------------------------------------

CHART_PROMPT = "This is a chart. Say what kind of chart it is, what it shows, and which value is highest, in two short sentences."


@dataclass
class ChartReading:
    text_found: list[str]
    description: str = ""

    def sentence(self) -> str:
        words = ", ".join(self.text_found[:10]) if self.text_found else "no readable words"
        base = f"The words on the chart are: {words}."
        if not self.description:
            return base + " (The picture model is not running, so I can only read the words.)"
        # measured: the small model names the kind of chart correctly but got the tallest bar wrong, so values are marked as unverified
        return f"The picture model says: {self.description.strip()} It can be wrong about the numbers. {base}"


def read_chart(path: Path, ocr, describe=None) -> ChartReading:
    """`ocr(path)` returns the text in the picture; `describe(path, prompt)` is the vision model (optional, may fail)."""
    words = [line.strip() for line in str(ocr(path)).splitlines() if line.strip()]
    description = ""
    if describe is not None:
        try:
            description = describe(path, CHART_PROMPT)
        except Exception:
            description = ""
    return ChartReading(words, description)


# ---- video ------------------------------------------------------------------------------------------------------------------------

@dataclass
class VideoSummary:
    seconds: float
    frames_checked: int
    objects: str
    movements: list[str]
    text: list[str]

    def sentence(self) -> str:
        parts = [f"The video is {self.seconds:.0f} seconds long. I checked {self.frames_checked} frames."]
        parts.append(f"I saw: {self.objects}.")
        if self.movements:
            parts.append(self.movements[0].capitalize() + ".")
        if self.text:
            parts.append(f"Text on screen: {', '.join(self.text[:4])}.")
        return " ".join(parts)


def summarise_video(path: Path, detector: ObjectDetector, frames: int = 8, ocr_frame=None) -> VideoSummary:
    """Look at evenly spaced frames. Objects are counted by the most seen in any one frame, and followed between frames."""
    import cv2

    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        raise ValueError(f"I can't open {Path(path).name} as a video")
    try:
        total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = capture.get(cv2.CAP_PROP_FPS) or 25.0
        picks = sorted({int(i * max(total - 1, 0) / max(frames - 1, 1)) for i in range(frames)}) if total > 0 else []
        tracker, peak, texts = Tracker(max_gap=3), {}, []
        for index in picks:
            capture.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = capture.read()
            if not ok:
                continue
            detections = detector.detect(frame)
            tracker.update(detections)
            counts: dict[str, int] = {}
            for d in detections:
                counts[d.label] = counts.get(d.label, 0) + 1
            for label, n in counts.items():
                peak[label] = max(peak.get(label, 0), n)
            if ocr_frame is not None:
                try:
                    texts += [t for t in str(ocr_frame(frame)).splitlines() if t.strip()]
                except Exception:
                    pass
        objects = ", ".join(f"{n} {label}{'s' if n > 1 else ''}" for label, n in sorted(peak.items(), key=lambda kv: -kv[1])) or "no objects I know"
        return VideoSummary(total / fps, len(picks), objects, tracker.describe(), list(dict.fromkeys(texts)))
    finally:
        capture.release()
