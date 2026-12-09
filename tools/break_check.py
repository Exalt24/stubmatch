"""Break the rules on purpose and check that the tests notice.

    python tools/break_check.py            run every break, exit 1 if any survives
    python tools/break_check.py --list     print the breaks without running them

Each break is one small edit to a copy of the source (a rounding rule, a sign, a guarantee, a duplicate check...).
The test suite runs against the copy and must fail. A break the tests do not catch is a rule nobody is testing.
The real source is never touched.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (name, file under src/stubmatch, [(old text, new text), ...])
BREAKS = [
    ("rounding goes down instead of half-up", "money.py", [("quantize(CENT, rounding=ROUND_HALF_UP)", "quantize(CENT, rounding=ROUND_DOWN)")]),
    ("pay ignores the minutes past the hour", "money.py", [("dec(hourly_rate) * minutes / 60", "dec(hourly_rate) * (minutes // 60)")]),
    ("allocate drops a leftover cent", "money.py", [("for i in order[:leftover]:", "for i in order[:max(leftover - 1, 0)]:")]),
    ("a float is accepted as money", "money.py", [("isinstance(value, bool) or isinstance(value, float)", "isinstance(value, bool)"), ("(str, int)", "(str, int, float)")]),
    ("minimum daily guarantee removed", "pay.py", [("max(block, card.min_daily_credit)", "block")]),
    ("premium pays the whole multiplier on top", "pay.py", [("hourly * (card.premium_multiplier - 1)", "hourly * card.premium_multiplier")]),
    ("per diem counts block time, not time away", "pay.py", [("PER_DIEM, trip.tafb, card.per_diem_per_hour, pay_for(trip.tafb,", "PER_DIEM, trip.block_flown, card.per_diem_per_hour, pay_for(trip.block_flown,")]),
    ("duplicate lines are not recognised", "reconcile.py", [("if surplus and len(act) > len(exp):", "if False:")]),
    ("discrepancy sign flipped", "reconcile.py", [("e_amt, a_amt, a_amt - e_amt, detail", "e_amt, a_amt, e_amt - a_amt, detail")]),
    ("lines compared by total only", "reconcile.py", [("if Counter(l.signature() for l in e_lines) == Counter(l.signature() for l in a_lines):", "if _total(e_lines) == _total(a_lines):")]),
    ("a wrong rate is never named", "reconcile.py", [("    if e.rate != a.rate:", "    if False:")]),
    ("a missing trip is called a missing line", "reconcile.py", [("        if trip not in act_trips:", "        if False:")]),
    ("an unexpected trip is called an unexpected line", "reconcile.py", [("        if trip not in exp_trips:", "        if False:")]),
    ("H:MM loses its minutes", "schedule.py", [("return int(hours) * 60 + int(minutes)", "return int(hours) * 60")]),
    ("an overnight leg arrives the same day", "schedule.py", [("if self.arr < self.dep else end", "if self.arr > self.dep else end")]),
    ("duty day keeps only its last leg", "schedule.py", [("days[leg.day] = days.get(leg.day, 0) + leg.block", "days[leg.day] = leg.block")]),
    ("statement total is not checked", "statement.py", [("        if summed != total:", "        if False:")]),
    ("premium multiplier below 1 allowed", "rates.py", [("if self.premium_multiplier < 1:", "if self.premium_multiplier < 0:")]),
    ("rate card numbers read as float", "rates.py", [("json.loads(text, parse_float=Decimal, parse_int=Decimal)", "json.loads(text)")]),
    ("a PDF with no text is accepted", "pdf.py", [("    if not text.strip():", "    if False:")]),
    ("audit always exits 0", "cli.py", [("return 1 if rec.discrepancies else 0", "return 0")]),
]


def run_tests(work: Path) -> tuple[int, str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH="")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-x", "-q", "--no-header"],
        cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", timeout=420,
    )
    return proc.returncode, proc.stdout + proc.stderr


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    if args.list:
        for i, (name, file, _) in enumerate(BREAKS, start=1):
            print(f"{i:2d}. {file:13s} {name}")
        return 0

    survivors = []
    with tempfile.TemporaryDirectory(prefix="stubmatch-break-") as tmp:
        work = Path(tmp) / "copy"
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__", ".hypothesis", ".pytest_cache", "*.egg-info"))
        code, out = run_tests(work)
        if code != 0:
            print("The unbroken code already fails its tests; fix that first.\n" + out[-2000:])
            return 2
        print(f"baseline: tests pass on the unbroken copy ({next((l for l in reversed(out.splitlines()) if ' passed' in l), '').strip('= ')})")
        for i, (name, file, edits) in enumerate(BREAKS, start=1):
            target = work / "src" / "stubmatch" / file
            original = (ROOT / "src" / "stubmatch" / file).read_text(encoding="utf-8")
            broken = original
            for old, new in edits:
                if broken.count(old) != 1:
                    print(f"{i:2d}. BROKEN BREAK (text found {broken.count(old)} times in {file}): {old!r}")
                    return 2
                broken = broken.replace(old, new)
            target.write_text(broken, encoding="utf-8")
            started = time.time()
            code, out = run_tests(work)
            target.write_text(original, encoding="utf-8")
            verdict = "caught" if code != 0 else "SURVIVED"
            failed = next((l for l in out.splitlines() if l.startswith("FAILED")), "")
            print(f"{i:2d}. {verdict:8s} {name}  [{time.time() - started:.0f}s]  {failed[:90]}")
            if code == 0:
                survivors.append(name)
    caught = len(BREAKS) - len(survivors)
    print(f"\n{caught} of {len(BREAKS)} breaks caught by the tests")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
