from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stubmatch.money import allocate, cents, dec, fmt_money, from_cents, pay_for, to_cents


def test_floats_are_refused():
    with pytest.raises(TypeError):
        dec(0.1)
    with pytest.raises(TypeError):
        pay_for(60, 210.0)
    with pytest.raises(TypeError):
        dec(True)


def test_strings_and_ints_are_accepted():
    assert dec("210.00") == Decimal("210.00")
    assert dec(5) == Decimal(5)
    with pytest.raises(ValueError):
        dec("12 dollars")


def test_cents_rounds_halves_up():
    assert cents("11.2875") == Decimal("11.29")
    assert cents("63.425") == Decimal("63.43")
    assert cents("16.125") == Decimal("16.13")
    assert cents("0.004") == Decimal("0.00")


def test_pay_for_known_values():
    assert pay_for(495, "210.00") == Decimal("1732.50")  # 8:15 at 210.00
    assert pay_for(1770, "2.15") == Decimal("63.43")  # 3805.5 / 60 = 63.425, half up
    assert pay_for(450, "2.15") == Decimal("16.13")
    assert pay_for(0, "210.00") == Decimal("0.00")


def test_to_cents_rejects_fractions_of_a_cent():
    assert to_cents(Decimal("12.34")) == 1234
    with pytest.raises(ValueError):
        to_cents(Decimal("12.345"))


def test_allocate_examples():
    assert allocate(Decimal("100.00"), [1, 1, 1]) == [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")]
    assert allocate(Decimal("0.01"), [1, 1]) == [Decimal("0.01"), Decimal("0.00")]
    assert allocate(Decimal("-10.00"), [1, 2]) == [Decimal("-3.33"), Decimal("-6.67")]
    with pytest.raises(ValueError):
        allocate(Decimal("1.00"), [0, 0])
    with pytest.raises(ValueError):
        allocate(Decimal("1.00"), [])


def test_fmt_money():
    assert fmt_money(Decimal("1234567.5")) == "1,234,567.50"


amounts = st.integers(-10**9, 10**9).map(from_cents)
weights = st.lists(st.integers(0, 10_000), min_size=1, max_size=12).filter(lambda w: sum(w) > 0)


@given(amounts, weights)
def test_allocate_never_loses_a_cent(total, w):
    parts = allocate(total, w)
    assert sum(parts) == total
    assert len(parts) == len(w)


@given(amounts, weights)
def test_allocate_stays_within_one_cent_of_the_exact_share(total, w):
    parts = allocate(total, w)
    for part, weight in zip(parts, w):
        exact = total * weight / sum(w)
        assert abs(part - exact) < Decimal("0.01")


@given(st.integers(0, 10**7).map(from_cents), weights)
def test_allocate_gives_zero_weight_nothing_and_never_flips_sign(total, w):
    parts = allocate(total, w)
    assert all(p >= 0 for p in parts)
    assert all(p == 0 for p, weight in zip(parts, w) if weight == 0)


@given(st.integers(0, 5000), st.integers(0, 5000), st.integers(1, 60000).map(from_cents))
def test_pay_for_splits_by_at_most_one_cent(a, b, rate):
    assert abs(pay_for(a, rate) + pay_for(b, rate) - pay_for(a + b, rate)) <= Decimal("0.01")


@given(st.integers(0, 5000), st.integers(0, 5000), st.integers(1, 60000).map(from_cents))
def test_pay_never_falls_as_minutes_grow(a, b, rate):
    lo, hi = sorted((a, b))
    assert pay_for(lo, rate) <= pay_for(hi, rate)
