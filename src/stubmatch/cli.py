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


def cmd_bid(args) -> int:
    from .bidding import Pilot, Problem, apply_swaps, generate_open_trips, generate_pilot, roster_value, solve, violations

    print("Lab model with invented rules: not an airline's bidding system.")
    trips = generate_open_trips(args.trips, args.seed)
    by_id = {t.trip_id: t for t in trips}
    max_credit, min_rest = int(args.max_credit * 60), int(args.min_rest * 60)
    pilot = generate_pilot("A", trips, args.seed + 1, max_credit=max_credit, min_rest=min_rest, days_off=args.days_off)
    problem = Problem(trips, pilot)
    best = solve(problem, time_limit=args.time_limit)
    print(f"{len(trips)} open trips, pilot A wants {len(pilot.prefs)}, {len(problem.eligible)} are eligible; "
          f"limits: {args.max_credit:g} h credit, {args.min_rest:g} h rest, {args.days_off} days off, {len(pilot.limits.blackout_days)} blackout days")
    print(f"picked {len(best.trip_ids)} trips, credit {fmt_hhmm(best.credit)}, preference-weighted credit {best.value}, "
          f"{'optimal' if best.optimal else 'best found before the time limit'} in {best.seconds:.2f}s")
    for trip_id in sorted(best.trip_ids, key=lambda i: by_id[i].start):
        t = by_id[trip_id]
        print(f"  {trip_id}  {t.start:%d%b %H:%M} to {t.end:%d%b %H:%M}  credit {fmt_hhmm(t.credit)}  weight {pilot.prefs[trip_id]}")
    broken = violations(problem, best.trip_ids)
    print(f"independent rule check: {'no rule broken' if not broken else broken}")
    if args.swap:
        other = generate_pilot("B", trips, args.seed + 2, max_credit=max_credit, min_rest=min_rest, days_off=args.days_off)
        left = Pilot("B", {k: v for k, v in other.prefs.items() if k not in best.trip_ids}, other.limits)
        roster_b = solve(Problem(trips, left), time_limit=args.time_limit).trip_ids
        now_a = generate_pilot("A", trips, args.seed + 3, max_credit=max_credit, min_rest=min_rest, days_off=args.days_off)
        now_b = generate_pilot("B", trips, args.seed + 4, max_credit=max_credit, min_rest=min_rest, days_off=args.days_off)
        pa = Pilot("A", {**now_a.prefs, **{t: pilot.prefs[t] for t in best.trip_ids if t not in now_a.prefs}}, pilot.limits)
        pb = Pilot("B", {**now_b.prefs, **{t: other.prefs[t] for t in roster_b if t not in now_b.prefs}}, other.limits)
        made, final_a, final_b = apply_swaps(trips, pa, best.trip_ids, pb, roster_b)
        print(f"swap finder: A holds {len(best.trip_ids)}, B holds {len(roster_b)}, both have changed their weights since the award; {len(made)} swap(s) help both")
        for s in made:
            print(f"  A gives {s.give_a} and gets {s.give_b}: A +{s.gain_a}, B +{s.gain_b}")
        print(f"  A value {roster_value(Problem(trips, pa), best.trip_ids)} -> {roster_value(Problem(trips, pa), final_a)}, "
              f"B value {roster_value(Problem(trips, pb), roster_b)} -> {roster_value(Problem(trips, pb), final_b)}")
    return 0 if not broken else 2


def cmd_pwa(args) -> int:
    from .pwa import build_pwa
    from .records import RecordError, schedule_from_dict, schedule_to_dict

    schedule = parse_schedule(_read(args.schedule, args).text)
    errors = [i for i in schedule.issues if i.severity == "error"]
    for line in _issue_lines("schedule", schedule.issues):
        print(line, file=sys.stderr)
    if errors:
        print("stubmatch: the schedule has errors, so no calendar was built", file=sys.stderr)
        return 2
    record = schedule_to_dict(schedule)
    try:
        schedule_from_dict(record)
    except RecordError as exc:
        print(f"stubmatch: {exc}", file=sys.stderr)
        return 2
    written = build_pwa(record, args.out)
    print(f"wrote {len(written)} files to {args.out}: serve that folder over http (python -m http.server) and open it once; after that it loads with the network off")
    return 0


def cmd_parse(args) -> int:
    from .llm import LlmConfig, parse_messy
    from .records import schedule_to_dict

    text = _read(args.text, args).text
    config = None
    if args.llm:
        config = LlmConfig.from_env()
        if config is None:
            print("stubmatch: --llm needs STUBMATCH_LLM_API_KEY or GROQ_API_KEY in the environment", file=sys.stderr)
            return 2
        print(f"sending the pasted text to {config.host} ({config.model}); use invented or non-sensitive text only", file=sys.stderr)
    outcome = parse_messy(text, config)
    for note in outcome.notes:
        print(f"note: {note}", file=sys.stderr)
    for item in outcome.review:
        print(f"manual review: {item}", file=sys.stderr)
    if args.format == "json":
        print(json.dumps({"source": outcome.source, "complete": outcome.complete,
                          "schedule": schedule_to_dict(outcome.schedule) if outcome.schedule else None,
                          "review": [str(i) for i in outcome.review], "notes": list(outcome.notes)}, indent=2))
    else:
        if outcome.schedule:
            print(f"read by: {outcome.source}  complete: {outcome.complete}  pilot {outcome.schedule.pilot}  {outcome.schedule.year}-{outcome.schedule.month:02d}")
            for t in outcome.schedule.trips:
                print(f"{t.trip_id}  {t.start.isoformat()}  {len(t.legs)} legs  block {fmt_hhmm(t.block_flown)}")
        else:
            print(f"read by: none  {len(outcome.review)} lines are on the manual review list")
    return 0 if outcome.complete else 2


def cmd_db(args) -> int:
    from . import db as store

    conn = store.connect(args.db)
    if args.db_command == "import":
        sched_doc, stmt_doc = _read(args.schedule, args), _read(args.statement, args)
        schedule, statement = parse_schedule(sched_doc.text), parse_statement(stmt_doc.text)
        errors = [i for i in schedule.issues + statement.issues if i.severity == "error"]
        if errors:
            for line in _issue_lines("input", errors):
                print(line, file=sys.stderr)
            print("stubmatch: an input has errors, so nothing was stored", file=sys.stderr)
            return 2
        result = store.audit_and_store(conn, schedule, sched_doc.text, statement, stmt_doc.text, _load_card(args))
        store.store_review_items(conn, list(sched_doc.review) + list(stmt_doc.review))
        word = "stored" if result.created else "already stored, nothing added"
        print(f"audit {result.audit_id} {word}: expected {fmt_money(result.expected_total)}, actual {fmt_money(result.actual_total)}, {result.open_flags} open flags")
        return 0
    if args.db_command == "resolve":
        try:
            store.set_status(conn, args.id, args.status, args.note)
        except KeyError as exc:
            print(f"stubmatch: {exc.args[0]}", file=sys.stderr)
            return 2
        print(f"discrepancy {args.id} is now {args.status}")
        return 0
    rows = store.open_discrepancies(conn)
    if args.format == "json":
        print(json.dumps({"open": [{**r.__dict__, "expected": str(r.expected), "actual": str(r.actual), "amount": str(r.amount)} for r in rows],
                          "total": str(store.open_total(conn))}, indent=2))
    else:
        print(f"{len(rows)} open discrepancies, total {fmt_money(store.open_total(conn))}")
        for r in rows:
            print(f"#{r.id:<3} {r.period} {r.trip} {r.code} {r.kind:<16} expected {fmt_money(r.expected):>9} actual {fmt_money(r.actual):>9} diff {fmt_money(r.amount):>9}")
    return 0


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
    d = sub.add_parser("db", help="a local SQLite store: import and audit, list open discrepancies, mark one resolved")
    dsub = d.add_subparsers(dest="db_command", required=True)
    di = dsub.add_parser("import", help="import a schedule and a statement, audit them and store every flag (safe to repeat)")
    di.add_argument("--db", required=True)
    di.add_argument("--schedule", required=True)
    di.add_argument("--statement", required=True)
    di.add_argument("--rates", required=True)
    di.add_argument("--rate", action="append", metavar="SEAT:FLEET=RATE")
    di.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE)
    do = dsub.add_parser("open", help="every open discrepancy with its amount")
    do.add_argument("--db", required=True)
    do.add_argument("--format", choices=("text", "json"), default="text")
    dr = dsub.add_parser("resolve", help="set the status of one discrepancy")
    dr.add_argument("--db", required=True)
    dr.add_argument("id", type=int)
    dr.add_argument("--status", choices=("open", "resolved", "disputed"), default="resolved")
    dr.add_argument("--note")
    d.set_defaults(func=cmd_db)
    m = sub.add_parser("parse", help="read messy pasted schedule text: a language model when --llm is given, then the rule parser, then a manual review list")
    m.add_argument("text", help="a text file, PDF or picture holding the pasted schedule")
    m.add_argument("--llm", action="store_true", help="send the text to the model named by the environment (invented or non-sensitive text only)")
    m.add_argument("--format", choices=("text", "json"), default="text")
    m.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE)
    m.set_defaults(func=cmd_parse)
    w = sub.add_parser("pwa", help="build an offline calendar (static page, manifest, service worker) from a schedule")
    w.add_argument("schedule")
    w.add_argument("--out", required=True, help="folder to write the calendar into")
    w.add_argument("--min-confidence", type=float, default=DEFAULT_MIN_CONFIDENCE)
    w.set_defaults(func=cmd_pwa)
    b = sub.add_parser("bid", help="lab model: choose a month of invented open trips with an integer program, optionally find swaps (needs the bid extra)")
    b.add_argument("--trips", type=int, default=40, help="how many invented open trips")
    b.add_argument("--seed", type=int, default=1)
    b.add_argument("--max-credit", type=float, default=85, help="hours of credit the pilot will fly")
    b.add_argument("--min-rest", type=float, default=10, help="hours of rest between trips")
    b.add_argument("--days-off", type=int, default=10)
    b.add_argument("--time-limit", type=float, default=60, help="seconds the solver may use")
    b.add_argument("--swap", action="store_true", help="also look for swaps between two pilots")
    b.set_defaults(func=cmd_bid)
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
