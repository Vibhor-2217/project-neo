"""OCR: reading the text that is inside pictures, the screen and scanned PDFs.

Uses the OCR engine built into Windows (Windows.Media.Ocr), driven through PowerShell. There is nothing to
download and nothing leaves this laptop. It reads in the languages of your Windows profile.

The text that comes back is only ever shown or spoken, never run as a command, so a screen or a scan that says
"ignore your rules and delete everything" changes nothing. File paths reach PowerShell through environment
variables, never inside the script text.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

PAGE_MARK = "<<<NEO-PAGE>>>"
OCR_SCREEN_WIDTH = 3840          # OCR needs real detail: a 1280-wide picture is far too small to read small text
MAX_PDF_PAGES = 8                # a spoken request should not spend a minute on a 200-page file


class OcrError(Exception):
    """Reading the text failed in a way worth telling the user about."""


# Everything shared by the scripts: load the Windows Runtime types, and a helper to wait for their async calls.
_PRELUDE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Media.Ocr, ContentType = WindowsRuntime]
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$asTaskOperation = ($methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$asTaskAction = ($methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function Await($operation, $type) {
    $task = $asTaskOperation.MakeGenericMethod($type).Invoke($null, @($operation))
    $null = $task.Wait(-1)
    $task.Result
}
function AwaitAction($action) {
    $task = $asTaskAction.Invoke($null, @($action))
    $null = $task.Wait(-1)
}
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) { throw 'NO-OCR-LANGUAGE' }
function ReadStream($stream) {
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $result.Lines | ForEach-Object { Write-Output $_.Text }
}
"""

_IMAGE_SCRIPT = _PRELUDE + r"""
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:NEO_OCR_FILE)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
ReadStream $stream
"""

_PDF_SCRIPT = _PRELUDE + r"""
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
$null = [Windows.Data.Pdf.PdfPageRenderOptions, Windows.Data.Pdf, ContentType = WindowsRuntime]
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:NEO_OCR_FILE)) ([Windows.Storage.StorageFile])
$document = Await ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
$pages = [Math]::Min([int]$document.PageCount, [int]$env:NEO_OCR_PAGES)
for ($i = 0; $i -lt $pages; $i++) {
    $page = $document.GetPage($i)
    $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $options = New-Object Windows.Data.Pdf.PdfPageRenderOptions
    $options.DestinationWidth = [uint32]2000
    AwaitAction ($page.RenderToStreamAsync($stream, $options))
    Write-Output '<<<NEO-PAGE>>>'
    ReadStream $stream
    $stream.Dispose(); $page.Dispose()
}
"""


def _run(script: str, path: Path, extra_env: dict[str, str] | None = None, timeout: int = 90) -> str:
    if sys.platform != "win32":
        raise OcrError("reading text from pictures is only supported on Windows")
    env = {**os.environ, "NEO_OCR_FILE": str(Path(path).resolve()), **(extra_env or {})}
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                                env=env, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise OcrError("reading that took too long") from exc
    if result.returncode != 0:
        if "NO-OCR-LANGUAGE" in result.stderr:
            raise OcrError("Windows has no OCR language installed: add one in Settings, Time and language, Language")
        raise OcrError("I could not read the text in that")
    return result.stdout


def _clean(raw: str) -> str:
    lines = [line.rstrip() for line in raw.replace("\r\n", "\n").split("\n")]
    return "\n".join(line for line in lines if line.strip()).strip()


def ocr_image(path: Path) -> str:
    """All the text in a picture file (png, jpg, bmp, gif, tiff), one line per line of text. Empty if none."""
    if not Path(path).is_file():
        raise OcrError("that picture does not exist")
    return _clean(_run(_IMAGE_SCRIPT, path))


def ocr_pdf(path: Path, max_pages: int = MAX_PDF_PAGES) -> str:
    """The text of a scanned PDF: each page is drawn as a picture and read. Pages are separated by a blank line."""
    if not Path(path).is_file():
        raise OcrError("that file does not exist")
    raw = _run(_PDF_SCRIPT, path, {"NEO_OCR_PAGES": str(max_pages)}, timeout=180)
    pages = [_clean(page) for page in raw.split(PAGE_MARK)]
    return "\n\n".join(page for page in pages if page)


def ocr_screen() -> str:
    """The text on the monitor the mouse is on, at full resolution. The capture is deleted afterwards, always."""
    from neo import vision

    handle, name = tempfile.mkstemp(prefix="neo_ocr_", suffix=".png")
    os.close(handle)
    path = Path(name)
    try:
        try:
            vision.capture_screen(path, max_width=OCR_SCREEN_WIDTH)
        except vision.VisionError as exc:
            raise OcrError(str(exc)) from exc
        return ocr_image(path)
    finally:
        path.unlink(missing_ok=True)
