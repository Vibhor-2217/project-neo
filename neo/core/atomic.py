"""Writing a file so that a crash, a full disk or a second NEO process can never leave it half-written (P12).

Reads: the file being protected (only to copy it aside when it cannot be parsed).
Writes: `<file>` through a uniquely named temporary file in the same folder that is flushed to disk and then swapped in with one
os.replace; `<file>.damaged-<time>` when a file exists but cannot be read, so the next save does not silently destroy it.
"""

import os
import shutil
import tempfile
import time
from contextlib import suppress
from pathlib import Path


def write_text_atomic(path, text: str, encoding: str = "utf-8") -> None:
    """Replace the file's contents in one step: readers see either the old file or the new one, never a part."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)    # unique: two writers never share it
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:          # Windows: an antivirus or indexer has the old file open for a moment
                if attempt == 5:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise


def keep_damaged(path, audit=None) -> Path | None:
    """A file that exists but could not be parsed is copied aside before the store starts empty, so nothing is lost. Returns the copy."""
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return None
        target = path.with_name(f"{path.name}.damaged-{time.strftime('%Y%m%d-%H%M%S')}")
        if not target.exists():
            shutil.copy2(path, target)
    except OSError:
        return None
    if audit is not None:
        with suppress(Exception):
            audit.record("store_damaged", file=path.name, kept_as=target.name)
    return target
