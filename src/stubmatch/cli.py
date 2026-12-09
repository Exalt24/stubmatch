"""Command line: parse a schedule, or audit a statement against it."""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal

from .money import dec, fmt_money
from .pay import expected_lines, published_credit_issues
from .documents import load_document
from .ocr import DEFAULT_MIN_CONFIDENCE, OcrUnavailable
from .pdf import NoTextLayerError
from .rates import RateCardError, load_rate_card
from .reconcile import reconcile, render_text
from .schedule import ScheduleError, fmt_hhmm, parse_schedule
from .statement import parse_statement


def _issue_lines(label: str, issues) -> list[str]:
    return [f"{label} {i.severity} line {i.line}: {i.code}: {i.message}" for i in issues]


def _read(path, args):
    """Text of a document, with a note on stderr for each repair and each line left for manual review."""
    doc = load_document(path, args.min_confidence)
    for fix in doc.corrections:
        print(f"ocr repaired {fix}", file=sys.stderr)
    for item in doc.review:
        print(f"ocr manual review: {item}", file=sys.stderr)
    return doc


def _load_card(args):
    card = load_rate_card(args.rates)
    for spec in args.rate or []:
        try:
            key, value = spec.split("=")
            seat, fleet = key.split(":")
        except ValueError:
            raise RateCardError(f"--rate must look like CA:X50=215.00, got {spec!r}") from None
        card = card.with_override(seat, fleet, dec(value))
    return card


def cmd_schedule(args) -> int:
    schedule = parse_schedule(_read(args.schedule, args).text)
    if args.format == "json":
        data = {
            "pilot": schedule.pilot, "month": f"{schedule.year}-{schedule.month:02d}",
            "trips": [
                {"trip": t.trip_id, "start": t.start.isoformat(), "premium": t.premium,
                 "legs": [{"flight": l.flight, "from": l.origin, "to": l.dest, "date": l.day.isoformat(), "block": fmt_hhmm(l.block), "reg": l.reg} for l in t.legs],
                 "block": fmt_hhmm(t.block_flown), "tafb": fmt_hhmm(t.tafb) if t.tafb is not None else None}
                for t in schedule.trips],
            "issues": [i.__dict__ for i in schedule.issues],
        }
        print(json.dumps(data, indent=2))
    else:
        print(f"Pilot {schedule.pilot}  base {schedule.base}  {schedule.seat}/{schedule.fleet}  {schedule.year}-{schedule.month:02d}")
        for t in schedule.trips:
            route = " ".join([t.legs[0].origin] + [l.dest for l in t.legs]) if t.legs else "-"
            print(f"{t.trip_id}  {t.start.isoformat()}  {len(t.legs)} legs  block {fmt_hhmm(t.block_flown)}  {route}{'  PREM' if t.premium else ''}")
        for line in _issue_lines("schedule", schedule.issues):
            print(line)
    return 2 if any(i.severity == "error" for i in schedule.issues) else 0


def cmd_audit(args) -> int:
    schedule = parse_schedule(_read(args.schedule, args).text)
    statement = parse_statement(_read(args.statement, args).text)
    card = _load_card(args)
    expected = expected_lines(schedule, card)
    rec = reconcile(expected, list(statement.lines))
    notes = _issue_lines("schedule", schedule.issues) + _issue_lines("statement", statement.issues)
    notes += [f"schedule note: {n}" for n in published_credit_issues(schedule, card)]
    if args.format == "json":
        print(json.dumps({
            "expected_total": str(rec.expected_total), "actual_total": str(rec.actual_total), "net": str(rec.net),
            "discrepancies": [{**d.__dict__, "expected": str(d.expected), "actual": str(d.actual), "amount": str(d.amount)} for d in rec.discrepancies],
            "notes": notes,
        }, indent=2))
    else:
        print(f"Pilot {schedule.pilot}  {schedule.year}-{schedule.month:02d}  ({len(expected)} expected lines, {len(statement.lines)} on the statement)")
        print(render_text(rec, brief=args.brief))
        for n in notes:
            print(n)
    has_errors = any(i.severity == "error" for i in schedule.issues + statement.issues)
    if has_errors:
        return 2
    return 1 if rec.discrepancies else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="stubmatch", description="Check an invented pilot pay statement against the schedule.")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("schedule", help="parse a schedule (.txt, .pdf or a PNG/JPG picture read with OCR)")
    s.add_argument("schedule")
    s.add_argument("--format", choices=("text", "json"), default="text")
    s.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE, help="OCR lines below this confidence go to manual review")
    s.set_defaults(func=cmd_schedule)
    a = sub.add_parser("audit", help="compare a statement with the pay the schedule should produce")
    a.add_argument("--schedule", required=True)
    a.add_argument("--statement", required=True)
    a.add_argument("--rates", required=True, help="rate card JSON")
    a.add_argument("--rate", action="append", metavar="SEAT:FLEET=RATE", help="override one hourly rate, e.g. CA:X50=215.00")
    a.add_argument("--format", choices=("text", "json"), default="text")
    a.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE, help="OCR lines below this confidence go to manual review")
    a.add_argument("--brief", action="store_true", help="one line per flag, without the explanation")
    a.set_defaults(func=cmd_audit)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ScheduleError, RateCardError, NoTextLayerError, OcrUnavailable, OSError, ValueError) as exc:
        print(f"stubmatch: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
