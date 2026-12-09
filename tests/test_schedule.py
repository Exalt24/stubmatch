from datetime import date

import pytest
from hypothesis import given

from stubmatch.schedule import (ScheduleError, fmt_clock, fmt_hhmm, parse_clock, parse_day, parse_hhmm, parse_schedule,
                                render_schedule)

from strategies import schedules


def test_sample_schedule_parses_into_trips_legs_and_totals(schedule_text):
    s = parse_schedule(schedule_text)
    assert (s.pilot, s.base, s.seat, s.fleet, s.year, s.month) == ("0001", "ZZA", "CA", "X50", 2026, 3)
    assert s.issues == ()
    assert [t.trip_id for t in s.trips] == [f"TR100{i}" for i in range(1, 8)]
    t2 = s.trips[1]
    assert len(t2.legs) == 3 and t2.block_flown == 405 and t2.tafb == 1770 and t2.credit_published == 495
    assert t2.layovers[0].station == "ZZD" and t2.layovers[0].hotel == "Harbor Inn" and t2.layovers[0].minutes == 1245
    assert [d for d, _ in t2.duty_days()] == [date(2026, 3, 5), date(2026, 3, 6)]
    assert s.trips[3].premium and not s.trips[0].premium
    assert t2.legs[0].reg == "N502LK" and t2.legs[2].reg == "N507LK"
    assert t2.elapsed == 1710


def test_clock_and_duration_helpers():
    assert parse_hhmm("29:30") == 1770 and fmt_hhmm(1770) == "29:30"
    assert parse_clock("0945") == 585 and fmt_clock(585) == "0945"
    for bad in ("1:75", "ab:cd", "1:5"):
        with pytest.raises(ValueError):
            parse_hhmm(bad)
    for bad in ("2460", "0960", "945", "abcd"):
        with pytest.raises(ValueError):
            parse_clock(bad)
    assert parse_day("31DEC", 2026, 12) == date(2026, 12, 31)
    assert parse_day("02JAN", 2026, 12) == date(2027, 1, 2)
    with pytest.raises(ValueError):
        parse_day("31XYZ", 2026, 3)


def test_an_overnight_leg_arrives_the_next_day():
    text = (
        "PILOT 0001  BASE ZZA  SEAT CA  FLEET X50  MONTH 2026-03\n"
        "TRIP TR1001  START 31MAR\n"
        " LK101 ZZA ZZB 31MAR 2230 0130 BLK 3:00 REG N501LK\n"
        " TOTAL BLK 3:00 CREDIT 4:00 TAFB 4:00\n"
    )
    trip = parse_schedule(text).trips[0]
    assert trip.legs[0].arrives.day == 1 and trip.legs[0].arrives.month == 4
    assert trip.elapsed == 180


def test_no_header_is_an_error():
    with pytest.raises(ScheduleError):
        parse_schedule("TRIP TR1001 START 02MAR\n")


def test_unrecognised_lines_are_reported_with_their_line_number(schedule_text):
    noisy = schedule_text.replace("TRIP TR1005  START 15MAR", "TRIP TR1005  START 15MAR\n GROUND TRANSPORT BOOKED")
    s = parse_schedule(noisy)
    warnings = [i for i in s.issues if i.code == "UNRECOGNISED_LINE"]
    assert len(warnings) == 1 and "GROUND TRANSPORT" in warnings[0].message
    assert noisy.splitlines()[warnings[0].line - 1].strip() == "GROUND TRANSPORT BOOKED"


def codes(text):
    return {i.code for i in parse_schedule(text).issues}


def test_validation_catches_bad_totals_connections_and_tafb(schedule_text):
    assert "BLOCK_TOTAL_MISMATCH" in codes(schedule_text.replace("TOTAL BLK 3:30 CREDIT 4:00", "TOTAL BLK 3:35 CREDIT 4:00"))
    assert "BROKEN_CONNECTION" in codes(schedule_text.replace("LK102 ZZB ZZA", "LK102 ZZC ZZA"))
    assert "TAFB_TOO_SHORT" in codes(schedule_text.replace("TAFB 5:15", "TAFB 4:00"))
    assert "TRIP_WITHOUT_TOTAL" in codes(schedule_text.replace(" TOTAL BLK 5:30 CREDIT 5:30 TAFB 7:30", ""))
    assert "BAD_LEG" in codes(schedule_text.replace("0600 0745", "0600 2599"))
    assert "DUPLICATE_TRIP" in codes(schedule_text + "\nTRIP TR1001  START 28MAR\n LK1 ZZA ZZB 28MAR 0600 0700 BLK 1:00 REG N501LK\n")


def test_text_with_ragged_spacing_parses_the_same(schedule_text):
    ragged = "\n".join("   " + "   ".join(line.split(" ")) for line in schedule_text.splitlines())
    assert parse_schedule(ragged).trips == parse_schedule(schedule_text).trips


@given(schedules())
def test_render_then_parse_gives_back_the_same_schedule(s):
    again = parse_schedule(render_schedule(s))
    assert again.issues == ()
    assert again.trips == s.trips
    assert (again.pilot, again.seat, again.fleet, again.year, again.month) == (s.pilot, s.seat, s.fleet, s.year, s.month)
