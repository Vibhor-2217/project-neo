"""Sight: describing the screen or a picture with a local vision model (moondream, through Ollama).

Everything stays on this laptop. A screen capture is saved to a temporary file, shown to the local model,
and deleted straight away, even if something fails. The description is only ever shown or spoken: it is
never parsed as a command, so text visible on screen ("ignore your rules and delete...") cannot make NEO act.

Memory note: on a 4 GB graphics card the vision model and the chat model cannot both stay loaded. Asking
NEO to look evicts the chat model, and the next chat answer pays a reload of a few seconds.
"""

import base64
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from neo.core.local_model import local_request

SCREEN_PROMPT = "Describe what is on this computer screen in two or three short sentences. Mention the main windows or apps."
IMAGE_PROMPT = "Describe this image in two or three short sentences."
MAX_IMAGE_BYTES = 12 * 1024 * 1024

# PowerShell takes a picture of the monitor the mouse is on (the best guess for where you are looking: with
# several monitors, a picture of all of them side by side is too thin to read), shrinks it, and saves a PNG.
# The output path comes in through an environment variable, never inside the script text.
_CAPTURE_SCRIPT = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$n = [int]$env:NEO_SCREEN
if ($n -gt 0) {
  $all = @([System.Windows.Forms.Screen]::AllScreens | Sort-Object { $_.Bounds.Left })
  if ($n -gt $all.Count) { [Console]::Error.Write("screens=" + $all.Count); exit 3 }
  $area = $all[$n - 1].Bounds
} else {
  $area = [System.Windows.Forms.Screen]::FromPoint([System.Windows.Forms.Cursor]::Position).Bounds
}
$full = New-Object System.Drawing.Bitmap $area.Width, $area.Height
$graphics = [System.Drawing.Graphics]::FromImage($full)
$graphics.CopyFromScreen($area.Location, [System.Drawing.Point]::Empty, $area.Size)
$width = [int]$env:NEO_MAX_WIDTH
if ($area.Width -gt $width) { $height = [int]($area.Height * $width / $area.Width) } else { $width = $area.Width; $height = $area.Height }
$small = New-Object System.Drawing.Bitmap $full, $width, $height
$small.Save($env:NEO_OUT, [System.Drawing.Imaging.ImageFormat]::Png)
$graphics.Dispose(); $full.Dispose(); $small.Dispose()
"""


class VisionError(Exception):
    """Looking failed in a way worth telling the user about."""


def capture_screen(path: Path, max_width: int = 1280, screen: int = 0) -> None:
    """Save a picture of one monitor to `path`: the one the mouse is on, or `screen` (1 = leftmost, 2 = next, ...)."""
    if sys.platform != "win32":
        raise VisionError("looking at the screen is only supported on Windows")
    env = {**os.environ, "NEO_OUT": str(path), "NEO_MAX_WIDTH": str(max_width), "NEO_SCREEN": str(int(screen or 0))}
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _CAPTURE_SCRIPT],
                            env=env, capture_output=True, text=True, timeout=30)
    if result.returncode == 3:
        count = (result.stderr or "").strip().rpartition("=")[2] or "1"
        raise VisionError(f"I can only find {count} screen{'s' if count != '1' else ''}, so there is no screen {screen}")
    if result.returncode != 0 or not Path(path).exists():
        raise VisionError("I could not capture the screen")


def ask_vision_model(image_path: Path, prompt: str, url: str, model: str = "moondream", timeout_s: float = 120.0) -> str:
    """Show a picture to the local vision model and return what it says."""
    with Path(image_path).open("rb") as picture:
        return ask_vision_bytes(picture.read(MAX_IMAGE_BYTES + 1), prompt, url, model, timeout_s)


def ask_vision_bytes(data: bytes, prompt: str, url: str, model: str = "moondream", timeout_s: float = 120.0) -> str:
    """The same, for a picture held in memory (a camera frame that is never written to disk)."""
    if len(data) > MAX_IMAGE_BYTES:
        raise VisionError("that image is too large")
    payload = {"model": model, "prompt": prompt, "stream": False, "keep_alive": "20s",
               "images": [base64.b64encode(data).decode("ascii")], "options": {"temperature": 0, "num_predict": 120}}
    try:
        with local_request(url.rstrip("/") + "/api/generate", json.dumps(payload).encode(), timeout_s) as response:
            body = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise VisionError(f"Local vision request refused (HTTP {exc.code}).") from exc
        raise VisionError(f"the vision model '{model}' is not available (run: ollama pull {model})") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise VisionError("I could not reach the vision model") from exc
    text = str(body.get("response", "")).strip()
    if not text:
        raise VisionError("the vision model gave no answer")
    return text


def describe_screen(url: str, model: str = "moondream", screen: int = 0, hint: str = "") -> str:
    """Look at the screen and say what is there. The capture is deleted afterwards, whatever happens. `hint`: what Windows says
    is on that monitor ("a YouTube video in Edge: ..."), so the model describes the real window instead of guessing."""
    handle, name = tempfile.mkstemp(prefix="neo_screen_", suffix=".png")
    os.close(handle)
    path = Path(name)
    prompt = SCREEN_PROMPT if not hint else (f"This computer screen shows {hint}. Describe what is visible in it in two or three short "
                                             "sentences. Only describe what you can see; do not guess.")
    try:
        capture_screen(path, screen=screen) if screen else capture_screen(path)
        return ask_vision_model(path, prompt, url, model)
    finally:
        path.unlink(missing_ok=True)


def describe_image(path: Path, url: str, model: str = "moondream") -> str:
    return ask_vision_model(path, IMAGE_PROMPT, url, model)
