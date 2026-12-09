from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from stubmatch.money import pay_for
from stubmatch.pay import PAY, PER_DIEM, PREMIUM, credit_minutes, expected_lines, published_credit_issues
from stubmatch.rates import RateCardError, card_from_dict, load_rate_card
from stubmatch.schedule import parse_schedule

from strategies import schedules

D = Decimal


def card_dict():
    return {"hourly": {"CA": {"X50": "210.00"}}, "min_daily_credit": "4:00", "per_diem_per_hour": "2.15", "premium_multiplier": "1.5"}


def by_key(lines):
    return {(l.trip, l.code): l for l in lines}


def test_sample_expected_pay_matches_hand_arithmetic(schedule_text, card):
    lines = by_key(expected_lines(parse_schedule(schedule_text), card))
    # worked out by hand from the schedule and the card, not from the code
    assert lines[("TR1001", PAY)].amount == D("840.00")      # 3:30 flown, guaranteed up to 4:00, at 210.00
    assert lines[("TR1001", PER_DIEM)].amount == D("11.29")  # 5:15 away, 11.2875 rounds up
    assert lines[("TR1002", PAY)].amount == D("1732.50")     # 4:15 plus a 2:30 day lifted to 4:00 = 8:15
    assert lines[("TR1002", PER_DIEM)].amount == D("63.43")  # 29:30 away, 63.425 rounds up
    assert lines[("TR1003", PAY)].amount == D("1417.50")     # 6:45, no guarantee needed
    assert lines[("TR1004", PAY)].amount == D("1260.00")
    assert lines[("TR1004", PREMIUM)].amount == D("630.00")  # the extra half on a premium trip
    assert lines[("TR1006", PAY)].amount == D("1890.00")     # 5:00 plus a 3:30 day lifted to 4:00
    assert lines[("TR1007", PER_DIEM)].amount == D("16.13")  # 16.125 rounds up
    assert ("TR1001", PREMIUM) not in lines
    assert len(lines) == 15
    assert sum(l.amount for l in lines.values()) == D("9976.79")


def test_minimum_guarantee_lifts_short_days_only(schedule_text, card):
    s = parse_schedule(schedule_text)
    assert credit_minutes(s.trips[0], card) == 240   # one day of 3:30 becomes 4:00
    assert credit_minutes(s.trips[2], card) == 405   # 6:45 is above the minimum
    assert credit_minutes(s.trips[1], card) == 495   # two days, each judged on its own


def test_the_schedules_own_printed_credit_agrees_with_the_rule(schedule_text, card):
    assert published_credit_issues(parse_schedule(schedule_text), card) == []
    off = schedule_text.replace("CREDIT 4:00 TAFB 5:15", "CREDIT 3:30 TAFB 5:15")
    notes = published_credit_issues(parse_schedule(off), card)
    assert len(notes) == 1 and "TR1001" in notes[0]


def test_a_custom_rate_changes_the_pay(schedule_text, card):
    s = parse_schedule(schedule_text)
    raised = card.with_override("CA", "X50", D("215.00"))
    assert by_key(expected_lines(s, raised))[("TR1001", PAY)].amount == D("860.00")


def test_a_trip_can_name_its_own_fleet(schedule_text, card):
    changed = schedule_text.replace("TRIP TR1005  START 15MAR", "TRIP TR1005  START 15MAR FLEET X70")
    line = by_key(expected_lines(parse_schedule(changed), card))[("TR1005", PAY)]
    assert line.rate == D("228.50") and line.amount == D("914.00")


def test_premium_multiplier_of_one_adds_no_line(schedule_text):
    flat = card_from_dict({**card_dict(), "premium_multiplier": "1"})
    assert ("TR1004", PREMIUM) not in by_key(expected_lines(parse_schedule(schedule_text), flat))


def test_rate_card_rejects_bad_values():
    for change in ({"premium_multiplier": "0.9"}, {"per_diem_per_hour": "-1"}, {"hourly": {"CA": {"X50": "210.005"}}}, {"hourly": {"CA": {"X50": "0"}}}):
        with pytest.raises(RateCardError):
            card_from_dict({**card_dict(), **change})
    with pytest.raises(RateCardError):
        card_from_dict({"hourly": {}})
    with pytest.raises(RateCardError):
        card_from_dict(card_dict()).rate_for("FO", "X50")


def test_card_file_numbers_are_read_as_decimal_not_float(tmp_path):
    f = tmp_path / "card.json"
    f.write_text('{"hourly": {"CA": {"X50": 210.10}}, "min_daily_credit": "4:00", "per_diem_per_hour": 2.15, "premium_multiplier": 1.5}', encoding="utf-8")
    c = load_rate_card(f)
    assert c.rate_for("CA", "X50") == D("210.10") and isinstance(c.rate_for("CA", "X50"), Decimal)
    assert c.per_diem_per_hour == D("2.15")


def full_card(rate="200.00", per_diem="2.15", mult="1.5"):
    return card_from_dict({"hourly": {seat: {fleet: rate for fleet in ("X50", "X70")} for seat in ("CA", "FO")},
                           "min_daily_credit": "4:00", "per_diem_per_hour": per_diem, "premium_multiplier": mult})


@given(schedules())
def test_credit_is_never_below_the_block_flown_or_the_daily_guarantee(s):
    card = full_card()
    for trip in s.trips:
        credit = credit_minutes(trip, card)
        assert credit >= trip.block_flown
        assert credit >= 240 * len(trip.duty_days())


@given(schedules(), st.integers(100, 40000), st.integers(0, 600), st.integers(100, 300))
def test_expected_pay_is_whole_cents_and_premium_never_lowers_pay(s, rate_cents, per_diem_cents, mult_pct):
    rate = D(rate_cents) / 100
    with_premium = expected_lines(s, full_card(str(rate), str(D(per_diem_cents) / 100), str(D(mult_pct) / 100)))
    flat = expected_lines(s, full_card(str(rate), str(D(per_diem_cents) / 100), "1"))
    assert all(l.amount == l.amount.quantize(D("0.01")) and l.amount >= 0 for l in with_premium)
    assert sum(l.amount for l in with_premium) >= sum(l.amount for l in flat)
    got = by_key(with_premium)
    for trip in s.trips:
        if trip.premium and mult_pct > 100:
            pay = got[(trip.trip_id, PAY)]
            exact = pay_for(pay.minutes, rate * D(mult_pct) / 100)
            assert abs(pay.amount + got[(trip.trip_id, PREMIUM)].amount - exact) <= D("0.01")
