"""Reading text out of documents: plain text, Word (.docx) and PDF.

Word files are read with the standard library (a .docx is a zip of XML). PDFs need `pypdf`.
Only the text is read: nothing in a document is ever executed or followed.
"""

import zipfile
from pathlib import Path
from xml.etree import ElementTree

MAX_DOCX_XML_BYTES = 30 * 1024 * 1024    # refuse a "zip bomb" that expands to something absurd
TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".jsonl", ".log", ".py", ".ini", ".cfg", ".yaml", ".yml", ".rtf", ""}
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocumentError(Exception):
    """The document could not be read."""


def _read_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise DocumentError("that Word file is too large to read")
            root = ElementTree.fromstring(archive.read(info))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise DocumentError("that does not look like a valid Word document") from exc
    paragraphs = []
    for paragraph in root.iter(f"{_W}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_W}t" and node.text:
                parts.append(node.text)
            elif node.tag in (f"{_W}tab",):
                parts.append("\t")
            elif node.tag in (f"{_W}br", f"{_W}cr"):
                parts.append("\n")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs).strip()


def _read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise DocumentError("reading PDFs needs the pypdf package: pip install pypdf") from exc
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise DocumentError("that PDF is password protected")
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except DocumentError:
        raise
    except Exception as exc:                                   # a damaged PDF can fail in many ways
        raise DocumentError("I could not read that PDF") from exc
    if not text.strip():
        return _read_scanned_pdf(path)
    return text.strip()


class ScannedText(str):
    """Text read from a scan by OCR. It behaves like any string, but callers can tell it may contain mistakes."""


def pdf_pages(path: Path) -> list[str]:
    """The text of each page of a text PDF (for "read page 3 of the report"). Empty for a scan."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise DocumentError("that PDF is password protected")
        return [(page.extract_text() or "").strip() for page in reader.pages]
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError("I could not read that PDF") from exc


def _read_scanned_pdf(path: Path) -> str:
    """A PDF with no text is a scan: draw each page as a picture and read it with Windows OCR."""
    from neo.ocr import OcrError, ocr_pdf

    try:
        scanned = ocr_pdf(path)
    except OcrError as exc:
        raise DocumentError(f"that PDF is a scan, and {exc}") from exc
    if not scanned.strip():
        raise DocumentError("that PDF has no readable text, even with OCR")
    return ScannedText(scanned)


def read_document(path: Path, max_chars: int = 200_000) -> str:
    """The text of a .txt/.md/.docx/.pdf file, cut to `max_chars`. A scanned PDF comes back as ScannedText."""
    suffix = Path(path).suffix.lower()
    if suffix == ".docx":
        text = _read_docx(Path(path))
    elif suffix == ".pdf":
        text = _read_pdf(Path(path))
    elif suffix in TEXT_SUFFIXES:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    else:
        raise DocumentError(f"I can't read {suffix} files")
    cut = text[:max_chars]
    return ScannedText(cut) if isinstance(text, ScannedText) else cut
