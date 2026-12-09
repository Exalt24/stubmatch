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
