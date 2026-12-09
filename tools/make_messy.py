"""Write data/schedule_messy.txt: the sample schedule as someone might paste it from an email or a chat.

    python tools/make_messy.py

The facts are the same as data/schedule.txt (the answer key), the layout is not: three loose styles in turn, the legs
written as sentences or as pipe separated cells, the month spelled out, totals in the middle of a line. The rule parser
cannot read this; a model has to. All invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from stubmatch.schedule import fmt_clock, fmt_hhmm, parse_schedule  # noqa: E402

MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def day_name(d) -> str:
    return f"{MONTH_NAMES[d.month - 1][:3]} {d.day}"


def render(schedule) -> str:
    seat = {"CA": "Captain", "FO": "First Officer"}[schedule.seat]
    out = [f"Hi, here is my line for {MONTH_NAMES[schedule.month - 1]} {schedule.year}. Pilot number {schedule.pilot}, {seat}, based at {schedule.base}, fleet {schedule.fleet}.", ""]
    for i, trip in enumerate(schedule.trips):
        premium = " (premium pairing)" if trip.premium else ""
        style = i % 3
        if style == 0:
            out.append(f"Trip {trip.trip_id} starts {day_name(trip.start)}{premium}.")
            for leg in trip.legs:
                out.append(f"  {leg.flight} flies {leg.origin} to {leg.dest} on {day_name(leg.day)}, departs {fmt_clock(leg.dep)} and lands {fmt_clock(leg.arr)}, block {fmt_hhmm(leg.block)}, aircraft {leg.reg}.")
        elif style == 1:
            out.append(f"{trip.trip_id}{premium} | start {day_name(trip.start)}")
            for leg in trip.legs:
                out.append(f"{leg.flight} | {leg.origin}-{leg.dest} | {day_name(leg.day)} | out {fmt_clock(leg.dep)} in {fmt_clock(leg.arr)} | blk {fmt_hhmm(leg.block)} | {leg.reg}")
        else:
            out.append(f"Then there is {trip.trip_id}{premium}, first day {day_name(trip.start)}:")
            for leg in trip.legs:
                out.append(f"  - {leg.reg} did {leg.flight}, {leg.origin} -> {leg.dest}, {day_name(leg.day)}, {fmt_clock(leg.dep)}-{fmt_clock(leg.arr)} ({fmt_hhmm(leg.block)} block)")
        for lay in trip.layovers:
            out.append(f"  night in {lay.station}, {fmt_hhmm(lay.minutes)} on the ground, hotel is the {lay.hotel}")
        out.append(f"  totals for {trip.trip_id}: block {fmt_hhmm(trip.block_total)}, credit {fmt_hhmm(trip.credit_published)}, time away from base {fmt_hhmm(trip.tafb)}")
        out.append("")
    out.append("Thanks!")
    return "\n".join(out) + "\n"


def main() -> None:
    schedule = parse_schedule((ROOT / "data" / "schedule.txt").read_text(encoding="utf-8"))
    (ROOT / "data" / "schedule_messy.txt").write_text(render(schedule), encoding="utf-8")
    print("wrote data/schedule_messy.txt")


if __name__ == "__main__":
    main()
