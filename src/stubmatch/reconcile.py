"""Line by line reconciliation of expected pay against actual pay.

Both sides are grouped by (trip, code). A group whose lines are the same on both sides passes. Any other group is
flagged once, with the signed amount (actual minus expected, negative means underpaid). Because every differing group
is flagged with its full difference, the flagged amounts always add up to the difference between the two totals.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .money import fmt_money
from .pay import PayLine
from .schedule import fmt_hhmm

MISSING_TRIP = "MISSING_TRIP"
MISSING_LINE = "MISSING_LINE"
UNEXPECTED_TRIP = "UNEXPECTED_TRIP"
UNEXPECTED_LINE = "UNEXPECTED_LINE"
DUPLICATE_LINE = "DUPLICATE_LINE"
WRONG_RATE = "WRONG_RATE"
SHORT_CREDIT = "SHORT_CREDIT"
EXTRA_CREDIT = "EXTRA_CREDIT"
AMOUNT_MISMATCH = "AMOUNT_MISMATCH"

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class Discrepancy:
    kind: str
    trip: str
    code: str
    expected: Decimal
    actual: Decimal
    amount: Decimal  # actual minus expected
    detail: str


@dataclass(frozen=True)
class Reconciliation:
    expected_total: Decimal
    actual_total: Decimal
    discrepancies: tuple[Discrepancy, ...]

    @property
    def net(self) -> Decimal:
        return self.actual_total - self.expected_total

    @property
    def flagged_keys(self) -> set[tuple[str, str]]:
        return {(d.trip, d.code) for d in self.discrepancies}


def _group(lines: list[PayLine]) -> dict[tuple[str, str], list[PayLine]]:
    groups: dict[tuple[str, str], list[PayLine]] = defaultdict(list)
    for line in lines:
        groups[(line.trip, line.code)].append(line)
    return groups


def _total(lines: list[PayLine]) -> Decimal:
    return sum((l.amount for l in lines), ZERO)


def _classify(key: tuple[str, str], exp: list[PayLine], act: list[PayLine], exp_trips: set[str], act_trips: set[str]) -> tuple[str, str]:
    trip, code = key
    if not exp:
        if trip not in exp_trips:
            return UNEXPECTED_TRIP, f"trip {trip} is not on the schedule"
        return UNEXPECTED_LINE, f"{code} line has no expected counterpart on trip {trip}"
    if not act:
        if trip not in act_trips:
            return MISSING_TRIP, f"trip {trip} has no line on the statement"
        return MISSING_LINE, f"trip {trip} is paid but has no {code} line"
    exp_count, act_count = Counter(l.signature() for l in exp), Counter(l.signature() for l in act)
    surplus = act_count - exp_count
    if surplus and len(act) > len(exp):
        extra = next(iter(surplus))
        return DUPLICATE_LINE, f"{code} appears {len(act)} times, expected {len(exp)} (extra line {fmt_hhmm(extra[0])} at {extra[1]})"
    if len(act) < len(exp):
        return MISSING_LINE, f"{code} appears {len(act)} times, expected {len(exp)}"
    pairs = list(zip(sorted(exp, key=PayLine.signature), sorted(act, key=PayLine.signature)))
    e, a = next((p for p in pairs if p[0].signature() != p[1].signature()), pairs[0])
    if e.rate != a.rate:
        return WRONG_RATE, f"{code} rate is {a.rate} per hour, expected {e.rate}"
    if e.minutes != a.minutes:
        word, kind = ("short", SHORT_CREDIT) if a.minutes < e.minutes else ("over", EXTRA_CREDIT)
        return kind, f"{code} hours {fmt_hhmm(a.minutes)} are {word} of the expected {fmt_hhmm(e.minutes)}"
    return AMOUNT_MISMATCH, f"{code} hours and rate match but the amount is {a.amount}, expected {e.amount}"


def reconcile(expected: list[PayLine], actual: list[PayLine]) -> Reconciliation:
    exp, act = _group(expected), _group(actual)
    exp_trips, act_trips = {l.trip for l in expected}, {l.trip for l in actual}
    found: list[Discrepancy] = []
    for key in sorted(set(exp) | set(act)):
        e_lines, a_lines = exp.get(key, []), act.get(key, [])
        if Counter(l.signature() for l in e_lines) == Counter(l.signature() for l in a_lines):
            continue
        kind, detail = _classify(key, e_lines, a_lines, exp_trips, act_trips)
        e_amt, a_amt = _total(e_lines), _total(a_lines)
        found.append(Discrepancy(kind, key[0], key[1], e_amt, a_amt, a_amt - e_amt, detail))
    return Reconciliation(_total(expected), _total(actual), tuple(found))


def render_text(rec: Reconciliation, brief: bool = False) -> str:
    verdict = "underpaid" if rec.net < 0 else "overpaid" if rec.net > 0 else "level"
    out = [
        f"Expected pay  {fmt_money(rec.expected_total):>12}",
        f"Actual pay    {fmt_money(rec.actual_total):>12}",
        f"Net           {fmt_money(rec.net):>12}  ({verdict})",
        f"Flagged lines {len(rec.discrepancies):>12}",
        "",
    ]
    if brief and rec.discrepancies:
        out.append(f"{'trip':<6} {'line':<4} {'flag':<16} {'expected':>9} {'actual':>9} {'diff':>9}")
    for d in rec.discrepancies:
        if brief:
            out.append(f"{d.trip} {d.code:<4} {d.kind:<16} {fmt_money(d.expected):>9} {fmt_money(d.actual):>9} {fmt_money(d.amount):>9}")
            continue
        out.append(f"{d.trip} {d.code}  {d.kind:<16} expected {fmt_money(d.expected):>9}  actual {fmt_money(d.actual):>9}  diff {fmt_money(d.amount):>9}")
        out.append(f"           {d.detail}")
    if not rec.discrepancies:
        out.append("Every line matches.")
    return "\n".join(out)
