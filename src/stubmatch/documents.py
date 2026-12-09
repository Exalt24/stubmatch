"""One front door for reading a document: plain text, a PDF with a text layer, a scanned PDF or a picture."""

from __future__ import annotations

from pathlib import Path

from .ocr import DEFAULT_MIN_CONFIDENCE, IMAGE_SUFFIXES, Document, OcrUnavailable, ocr_available, read_image, read_pdf_pages
from .pdf import NoTextLayerError, extract_text


def load_document(path: str | Path, min_confidence: float = DEFAULT_MIN_CONFIDENCE) -> Document:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        result = read_image(p, min_confidence)
        return Document(result.text, result.review, result.corrections, via_ocr=True)
    if suffix == ".pdf":
        try:
            return Document(extract_text(p))
        except NoTextLayerError:
            if not ocr_available():
                raise OcrUnavailable(f"{p} has no text layer (a scan) and no OCR engine is installed; see the README for the OCR extra") from None
            result = read_pdf_pages(p, min_confidence)
            return Document(result.text, result.review, result.corrections, via_ocr=True)
    return Document(p.read_text(encoding="utf-8"))
