"""The schedule as a plain JSON record, and a strict reader for it.

The record is the schema the calendar page is built from and the schema an LLM's answer must match (llm.py). Times keep
the layout's own forms (HHMM clock, H:MM durations, ISO dates) so the file reads like the schedule does.

`schedule_from_dict` collects every problem it finds instead of stopping at the first, checks each trip with the same
rules the text parser uses (legs connect, block adds up, time away covers the flying) and returns a Schedule only when
there is nothing to report.
"""

from __future__ import annotations

import re
from datetime import date

from .schedule import Layover, Leg, Schedule, Trip, fmt_clock, fmt_hhmm, parse_clock, parse_hhmm, validate_trip

RECORD_VERSION = 1


class RecordError(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems[:5]) + (f" (and {len(problems) - 5} more)" if len(problems) > 5 else ""))


def schedule_to_dict(schedule: Schedule) -> dict:
    return {
        "version": RECORD_VERSION,
        "pilot": schedule.pilot, "base": schedule.base, "seat": schedule.seat, "fleet": schedule.fleet,
        "year": schedule.year, "month": schedule.month,
        "trips": [
            {
                "trip_id": t.trip_id, "start": t.start.isoformat(), "premium": t.premium, "fleet": t.fleet,
                "block_total": None if t.block_total is None else fmt_hhmm(t.block_total),
                "credit": None if t.credit_published is None else fmt_hhmm(t.credit_published),
                "tafb": None if t.tafb is None else fmt_hhmm(t.tafb),
                "legs": [
                    {"flight": l.flight, "origin": l.origin, "dest": l.dest, "date": l.day.isoformat(),
                     "dep": fmt_clock(l.dep), "arr": fmt_clock(l.arr), "block": fmt_hhmm(l.block), "reg": l.reg}
                    for l in t.legs
                ],
                "layovers": [{"station": v.station, "duration": fmt_hhmm(v.minutes), "hotel": v.hotel} for v in t.layovers],
            }
            for t in schedule.trips
        ],
    }


SCHEMA_STRINGS = {
    "pilot": re.compile(r"^\w{1,12}$"), "base": re.compile(r"^[A-Z]{3}$"), "seat": re.compile(r"^(CA|FO)$"), "fleet": re.compile(r"^\w{1,8}$"),
}
TRIP_ID = re.compile(r"^TR\d{4}$")
FLIGHT = re.compile(r"^LK\d{3}$")
STATION = re.compile(r"^[A-Z]{3}$")
REG = re.compile(r"^N\d{3}[A-Z]{2}$")
HHMM = re.compile(r"^\d{1,3}:\d{2}$")


def _date(value, where: str, problems: list[str]) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else _bad(where, value, problems)
    except ValueError:
        return _bad(where, value, problems)


def _bad(where: str, value, problems: list[str]):
    problems.append(f"{where}: not a valid value ({value!r})")
    return None


def _duration(value, where: str, problems: list[str], required: bool = True) -> int | None:
    if value is None and not required:
        return None
    try:
        if isinstance(value, str) and HHMM.match(value):
            return parse_hhmm(value)
    except ValueError:
        pass
    return _bad(where, value, problems)


def _clock(value, where: str, problems: list[str]) -> int | None:
    try:
        if isinstance(value, str):
            return parse_clock(value)
    except ValueError:
        pass
    return _bad(where, value, problems)


def _match(rx: re.Pattern, value, where: str, problems: list[str]) -> str | None:
    if isinstance(value, str) and rx.match(value):
        return value
    return _bad(where, value, problems)


def schedule_from_dict(data) -> Schedule:
    """Build a Schedule from a record, or raise RecordError listing every schema or consistency problem."""
    problems: list[str] = []
    if not isinstance(data, dict):
        raise RecordError(["the record must be a JSON object"])
    head = {k: _match(rx, data.get(k), k, problems) for k, rx in SCHEMA_STRINGS.items()}
    year, month = data.get("year"), data.get("month")
    if not (isinstance(year, int) and not isinstance(year, bool) and 2000 <= year <= 2100):
        _bad("year", year, problems)
    if not (isinstance(month, int) and not isinstance(month, bool) and 1 <= month <= 12):
        _bad("month", month, problems)
    raw_trips = data.get("trips")
    if not isinstance(raw_trips, list) or not raw_trips:
        problems.append("trips: must be a non-empty list")
        raw_trips = []
    trips: list[Trip] = []
    seen: set[str] = set()
    for ti, raw in enumerate(raw_trips):
        where = f"trips[{ti}]"
        if not isinstance(raw, dict):
            problems.append(f"{where}: must be an object")
            continue
        trip_id = _match(TRIP_ID, raw.get("trip_id"), f"{where}.trip_id", problems)
        if trip_id in seen:
            problems.append(f"{where}.trip_id: {trip_id} appears twice")
        seen.add(trip_id or "")
        start = _date(raw.get("start"), f"{where}.start", problems)
        if not isinstance(raw.get("premium"), bool):
            _bad(f"{where}.premium", raw.get("premium"), problems)
        fleet = raw.get("fleet")
        if fleet is not None and _match(SCHEMA_STRINGS["fleet"], fleet, f"{where}.fleet", problems) is None:
            fleet = None
        block_total = _duration(raw.get("block_total"), f"{where}.block_total", problems)
        credit = _duration(raw.get("credit"), f"{where}.credit", problems, required=False)
        tafb = _duration(raw.get("tafb"), f"{where}.tafb", problems)
        legs: list[Leg] = []
        raw_legs = raw.get("legs")
        if not isinstance(raw_legs, list) or not raw_legs:
            problems.append(f"{where}.legs: must be a non-empty list")
            raw_legs = []
        for li, rl in enumerate(raw_legs):
            lw = f"{where}.legs[{li}]"
            if not isinstance(rl, dict):
                problems.append(f"{lw}: must be an object")
                continue
            flight, origin, dest = (_match(FLIGHT, rl.get("flight"), f"{lw}.flight", problems), _match(STATION, rl.get("origin"), f"{lw}.origin", problems),
                                    _match(STATION, rl.get("dest"), f"{lw}.dest", problems))
            day, dep, arr = _date(rl.get("date"), f"{lw}.date", problems), _clock(rl.get("dep"), f"{lw}.dep", problems), _clock(rl.get("arr"), f"{lw}.arr", problems)
            block, reg = _duration(rl.get("block"), f"{lw}.block", problems), _match(REG, rl.get("reg"), f"{lw}.reg", problems)
            if None not in (flight, origin, dest, day, dep, arr, block, reg):
                legs.append(Leg(flight, origin, dest, day, dep, arr, block, reg))
        layovers: list[Layover] = []
        raw_lay = raw.get("layovers", [])
        if not isinstance(raw_lay, list):
            problems.append(f"{where}.layovers: must be a list")
            raw_lay = []
        for vi, rv in enumerate(raw_lay):
            vw = f"{where}.layovers[{vi}]"
            if not isinstance(rv, dict):
                problems.append(f"{vw}: must be an object")
                continue
            station, minutes = _match(STATION, rv.get("station"), f"{vw}.station", problems), _duration(rv.get("duration"), f"{vw}.duration", problems)
            hotel = rv.get("hotel")
            if not (isinstance(hotel, str) and 1 <= len(hotel.strip()) <= 80):
                _bad(f"{vw}.hotel", hotel, problems)
            elif station is not None and minutes is not None:
                layovers.append(Layover(station, minutes, hotel.strip()))
        if trip_id and start and block_total is not None and tafb is not None and len(legs) == len(raw_legs) and legs:
            trip = Trip(trip_id, start, tuple(legs), tuple(layovers), bool(raw.get("premium")), fleet, block_total, credit, tafb)
            for issue in validate_trip(trip, 0):
                problems.append(f"{where}: {issue.code}: {issue.message}")
            trips.append(trip)
    if problems:
        raise RecordError(problems)
    return Schedule(head["pilot"], head["base"], head["seat"], head["fleet"], year, month, tuple(trips))
