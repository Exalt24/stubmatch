"""Earnings statement: a tolerant parser and a renderer for the same invented layout."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from .money import cents, dec, fmt_money
from .pay import CODES, PayLine
from .schedule import UNREADABLE_LINE, Issue, fmt_hhmm, parse_hhmm

HEADER = re.compile(r"^PILOT\s+(\w+)\s+PERIOD\s+(\d{4})-(\d{2})$")
LINE = re.compile(r"^(\d+)\s+(PAY|PRM|PDM)\s+(TR\d{4})\s+(\d{1,3}:\d{2})\s+([\d,]+\.\d{2})\s+(-?[\d,]+\.\d{2})$")
TOTAL = re.compile(r"^TOTAL\s+GROSS\s+(-?[\d,]+\.\d{2})$")
NOISE = re.compile(r"(INVENTED SAMPLE DATA|^PAGE\s+\d+|^LINE\s+CODE\b)", re.IGNORECASE)


@dataclass(frozen=True)
class Statement:
    pilot: str
    year: int
    month: int
    lines: tuple[PayLine, ...]
    line_numbers: tuple[int, ...]
    printed_total: Decimal | None
    issues: tuple[Issue, ...]


def _money(text: str) -> Decimal:
    return dec(text.replace(",", ""))


def parse_statement(text: str) -> Statement:
    issues: list[Issue] = []
    header = None
    lines: list[PayLine] = []
    numbers: list[int] = []
    total: Decimal | None = None
    for number, raw in enumerate(text.splitlines(), start=1):
        line = " ".join(raw.split())
        if line == UNREADABLE_LINE:
            issues.append(Issue("warning", number, "UNREADABLE_LINE", "a line of the picture could not be read; it is on the manual review list"))
            continue
        if not line or NOISE.search(line):
            continue
        if (m := HEADER.match(line)) and header is None:
            header = (m[1], int(m[2]), int(m[3]))
        elif m := LINE.match(line):
            lines.append(PayLine(m[3], m[2], parse_hhmm(m[4]), _money(m[5]), _money(m[6])))
            numbers.append(number)
        elif m := TOTAL.match(line):
            if total is not None:
                issues.append(Issue("error", number, "DUPLICATE_TOTAL", "a second TOTAL GROSS line"))
            total = _money(m[1])
        else:
            issues.append(Issue("warning", number, "UNRECOGNISED_LINE", f"not read: {line!r}"))
    if header is None:
        issues.append(Issue("error", None, "NO_HEADER", "no PILOT ... PERIOD header line found"))
        header = ("", 0, 0)
    if total is None:
        issues.append(Issue("error", None, "NO_TOTAL", "no TOTAL GROSS line, so the statement cannot be self-checked"))
    else:
        summed = sum((l.amount for l in lines), Decimal("0.00"))
        if summed != total:
            issues.append(Issue("error", None, "STATEMENT_TOTAL_MISMATCH",
                                f"lines add up to {fmt_money(summed)} but the statement prints {fmt_money(total)}"))
    return Statement(header[0], header[1], header[2], tuple(lines), tuple(numbers), total, tuple(issues))


def render_statement(pilot: str, year: int, month: int, lines: list[PayLine], total: Decimal | None = None) -> str:
    """Write lines in the layout parse_statement reads. The printed total defaults to the true sum."""
    for l in lines:
        if l.code not in CODES:
            raise ValueError(f"unknown pay code {l.code}")
    out = [
        "LARKSPUR AIR  EARNINGS STATEMENT  (INVENTED SAMPLE DATA)",
        f"PILOT {pilot}  PERIOD {year}-{month:02d}",
        "LINE CODE TRIP HOURS RATE AMOUNT",
    ]
    for i, l in enumerate(lines, start=1):
        out.append(f"{i} {l.code} {l.trip} {fmt_hhmm(l.minutes)} {l.rate:.2f} {l.amount:.2f}")
    grand = total if total is not None else sum((l.amount for l in lines), Decimal("0.00"))
    out.append(f"TOTAL GROSS {cents(grand):.2f}")
    return "\n".join(out) + "\n"
