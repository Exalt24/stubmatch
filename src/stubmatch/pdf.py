"""Text out of a PDF that has a text layer. Scanned pages (pictures of text) are not read: there is no OCR here."""

from __future__ import annotations

from pathlib import Path

import pdfplumber


class NoTextLayerError(ValueError):
    pass


def extract_text(path: str | Path) -> str:
    pages = []
    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
    text = "\n".join(pages)
    if not text.strip():
        raise NoTextLayerError(f"{path} has no text layer (a scan or a picture); this tool does not run OCR")
    return text


def read_document(path: str | Path) -> str:
    """Plain text for .txt and friends, the text layer for .pdf."""
    p = Path(path)
    if p.suffix.lower() == ".pdf":
        return extract_text(p)
    return p.read_text(encoding="utf-8")
