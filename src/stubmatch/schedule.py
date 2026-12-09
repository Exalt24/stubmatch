"""Monthly schedule: models, a tolerant text parser and a renderer for the same layout.

The layout is invented for this project (an airline that does not exist). Lines are matched on whitespace
runs, so text pulled out of a PDF with uneven spacing parses the same as the plain file. A line the parser
does not understand becomes an Issue with its line number; nothing is dropped silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


class ScheduleError(ValueError):
    """The text has no usable schedule header."""


@dataclass(frozen=True)
class Issue:
    severity: str  # "error" or "warning"
    line: int | None
    code: str
    message: str


@dataclass(frozen=True)
class Leg:
    flight: str
    origin: str
    dest: str
    day: date
    dep: int  # minutes after midnight, local
    arr: int
    block: int  # minutes
    reg: str

    @property
    def departs(self) -> datetime:
        return datetime.combine(self.day, datetime.min.time()) + timedelta(minutes=self.dep)

    @property
    def arrives(self) -> datetime:
        end = datetime.combine(self.day, datetime.min.time()) + timedelta(minutes=self.arr)
        return end + timedelta(days=1) if self.arr < self.dep else end


@dataclass(frozen=True)
class Layover:
    station: str
    minutes: int
    hotel: str


@dataclass(frozen=True)
class Trip:
    trip_id: str
    start: date
    legs: tuple[Leg, ...]
    layovers: tuple[Layover, ...] = ()
    premium: bool = False
    fleet: str | None = None
    block_total: int | None = None
    credit_published: int | None = None
    tafb: int | None = None

    def duty_days(self) -> list[tuple[date, int]]:
        """Each date the trip flies and the block minutes flown on it, in order."""
        days: dict[date, int] = {}
        for leg in self.legs:
            days[leg.day] = days.get(leg.day, 0) + leg.block
        return list(days.items())

    @property
    def block_flown(self) -> int:
        return sum(leg.block for leg in self.legs)

    @property
    def elapsed(self) -> int:
        """Minutes from the first departure to the last arrival."""
        if not self.legs:
            return 0
        return int((self.legs[-1].arrives - self.legs[0].departs).total_seconds() // 60)


@dataclass(frozen=True)
class Schedule:
    pilot: str
    base: str
    seat: str
    fleet: str
    year: int
    month: int
    trips: tuple[Trip, ...]
    issues: tuple[Issue, ...] = field(default=())


def parse_hhmm(text: str) -> int:
    hours, minutes = text.split(":")
    if not (hours.isdigit() and minutes.isdigit() and len(minutes) == 2 and int(minutes) < 60):
        raise ValueError(f"not an H:MM duration: {text!r}")
    return int(hours) * 60 + int(minutes)


def fmt_hhmm(minutes: int) -> str:
    return f"{minutes // 60}:{minutes % 60:02d}"


def parse_clock(text: str) -> int:
    if not (len(text) == 4 and text.isdigit() and int(text[:2]) < 24 and int(text[2:]) < 60):
        raise ValueError(f"not an HHMM clock time: {text!r}")
    return int(text[:2]) * 60 + int(text[2:])


def fmt_clock(minutes: int) -> str:
    return f"{minutes // 60:02d}{minutes % 60:02d}"


def fmt_day(day: date) -> str:
    return f"{day.day:02d}{MONTHS[day.month - 1]}"


def parse_day(text: str, year: int, month: int) -> date:
    """DDMON with the year taken from the schedule month; an earlier month rolls into next year."""
    mon = text[2:].upper()
    if len(text) != 5 or not text[:2].isdigit() or mon not in MONTHS:
        raise ValueError(f"not a DDMON date: {text!r}")
    month_no = MONTHS.index(mon) + 1
    return date(year + 1 if month_no < month else year, month_no, int(text[:2]))


HEADER = re.compile(r"^PILOT\s+(\w+)\s+BASE\s+([A-Z]{3})\s+SEAT\s+(CA|FO)\s+FLEET\s+(\w+)\s+MONTH\s+(\d{4})-(\d{2})$")
TRIP = re.compile(r"^TRIP\s+(TR\d{4})\s+START\s+(\d{2}[A-Z]{3})((?:\s+(?:PREM|FLEET\s+\w+))*)$")
LEG = re.compile(
    r"^(LK\d{3})\s+([A-Z]{3})\s+([A-Z]{3})\s+(\d{2}[A-Z]{3})\s+(\d{4})\s+(\d{4})\s+BLK\s+(\d{1,2}:\d{2})\s+REG\s+(N\d{3}[A-Z]{2})$"
)
LAYOVER = re.compile(r"^LAYOVER\s+([A-Z]{3})\s+(\d{1,2}:\d{2})\s+HOTEL\s+(.+)$")
TOTAL = re.compile(r"^TOTAL\s+BLK\s+(\d{1,3}:\d{2})\s+CREDIT\s+(\d{1,3}:\d{2})\s+TAFB\s+(\d{1,3}:\d{2})$")
NOISE = re.compile(r"(INVENTED SAMPLE DATA|^PAGE\s+\d+)", re.IGNORECASE)
UNREADABLE_LINE = "[[LINE NOT READ]]"  # what ocr.py leaves where a picture line went to manual review


def parse_schedule(text: str) -> Schedule:
    issues: list[Issue] = []
    header = None
    trips: list[Trip] = []
    current: dict | None = None

    def close(cur: dict | None) -> None:
        if cur is None:
            return
        trip = Trip(
            trip_id=cur["id"],
            start=cur["start"],
            legs=tuple(cur["legs"]),
            layovers=tuple(cur["layovers"]),
            premium=cur["premium"],
            fleet=cur["fleet"],
            block_total=cur.get("block_total"),
            credit_published=cur.get("credit"),
            tafb=cur.get("tafb"),
        )
        issues.extend(validate_trip(trip, cur["line"]))
        if cur["unreadable"]:
            where = ", ".join(str(n) for n in cur["unreadable"])
            issues.append(Issue("error", cur["line"], "TRIP_HAS_UNREADABLE_LINE",
                                f"trip {trip.trip_id}: line {where} could not be read, so the trip may be incomplete or merged with the next one"))
        if any(t.trip_id == trip.trip_id for t in trips):
            issues.append(Issue("error", cur["line"], "DUPLICATE_TRIP", f"trip {trip.trip_id} appears twice"))
        trips.append(trip)

    for number, raw in enumerate(text.splitlines(), start=1):
        line = " ".join(raw.split())
        if line == UNREADABLE_LINE:
            issues.append(Issue("warning", number, "UNREADABLE_LINE", "a line of the picture could not be read; it is on the manual review list"))
            if current is not None:
                current["unreadable"].append(number)
            continue
        if not line or NOISE.search(line):
            continue
        if (m := HEADER.match(line)) and header is None:
            header = (m[1], m[2], m[3], m[4], int(m[5]), int(m[6]))
            continue
        if header is None:
            issues.append(Issue("warning", number, "UNRECOGNISED_LINE", f"before the pilot header: {line!r}"))
            continue
        year, month = header[4], header[5]
        if m := TRIP.match(line):
            close(current)
            try:
                start = parse_day(m[2], year, month)
            except ValueError as exc:
                issues.append(Issue("error", number, "BAD_TRIP_DATE", str(exc)))
                current = None
                continue
            flags = m[3].split()
            current = {
                "id": m[1], "start": start, "legs": [], "layovers": [], "line": number, "unreadable": [],
                "premium": "PREM" in flags,
                "fleet": flags[flags.index("FLEET") + 1] if "FLEET" in flags else None,
            }
        elif m := LEG.match(line):
            if current is None:
                issues.append(Issue("error", number, "LEG_OUTSIDE_TRIP", f"leg before any TRIP line: {line!r}"))
                continue
            try:
                current["legs"].append(
                    Leg(m[1], m[2], m[3], parse_day(m[4], year, month), parse_clock(m[5]), parse_clock(m[6]), parse_hhmm(m[7]), m[8])
                )
            except ValueError as exc:
                issues.append(Issue("error", number, "BAD_LEG", str(exc)))
        elif m := LAYOVER.match(line):
            if current is None:
                issues.append(Issue("error", number, "LEG_OUTSIDE_TRIP", f"layover before any TRIP line: {line!r}"))
                continue
            try:
                current["layovers"].append(Layover(m[1], parse_hhmm(m[2]), m[3]))
            except ValueError as exc:
                issues.append(Issue("error", number, "BAD_LAYOVER", str(exc)))
        elif m := TOTAL.match(line):
            if current is None:
                issues.append(Issue("error", number, "LEG_OUTSIDE_TRIP", f"total line before any TRIP line: {line!r}"))
                continue
            current["block_total"], current["credit"], current["tafb"] = (parse_hhmm(m[1]), parse_hhmm(m[2]), parse_hhmm(m[3]))
        else:
            issues.append(Issue("warning", number, "UNRECOGNISED_LINE", f"not read: {line!r}"))
    close(current)
    if header is None:
        raise ScheduleError("no PILOT ... BASE ... SEAT ... FLEET ... MONTH header line found")
    return Schedule(header[0], header[1], header[2], header[3], header[4], header[5], tuple(trips), tuple(issues))


def validate_trip(trip: Trip, line: int) -> list[Issue]:
    found: list[Issue] = []
    if not trip.legs:
        found.append(Issue("error", line, "TRIP_WITHOUT_LEGS", f"trip {trip.trip_id} has no legs"))
        return found
    for earlier, later in zip(trip.legs, trip.legs[1:]):
        if earlier.dest != later.origin:
            found.append(Issue("error", line, "BROKEN_CONNECTION",
                               f"trip {trip.trip_id}: {earlier.flight} lands in {earlier.dest} but {later.flight} leaves {later.origin}"))
    if trip.block_total is None:
        found.append(Issue("error", line, "TRIP_WITHOUT_TOTAL", f"trip {trip.trip_id} has no TOTAL line, so no TAFB for per diem"))
    else:
        if trip.block_total != trip.block_flown:
            found.append(Issue("error", line, "BLOCK_TOTAL_MISMATCH",
                               f"trip {trip.trip_id}: legs add up to {fmt_hhmm(trip.block_flown)} but the TOTAL line says {fmt_hhmm(trip.block_total)}"))
        if trip.tafb is not None and trip.tafb < trip.elapsed:
            found.append(Issue("error", line, "TAFB_TOO_SHORT",
                               f"trip {trip.trip_id}: TAFB {fmt_hhmm(trip.tafb)} is shorter than first departure to last arrival {fmt_hhmm(trip.elapsed)}"))
    return found


def render_schedule(schedule: Schedule) -> str:
    """Write a schedule back out in the layout parse_schedule reads."""
    out = [
        "LARKSPUR AIR  PILOT SCHEDULE  (INVENTED SAMPLE DATA)",
        f"PILOT {schedule.pilot}  BASE {schedule.base}  SEAT {schedule.seat}  FLEET {schedule.fleet}  MONTH {schedule.year}-{schedule.month:02d}",
        "",
    ]
    for trip in schedule.trips:
        flags = (" PREM" if trip.premium else "") + (f" FLEET {trip.fleet}" if trip.fleet else "")
        out.append(f"TRIP {trip.trip_id}  START {fmt_day(trip.start)}{flags}")
        layovers = list(trip.layovers)
        previous_day = None
        for leg in trip.legs:
            if previous_day is not None and leg.day != previous_day and layovers:
                lay = layovers.pop(0)
                out.append(f" LAYOVER {lay.station} {fmt_hhmm(lay.minutes)} HOTEL {lay.hotel}")
            out.append(
                f" {leg.flight} {leg.origin} {leg.dest} {fmt_day(leg.day)} {fmt_clock(leg.dep)} {fmt_clock(leg.arr)}"
                f" BLK {fmt_hhmm(leg.block)} REG {leg.reg}"
            )
            previous_day = leg.day
        if trip.block_total is not None and trip.credit_published is not None and trip.tafb is not None:
            out.append(f" TOTAL BLK {fmt_hhmm(trip.block_total)} CREDIT {fmt_hhmm(trip.credit_published)} TAFB {fmt_hhmm(trip.tafb)}")
        out.append("")
    return "\n".join(out)
