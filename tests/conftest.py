import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

settings.register_profile("ci", max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
settings.load_profile("ci")

DATA = Path(__file__).resolve().parent.parent / "data"
sys.path.insert(0, str(DATA.parent / "tools"))


@pytest.fixture
def data():
    return DATA


@pytest.fixture
def card():
    from stubmatch.rates import load_rate_card

    return load_rate_card(DATA / "rates.json")


@pytest.fixture
def schedule_text():
    return (DATA / "schedule.txt").read_text(encoding="utf-8")


@pytest.fixture
def statement_text():
    return (DATA / "statement.txt").read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def require_ocr():
    """Skip OCR tests where the engine is missing, unless STUBMATCH_REQUIRE_OCR is set (CI sets it, so a missing engine fails there)."""
    import os

    from stubmatch.ocr import ocr_available

    if not ocr_available():
        if os.environ.get("STUBMATCH_REQUIRE_OCR"):
            pytest.fail("STUBMATCH_REQUIRE_OCR is set but Tesseract or pytesseract is not available")
        pytest.skip("Tesseract and pytesseract are not installed")
