"""The shared helpers the assistant tools use, gathered in one object.

Tools receive it instead of reaching for globals, so tests can replace the clock, the clipboard,
the machine status and the language model with fakes.
"""

import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from neo import ocr, vision
from neo.config import Settings
from neo.facts import FactStore
from neo.jobs import JobTracker
from neo.scheduler import Scheduler
from neo.system_info import Status, collect_status


def read_clipboard() -> str:
    """The text currently on the clipboard (Windows)."""
    if sys.platform != "win32":
        return ""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Get-Clipboard -Raw"],
        capture_output=True, text=True, encoding="utf-8", timeout=6)
    return result.stdout.strip()


@dataclass
class Services:
    settings: Settings
    facts: FactStore
    tracker: JobTracker
    scheduler: Scheduler | None = None
    llm: object | None = None                       # an OllamaBrain, or None when running without a model
    now: Callable[[], datetime] = datetime.now
    clipboard: Callable[[], str] = read_clipboard
    status: Callable[[], Status] = field(default=None)
    look_at_screen: Callable[[], str] = field(default=None)          # describes the screen
    look_at_image: Callable[[Path], str] = field(default=None)       # describes a picture file
    read_screen: Callable[[], str] = field(default=None)             # OCR: the text on the screen
    read_image: Callable[[Path], str] = field(default=None)          # OCR: the text in a picture file

    def __post_init__(self):
        url = self.settings.ollama_url
        if self.read_screen is None:
            self.read_screen = ocr.ocr_screen
        if self.read_image is None:
            self.read_image = ocr.ocr_image
        if self.status is None:
            self.status = lambda: collect_status(url)
        if self.look_at_screen is None:
            self.look_at_screen = lambda screen=0, hint="": vision.describe_screen(url, self.settings.vision_model, screen, hint)
        if self.look_at_image is None:
            self.look_at_image = lambda path: vision.describe_image(path, url, self.settings.vision_model)

    @property
    def address(self) -> str | None:
        """How NEO addresses you: "sir", "boss", your name. Set by "call me boss"."""
        return self.facts.profile("address") or self.settings.address_as
