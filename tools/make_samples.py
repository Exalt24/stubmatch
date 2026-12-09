"""Build the sample statements and the sample PDFs from data/schedule.txt.

    python tools/make_samples.py

Writes data/statement_clean.txt (pays exactly what the rules say), data/statement.txt (the same
statement with six planted faults) and a text-layer PDF of the schedule and of the faulty statement. All invented.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from stubmatch.money import pay_for  # noqa: E402
from stubmatch.pay import PAY, PER_DIEM, PayLine, expected_lines  # noqa: E402
from stubmatch.rates import load_rate_card  # noqa: E402
from stubmatch.schedule import parse_schedule  # noqa: E402
from stubmatch.statement import render_statement  # noqa: E402

DATA = ROOT / "data"


def plant_faults(lines: list[PayLine]) -> list[PayLine]:
    out: list[PayLine] = []
    for l in lines:
        if l.trip == "TR1002" and l.code == PAY:  # paid at 205.00 an hour instead of 210.00
            l = PayLine(l.trip, l.code, l.minutes, Decimal("205.00"), pay_for(l.minutes, "205.00"))
        elif l.trip == "TR1003" and l.code == PAY:  # 6:15 credited instead of 6:45
            l = PayLine(l.trip, l.code, 375, l.rate, pay_for(375, l.rate))
        elif l.trip == "TR1004":  # the whole trip left off
            continue
        elif l.trip == "TR1006" and l.code == PER_DIEM:  # per diem left off
            continue
        out.append(l)
        if l.trip == "TR1005" and l.code == PAY:  # paid twice
            out.append(l)
    out.append(PayLine("TR1099", PAY, 180, Decimal("210.00"), pay_for(180, "210.00")))  # a trip that is not on the schedule
    return out


def write_pdf(text: str, path: Path) -> None:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    lines = text.splitlines()
    per_page = 50
    c = canvas.Canvas(str(path), pagesize=letter, invariant=1)
    for page, start in enumerate(range(0, len(lines), per_page), start=1):
        c.setFont("Courier", 10)
        y = 760
        for line in lines[start:start + per_page]:
            c.drawString(54, y, line)
            y -= 13
        c.drawString(54, 40, f"PAGE {page}")
        c.showPage()
    c.save()


def main() -> None:
    schedule_text = (DATA / "schedule.txt").read_text(encoding="utf-8")
    schedule = parse_schedule(schedule_text)
    card = load_rate_card(DATA / "rates.json")
    clean = expected_lines(schedule, card)
    faulty = plant_faults(clean)
    args = (schedule.pilot, schedule.year, schedule.month)
    clean_text = render_statement(*args, clean)
    faulty_text = render_statement(*args, faulty)
    (DATA / "statement_clean.txt").write_text(clean_text, encoding="utf-8")
    (DATA / "statement.txt").write_text(faulty_text, encoding="utf-8")
    write_pdf(schedule_text, DATA / "schedule.pdf")
    write_pdf(faulty_text, DATA / "statement.pdf")
    print(f"clean statement {len(clean)} lines, faulty statement {len(faulty)} lines")


if __name__ == "__main__":
    main()
