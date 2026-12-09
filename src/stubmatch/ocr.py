"""Read a schedule or earnings statement from a picture with a local OCR engine (Tesseract, through pytesseract).

The engine returns words with a confidence each. Words are grouped into lines, and a line goes one of three ways:

* its mean confidence is below `min_confidence`, or it does not fit any known line layout once repaired: it goes to the
  manual-review list and is left out of the text, never guessed;
* it needed confusable characters repaired (an O for a 0 in a date, say): the repair is kept in `corrections`, so it is shown;
* otherwise it passes through as read.

The text keeps one row per OCR line (a review line becomes an empty row), so line numbers in the parsers' warnings are
the line numbers of the picture's lines. Nothing here sends the image anywhere: Tesseract runs on this machine.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import schedule as _schedule
from . import statement as _statement
from .repair import Correction, repair_line

DEFAULT_MIN_CONFIDENCE = 80.0
WINDOWS_TESSERACT = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
TESSERACT_CONFIG = "--psm 6 -c load_system_dawg=0 -c load_freq_dawg=0"
TARGET_WIDTH = 1400  # the picture is enlarged (never shrunk) so small text is read at a size Tesseract copes with


class OcrUnavailable(RuntimeError):
    """The OCR engine or its Python wrapper is not installed."""


@dataclass(frozen=True)
class ReviewItem:
    source: str
    line: int | None
    text: str
    confidence: float | None
    reason: str

    def __str__(self) -> str:
        conf = "" if self.confidence is None else f" (confidence {self.confidence:.0f})"
        return f"{self.source} line {self.line}{conf}: {self.reason}: {self.text!r}"


@dataclass(frozen=True)
class OcrResult:
    text: str
    review: tuple[ReviewItem, ...] = ()
    corrections: tuple[Correction, ...] = ()
    lines_read: int = 0
    mean_confidence: float = 0.0


def find_tesseract() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    return str(WINDOWS_TESSERACT) if WINDOWS_TESSERACT.exists() else None


def ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError:
        return False
    return find_tesseract() is not None


def _engine():
    try:
        import pytesseract
        from PIL import Image
    except ImportError as exc:
        raise OcrUnavailable("reading an image needs Pillow and pytesseract: pip install 'stubmatch[ocr]'") from exc
    binary = find_tesseract()
    if binary is None:
        raise OcrUnavailable("the Tesseract OCR engine is not installed (Linux: apt install tesseract-ocr; Windows: winget install UB-Mannheim.TesseractOCR)")
    pytesseract.pytesseract.tesseract_cmd = binary
    return pytesseract, Image


def _prepare(image):
    from PIL import Image

    gray = image.convert("L")
    if gray.width < TARGET_WIDTH:
        factor = -(-TARGET_WIDTH // gray.width)
        gray = gray.resize((gray.width * factor, gray.height * factor), Image.LANCZOS)
    return gray


def ocr_lines(image) -> list[tuple[str, float]]:
    """(text, mean word confidence) for each line the engine found, top to bottom."""
    pytesseract, _ = _engine()
    data = pytesseract.image_to_data(_prepare(image), config=TESSERACT_CONFIG, output_type=pytesseract.Output.DICT)
    grouped: dict[tuple[int, int, int], list[tuple[str, float]]] = {}
    for i, word in enumerate(data["text"]):
        if not word.strip():
            continue
        conf = float(data["conf"][i])
        if conf < 0:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        grouped.setdefault(key, []).append((word, conf))
    return [(" ".join(w for w, _ in words), sum(c for _, c in words) / len(words)) for words in grouped.values()]


KNOWN_LAYOUTS = (
    _schedule.HEADER, _schedule.TRIP, _schedule.LEG, _schedule.LAYOVER, _schedule.TOTAL,
    _statement.HEADER, _statement.LINE, _statement.TOTAL,
)
BANNER = re.compile(r"(INVENTED SAMPLE DATA|^PAGE\s+\d+|^LINE\s+CODE\b)", re.IGNORECASE)


def fits_a_known_layout(line: str) -> bool:
    flat = " ".join(line.split())
    return bool(BANNER.search(flat)) or any(rx.match(flat) for rx in KNOWN_LAYOUTS)


def read_image(source, min_confidence: float = DEFAULT_MIN_CONFIDENCE, label: str = "image") -> OcrResult:
    """OCR a picture (a path or a PIL image) and sort its lines into text, corrections and a manual-review list."""
    _, Image = _engine()
    image = Image.open(source) if isinstance(source, (str, Path)) else source
    if isinstance(source, (str, Path)):
        label = Path(source).name
    rows: list[str] = []
    review: list[ReviewItem] = []
    corrections: list[Correction] = []
    confidences: list[float] = []
    for number, (text, conf) in enumerate(ocr_lines(image), start=1):
        confidences.append(conf)
        if conf < min_confidence:
            review.append(ReviewItem(label, number, text, conf, f"confidence below {min_confidence:.0f}"))
            rows.append("")
            continue
        repaired, fixes = repair_line(text, number)
        if not fits_a_known_layout(repaired):
            review.append(ReviewItem(label, number, text, conf, "does not fit any known line layout"))
            rows.append("")
            continue
        corrections.extend(fixes)
        rows.append(repaired)
    mean = sum(confidences) / len(confidences) if confidences else 0.0
    return OcrResult("\n".join(rows) + "\n", tuple(review), tuple(corrections), len(confidences), mean)


def read_pdf_pages(path, min_confidence: float = DEFAULT_MIN_CONFIDENCE, dpi: int = 200) -> OcrResult:
    """OCR every page of a PDF that has no text layer (a scan): each page is drawn to a picture first."""
    import pdfplumber

    texts, review, corrections, total, conf_sum = [], [], [], 0, 0.0
    with pdfplumber.open(str(path)) as pdf:
        for index, page in enumerate(pdf.pages, start=1):
            result = read_image(page.to_image(resolution=dpi).original, min_confidence, label=f"{Path(path).name} page {index}")
            texts.append(result.text)
            review.extend(result.review)
            corrections.extend(result.corrections)
            total += result.lines_read
            conf_sum += result.mean_confidence * result.lines_read
    return OcrResult("".join(texts), tuple(review), tuple(corrections), total, conf_sum / total if total else 0.0)


@dataclass(frozen=True)
class Document:
    """Text ready for the parsers plus what the reading needs a person to look at."""

    text: str
    review: tuple[ReviewItem, ...] = field(default=())
    corrections: tuple[Correction, ...] = field(default=())
    via_ocr: bool = False


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
