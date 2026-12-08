"""The camera: off unless you turned it on, never saved, no recognition of anyone who has not agreed (docs/CAMERA_PRIVACY_DESIGN.md).

* `camera_enabled` in data/settings.json must be true, otherwise nothing here can run.
* Each use asks first unless the owner chose `camera_always_allowed`. The camera's own light and the dashboard light are on while it is open.
* A picture is looked at and dropped. The last one is shown on the dashboard for two minutes (memory only), others' faces blurred.
"""

from typing import Callable

import numpy as np


class CameraError(Exception):
    """The camera is off, busy, or could not be opened."""


def open_default_camera(index: int = 0) -> np.ndarray:
    """One frame from the camera, then the camera is released straight away."""
    import cv2

    capture = cv2.VideoCapture(index, cv2.CAP_DSHOW)
    try:
        if not capture.isOpened():
            raise CameraError("I can't open the camera. Another program may be using it, or it is blocked in Windows privacy settings")
        for _ in range(5):                                  # the first frames are often dark while the camera adjusts
            capture.read()
        ok, frame = capture.read()
        if not ok or frame is None:
            raise CameraError("the camera did not give me a picture")
        return frame
    finally:
        capture.release()


class Camera:
    def __init__(self, enabled: bool = False, grab: Callable[[], np.ndarray] = open_default_camera, indicator: Callable[[bool], None] | None = None,
                 audit=None, live: Callable[[], np.ndarray | None] | None = None, on_frame: Callable[[np.ndarray, str], None] | None = None):
        self.enabled = enabled
        self._grab = grab
        self._indicator = indicator or (lambda on: None)
        self.audit = audit
        self.live = live              # the watching camera's newest frame (the camera is already open), or None
        self.on_frame = on_frame      # shows the owner the picture that was taken (dashboard preview, faces of others blurred)
        self.active = False                                  # True only while the camera is actually open

    def snapshot(self, purpose: str = "a look") -> np.ndarray:
        if not self.enabled:
            raise CameraError("the camera is turned off. Turn it on with camera_enabled in data/settings.json")
        frame = self.live() if self.live is not None else None
        if frame is None:
            frame = self._open_and_grab()
        if self.audit:
            self.audit.record("camera", state="picture", purpose=str(purpose)[:40])
        if self.on_frame is not None:
            try:
                self.on_frame(frame, purpose)
            except Exception as exc:
                raise CameraError("Camera preview unavailable; no picture was published.") from exc
        return frame

    def _open_and_grab(self) -> np.ndarray:
        self.active = True
        self._indicator(True)
        if self.audit:
            self.audit.record("camera", state="open")
        try:
            return self._grab()
        finally:
            self.active = False
            self._indicator(False)
            if self.audit:
                self.audit.record("camera", state="closed")
