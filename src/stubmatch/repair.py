"""Repair the characters an OCR engine confuses, but only where the line layout makes the right answer certain.

OCR reads a 0 as an O, a 5 as an S, a Z as a 2. The schedule and statement layouts say which slots hold digits
and which hold letters (the day in 02MAR is two digits, the station in ZZA is three letters), so a letter in a digit
slot has one likely meaning. Each repair is returned as a Correction so it is shown, never silent, and a line that
would need more than `max_changes` edits is not repaired at all (the caller sends it to manual review).

Pure functions on strings: no OCR engine is needed to use or test this module.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "l": "1", "|": "1", "S": "5", "Z": "2", "B": "8", "G": "6"}
TO_LETTER = {"0": "O", "1": "I", "5": "S", "2": "Z", "8": "B", "6": "G"}

# Token templates: # = a digit, @ = a capital letter, anything else must match exactly. "#+" is a run of digits,
# "#:##" a duration and "#.##" an amount.
SCHEDULE_TEMPLATES: dict[str, list[str]] = {
    "TRIP": ["TRIP", "TR####", "START", "##@@@"],
    "LEG": ["LK###", "@@@", "@@@", "##@@@", "####", "####", "BLK", "#:##", "REG", "N###@@"],
    "LAYOVER": ["LAYOVER", "@@@", "#:##", "HOTEL"],
    "TOTAL": ["TOTAL", "BLK", "#:##", "CREDIT", "#:##", "TAFB", "#:##"],
}
STATEMENT_TEMPLATE = ["#+", "@@@", "TR####", "#:##", "#.##", "#.##"]

NOISE_CHARS = re.compile(r"[\s'.,;_~`\"]+")
MONTH_TOKEN = re.compile(r"^[0-9OQDIlSZBG]{4}-[0-9OQDIlSZBG]{2}$")


@dataclass(frozen=True)
class Correction:
    line: int
    before: str
    after: str

    def __str__(self) -> str:
        return f"line {self.line}: {self.before!r} read as {self.after!r}"


def fix_token(token: str, template: str) -> str | None:
    """The token corrected to fit the template, or None when it cannot fit (wrong length or an impossible character)."""
    if template == "#:##":
        hours, sep, minutes = token.partition(":")
        if not sep or not hours or len(minutes) != 2:
            return None
        fixed_h, fixed_m = fix_token(hours, "#" * len(hours)), fix_token(minutes, "##")
        return None if fixed_h is None or fixed_m is None else f"{fixed_h}:{fixed_m}"
    if template == "#.##":
        whole, sep, frac = token.replace(",", "").partition(".")
        if not sep or not whole.lstrip("-") or len(frac) != 2:
            return None
        sign = "-" if whole.startswith("-") else ""
        fixed_w, fixed_f = fix_token(whole.lstrip("-"), "#" * len(whole.lstrip("-"))), fix_token(frac, "##")
        return None if fixed_w is None or fixed_f is None else f"{sign}{fixed_w}.{fixed_f}"
    if template == "#+":
        return fix_token(token, "#" * len(token)) if token else None
    if len(token) != len(template):
        return None
    out = []
    for ch, slot in zip(token, template):
        if slot == "#":
            ch = ch if ch.isdigit() else TO_DIGIT.get(ch, "")
        elif slot == "@":
            ch = ch if ch.isalpha() and ch.isupper() else TO_LETTER.get(ch, "")
        elif ch != slot:
            return None
        if not ch:
            return None
        out.append(ch)
    return "".join(out)


def _tokens(line: str, statement: bool) -> list[str]:
    if statement:
        return line.split()
    parts = []
    for chunk in NOISE_CHARS.split(line.strip()):
        if not chunk:
            continue
        if MONTH_TOKEN.match(chunk):
            parts.append(chunk)
        else:
            parts.extend(p for p in chunk.split("-") if p)
    return parts


def _edits(before: str, after: str) -> int:
    return sum(1 for a, b in zip(before, after) if a != b) + abs(len(before) - len(after))


def repair_line(line: str, number: int = 0, max_changes: int = 3) -> tuple[str, list[Correction]]:
    """Return the line with confusable characters repaired where the layout is certain, and the corrections made.

    A line that is not recognised as one of the known layouts, or whose tokens cannot fit the template, comes back
    unchanged with no corrections. The result of a repair is always a line the strict parsers accept or the original line.
    """
    original = line
    tokens = _tokens(line, statement=False)
    if not tokens:
        return line, []
    first = tokens[0]
    if first.startswith("TRIP") or first == "TRIP":
        kind = "TRIP"
    elif re.match(r"^LK[0-9OQDIlSZBG]{3}$", first) and len(tokens) >= 10:
        kind = "LEG"
    elif first == "LAYOVER":
        kind = "LAYOVER"
    elif first == "TOTAL":
        kind = "TOTAL" if len(tokens) >= 2 and tokens[1] == "BLK" else "STATEMENT_TOTAL"
    else:
        kind = ""
    if kind == "STATEMENT_TOTAL":
        return line, []
    if not kind:
        st_tokens = _tokens(line, statement=True)
        if len(st_tokens) == 6 and fix_token(st_tokens[1], "@@@") in ("PAY", "PRM", "PDM"):
            fixed = [fix_token(t, tpl) for t, tpl in zip(st_tokens, STATEMENT_TEMPLATE)]
            if None in fixed or fixed[1] not in ("PAY", "PRM", "PDM"):
                return line, []
            return _accept(original, " ".join(fixed), number, max_changes)
        return line, []
    template = SCHEDULE_TEMPLATES[kind]
    if kind == "TRIP" and len(tokens) >= 2 and not tokens[0] == "TRIP":
        # "TRIPTR1001" glued together: split it back
        if tokens[0].startswith("TRIP") and len(tokens[0]) > 4:
            tokens = ["TRIP", tokens[0][4:]] + tokens[1:]
    if len(tokens) < len(template):
        return line, []
    fixed = [fix_token(t, tpl) for t, tpl in zip(tokens, template)]
    if None in fixed:
        return line, []
    rest = tokens[len(template):]
    if kind == "TRIP" and any(r not in ("PREM", "FLEET") and not re.fullmatch(r"\w+", r) for r in rest):
        return line, []
    if kind in ("LEG", "TOTAL") and rest:
        return line, []
    return _accept(original, " ".join(fixed + rest), number, max_changes)


def _accept(original: str, repaired: str, number: int, max_changes: int) -> tuple[str, list[Correction]]:
    normalised = " ".join(original.split())
    if repaired == normalised:
        return repaired, []
    if _edits(normalised, repaired) > max_changes:
        return original, []
    return repaired, [Correction(number, normalised, repaired)]
