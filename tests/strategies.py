"""Hypothesis strategies that build schedules and pay lines."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from hypothesis import strategies as st

from stubmatch.money import from_cents, pay_for
from stubmatch.pay import CODES, PayLine
from stubmatch.schedule import Layover, Leg, Schedule, Trip

STATIONS = ["ZZA", "ZZB", "ZZC", "ZZD"]
HOTELS = ["Harbor Inn", "Dune Lodge", "Pine Court Hotel"]


@st.composite
def trips(draw, number: int = 1):
    start = date(2026, 3, draw(st.integers(1, 20)))
    day_count = draw(st.integers(1, 3))
    legs: list[Leg] = []
    layovers: list[Layover] = []
    here = draw(st.sampled_from(STATIONS))
    leg_no = 100 * number
    for d in range(day_count):
        clock = draw(st.integers(0, 300))  # legs of a day run in order and stay inside that day
        for _ in range(draw(st.integers(1, 3))):
            there = draw(st.sampled_from([s for s in STATIONS if s != here]))
            block = draw(st.integers(20, 240))
            leg_no += 1
            legs.append(Leg(f"LK{leg_no % 1000:03d}", here, there, start + timedelta(days=d), clock, clock + block, block,
                            f"N{draw(st.integers(100, 999))}LK"))
            clock += block + draw(st.integers(30, 120))
            here = there
        if d < day_count - 1:
            layovers.append(Layover(here, draw(st.integers(300, 1500)), draw(st.sampled_from(HOTELS))))
    trip = Trip(
        trip_id=f"TR{1000 + number:04d}", start=start, legs=tuple(legs), layovers=tuple(layovers),
        premium=draw(st.booleans()), fleet=draw(st.sampled_from([None, "X70"])),
        block_total=sum(l.block for l in legs), credit_published=draw(st.integers(60, 3000)),
    )
    return replace(trip, tafb=trip.elapsed + 60)


@st.composite
def schedules(draw):
    count = draw(st.integers(1, 5))
    built = tuple(draw(trips(number=i)) for i in range(1, count + 1))
    return Schedule("0001", "ZZA", draw(st.sampled_from(["CA", "FO"])), "X50", 2026, 3, built)


@st.composite
def pay_lines_unique(draw):
    """Lines with at most one per (trip, code), the shape the expected side always has."""
    keys = draw(st.lists(st.tuples(st.sampled_from(["TR1001", "TR1002", "TR1003"]), st.sampled_from(CODES)), min_size=1, max_size=8, unique=True))
    out = []
    for trip, code in keys:
        minutes = draw(st.integers(1, 3000))
        rate = from_cents(draw(st.integers(1, 40000)))
        out.append(PayLine(trip, code, minutes, rate, pay_for(minutes, rate)))
    return out


@st.composite
def pay_lines_any(draw):
    """Lines where the same key may repeat and amounts need not match hours times rate."""
    count = draw(st.integers(0, 8))
    out = []
    for _ in range(count):
        out.append(PayLine(
            draw(st.sampled_from(["TR1001", "TR1002", "TR1003"])), draw(st.sampled_from(CODES)),
            draw(st.integers(1, 600)), from_cents(draw(st.integers(1, 30000))), from_cents(draw(st.integers(-50000, 500000))),
        ))
    return out


# ---- bidding -----------------------------------------------------------------------------------------------------

from datetime import datetime  # noqa: E402

from stubmatch.bidding import BidTrip, Limits, Pilot, Problem  # noqa: E402


@st.composite
def bid_trips(draw, max_trips: int = 11):
    """Trips bunched into the first half of the month, so that many overlap or sit too close for rest."""
    count = draw(st.integers(2, max_trips))
    out = []
    for n in range(1, count + 1):
        start = datetime(2026, 3, draw(st.integers(1, 14)), draw(st.integers(0, 23)), draw(st.sampled_from([0, 30])))
        end = start + timedelta(minutes=draw(st.integers(60, 2 * 24 * 60)))
        days = frozenset(start.date() + timedelta(days=i) for i in range((end.date() - start.date()).days + 1))
        out.append(BidTrip(f"OT{n:04d}", start, end, draw(st.integers(60, 900)), draw(st.integers(30, 600)), days))
    return tuple(out)


@st.composite
def pilots_for(draw, trips, name="A"):
    """A pilot who wants most trips, with limits that sometimes bind (credit, rest, days off, blackout days)."""
    prefs = {t.trip_id: draw(st.integers(1, 10)) for t in trips if draw(st.integers(0, 9)) < 8}
    black = frozenset(date(2026, 3, d) for d in draw(st.lists(st.integers(1, 20), max_size=2)))
    limits = Limits(2026, 3, draw(st.integers(200, 4000)), draw(st.integers(0, 12 * 60)), draw(st.integers(0, 22)), black)
    return Pilot(name, prefs, limits)


@st.composite
def bid_problems(draw, max_trips: int = 11):
    trips = draw(bid_trips(max_trips))
    pilot = draw(pilots_for(trips))
    ids = [t.trip_id for t in trips]
    pairs = draw(st.lists(st.tuples(st.sampled_from(ids), st.sampled_from(ids)).filter(lambda p: p[0] != p[1]), max_size=2))
    return Problem(trips, pilot, frozenset(frozenset(p) for p in pairs))
