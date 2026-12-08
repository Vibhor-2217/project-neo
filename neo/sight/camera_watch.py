"""Full-time camera: watching continuously (only when the owner turned it on), remembering where everyday things were last seen,
noticing who is here, and keeping the last picture for the dashboard.

How it stays private (docs/CAMERA_PRIVACY_DESIGN.md):
* The camera is held open only while watching, so the camera's own light is on the whole time; the HUD light is on too.
* A frame is looked at about every two seconds, turned into events (label, coarse place, time) and dropped. No video, no frames on disk.
* Faces: enrolled people are named; anyone else is only "someone I don't know" for 60 seconds, never stored, and blurred in previews.
* The last picture shown on the dashboard lives in memory for two minutes, then it is gone.
"""

from __future__ import annotations

import base64
import threading
import time
from typing import Callable

import numpy as np

from neo.sight.visual_memory import StoreLocked, place_of
from neo.sight.camera import CameraError

BYSTANDER_SECONDS = 60
HERE_SECONDS = 15


class Preview:
    """The last picture NEO took, for the owner to see on the dashboard. RAM only, expires on its own."""

    def __init__(self, seconds: float = 120, now: Callable[[], float] = time.time):
        self.seconds, self.now = seconds, now
        self._item: dict | None = None
        self._lock = threading.Lock()
        self._generation = 0
        self._expiry: threading.Timer | None = None

    def _expire(self, generation):
        with self._lock:
            if generation == self._generation:
                self._item = self._expiry = None

    def put(self, frame: np.ndarray, source: str, note: str = "") -> None:
        import cv2
        ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            with self._lock:
                if self._expiry is not None:
                    self._expiry.cancel()
                self._generation += 1
                self._item = {"jpeg": data.tobytes(), "at": self.now(), "source": source, "note": note, "id": str(self._generation)}
                self._expiry = threading.Timer(self.seconds, self._expire, args=(self._generation,))
                self._expiry.daemon = True
                self._expiry.start()
        else:
            self.clear()
            raise ValueError("Camera preview could not be encoded.")

    def get(self, seen: str = "") -> dict | None:
        with self._lock:
            if self._item is None or self.now() - self._item["at"] >= self.seconds:
                self._item = None
                return None
            item = dict(self._item)
        age = self.now() - item["at"]
        result = {"id": item["id"], "age_s": round(age, 1), "remaining_ms": max(0, int((self.seconds-age)*1000)),
                  "source": item["source"], "note": item["note"]}
        if seen != item["id"]:
            result["image"] = "data:image/jpeg;base64," + base64.b64encode(item["jpeg"]).decode("ascii")
        return result

    def clear(self) -> None:
        with self._lock:
            if self._expiry is not None:
                self._expiry.cancel()
                self._expiry = None
            self._item = None


def redact(frame: np.ndarray, faces, people) -> tuple[np.ndarray, list[str], int]:
    """Return a displayable picture only if face detection succeeded."""
    from neo.sight.faces import FaceError, blur
    if faces is None or not faces.available():
        raise FaceError("Camera preview withheld: face detection unavailable.")
    found = faces.detect(frame)
    try:
        known = people.store.load() if people is not None else {}
    except StoreLocked:
        known = {}
    names, hide = [], []
    for face in found:
        name = None
        if known:
            try:
                name, _ = people.identify(faces.embed(frame, face), known)
            except Exception:
                name = None
        (names.append(name) if name else hide.append(face.box))
    return (blur(frame, hide) if hide else frame), names, len(hide)


def open_capture(index: int = 0):
    import cv2
    capture = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    if not capture.isOpened():
        capture.release()
        return None
    return capture


class CameraWatch:
    def __init__(self, detector=None, faces=None, people=None, sightings=None, indicator: Callable[[bool], None] | None = None,
                 audit=None, interval: float = 2.0, now: Callable[[], float] = time.time, opener: Callable[[], object] = open_capture):
        self.detector, self.faces, self.people, self.sightings = detector, faces, people, sightings
        self.indicator, self.audit, self.interval, self.now, self.opener = indicator or (lambda on: None), audit, interval, now, opener
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._frame_at = 0.0
        self._paused_until = 0.0
        self._known: dict[str, float] = {}
        self._unknown_at = float("-inf")
        self._last_face_check = float("-inf")
        self.state = "off"                     # off, starting, watching, paused, busy
        self.processed = 0

    # ---- control ---------------------------------------------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if self.running:
            return False
        self._stop.clear()
        self.state = "starting"
        self._thread = threading.Thread(target=self._loop, name="camera-watch", daemon=True)
        self._thread.start()
        self._log("camera_watch", state="start")
        return True

    def stop(self) -> bool:
        was = self.running
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
        if self.running:
            raise CameraError("Stop requested; camera release has not been confirmed.")
        self._thread = None
        self.state = "off"
        with self._lock:
            self._frame = None
        if self.sightings is not None:
            try:
                self.sightings.flush()
            except Exception:
                pass
        if was:
            self._log("camera_watch", state="stop")
        return was

    def pause(self, seconds: float) -> None:
        self._paused_until = self.now() + max(0.0, float(seconds))
        self._log("camera_watch", state="pause", seconds=int(seconds))

    def resume(self) -> None:
        self._paused_until = 0.0

    @property
    def paused(self) -> bool:
        return self.now() < self._paused_until

    # ---- what it knows right now --------------------------------------------------------------------------------------------------
    def latest_frame(self, max_age: float = 3.0) -> np.ndarray | None:
        with self._lock:
            if self.paused or self._stop.is_set() or self._frame is None or self.now() - self._frame_at > max_age:
                return None
            return self._frame.copy()

    def snapshot_frame(self) -> np.ndarray | None:
        if self.paused:
            raise CameraError("The camera is paused. Resume it before requesting a picture.")
        if not self.running:
            return None
        frame = self.latest_frame()
        if frame is None:
            raise CameraError("Watching has not supplied a fresh frame; no second camera was opened.")
        return frame

    def bystander_present(self) -> bool:
        now = self.now()
        return self.running and (self.paused or self.state == "busy" or now - self._last_face_check >= HERE_SECONDS
                                 or now - self._unknown_at < BYSTANDER_SECONDS)

    def clear_presence(self) -> None:
        with self._lock:
            self._known.clear()
            self._unknown_at = self._last_face_check = float("-inf")

    def who_is_here(self) -> tuple[list[str], bool]:
        t = self.now()
        with self._lock:
            return sorted(n for n, at in self._known.items() if t - at < HERE_SECONDS), t - self._unknown_at < HERE_SECONDS

    def status(self) -> str:
        if not self.running:
            return "The camera is not watching."
        if self.paused:
            return f"Watching is paused for {int((self._paused_until - self.now()) / 60) + 1} more minutes; the camera is closed."
        if self.state == "busy":
            return "I want to watch, but the camera is busy or blocked (another app, or Windows privacy settings). I'll keep trying."
        return f"Watching: one look every {self.interval:g} seconds, {self.processed} so far. Nothing is recorded; the light stays on."

    # ---- the work -----------------------------------------------------------------------------------------------------------------
    def process(self, frame: np.ndarray) -> None:
        """Turn one frame into events, then forget the frame. Public so tests can feed frames."""
        height, width = frame.shape[:2]
        t = self.now()
        if self.detector is not None and self.sightings is not None:
            try:
                for found in self.detector.detect(frame):
                    if found.label != "person" and found.confidence >= 0.45:
                        self.sightings.note("object", found.label, place_of(found.box, width, height))
            except Exception:
                pass
        if self.faces is None or not self.faces.available():
            self._last_face_check = float("-inf")
        else:
            try:
                known = self.people.store.load() if self.people is not None else {}
            except StoreLocked:
                known = {}
            try:
                for face in self.faces.detect(frame):
                    name = self.people.identify(self.faces.embed(frame, face), known)[0] if known else None
                    if name:
                        with self._lock:
                            self._known[name] = t
                        if self.sightings is not None:
                            x, y, w, h = face.box
                            self.sightings.note("person", name, place_of((x, y, x + w, y + h), width, height))
                    else:
                        self._unknown_at = t           # a count and a time; nothing about the face is kept
                self._last_face_check = t
            except Exception as exc:
                self._last_face_check = float("-inf")
                self._log("camera_presence_unavailable", error=type(exc).__name__)
        self.processed += 1

    def _loop(self) -> None:
        capture, last_look = None, 0.0
        try:
            while not self._stop.is_set():
                if self.paused:
                    if capture is not None:
                        capture.release()
                        capture = None
                        self.indicator(False)
                    self.state = "paused"
                    self._stop.wait(1.0)
                    continue
                if capture is None:
                    capture = self.opener()
                    if capture is None:
                        self.state = "busy"
                        self._stop.wait(10.0)
                        continue
                    self.indicator(True)
                    self.state = "watching"
                ok, frame = capture.read()
                if not ok or frame is None:
                    capture.release()
                    capture = None
                    self.indicator(False)
                    self._stop.wait(2.0)
                    continue
                with self._lock:
                    self._frame, self._frame_at = frame, self.now()
                if self.now() - last_look >= self.interval:
                    last_look = self.now()
                    self.process(frame)
                self._stop.wait(0.05)
        finally:
            if capture is not None:
                capture.release()
            self.indicator(False)

    def _log(self, event: str, **data) -> None:
        if self.audit is not None:
            try:
                self.audit.record(event, **data)
            except Exception:
                pass
