"""Render the sample schedule and statement to pictures, OCR them and measure what came back.

    python tools/ocr_measure.py                  print the table (3 font sizes, 5 noise seeds each)
    python tools/ocr_measure.py --save-dir out   also keep the pictures

The pictures are made here with Pillow: DejaVu Sans at 12, 16 and 24 px, grey text on a slightly off-white page with
Gaussian noise (sigma 8 of 255). The measure counts, per picture and over all of them:

* trips recovered exactly (the parsed trip equals the true trip, every leg, layover and total);
* pay lines recovered exactly;
* what did not come back exactly, split into: told to the user (a line sent to manual review, or a parser or statement
  total check that failed) and silent (parsed without any warning and still wrong).

The 12 px size is deliberately hard (a small phone screenshot). The numbers are printed as measured, not tuned for show.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

SIZES = (12, 16, 24)
SEEDS = (11, 12, 13, 14, 15)
SIGMA = 8.0
FONT_CANDIDATES = (
    os.environ.get("STUBMATCH_FONT", ""),
    "C:/Windows/Fonts/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
)


def find_font() -> str:
    for candidate in FONT_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    raise FileNotFoundError("DejaVuSans.ttf not found: install fonts-dejavu-core or set STUBMATCH_FONT")


def render_text_image(text: str, size: int, seed: int, sigma: float = SIGMA):
    """The text drawn line by line on a page with Gaussian noise; returns a grey PIL image."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype(find_font(), size)
    lines = text.splitlines()
    pitch = int(size * 1.4)
    width = int(max(font.getlength(line) for line in lines)) + 60
    page = Image.new("L", (width, pitch * len(lines) + 60), 245)
    draw = ImageDraw.Draw(page)
    for i, line in enumerate(lines):
        draw.text((30, 30 + i * pitch), line, font=font, fill=30)
    noisy = np.asarray(page, dtype=float) + np.random.default_rng(seed).normal(0, sigma, (page.height, page.width))
    return Image.fromarray(np.clip(noisy, 0, 255).astype("uint8"))


@dataclass
class Tally:
    total: int = 0
    exact: int = 0
    told: int = 0
    silent: int = 0
    failures: list[str] = field(default_factory=list)

    def add(self, other: "Tally") -> None:
        self.total += other.total
        self.exact += other.exact
        self.told += other.told
        self.silent += other.silent
        self.failures.extend(other.failures)


def measure_schedule(found, truth_text: str, min_confidence: float, label: str) -> Tally:
    from stubmatch.ocr import classify_lines
    from stubmatch.schedule import parse_schedule

    truth = parse_schedule(truth_text).trips
    result = classify_lines(found, min_confidence, label=label)
    tally = Tally(total=len(truth))
    try:
        got = parse_schedule(result.text)
    except Exception:  # no header read: nothing recovered, and the user is told because there is no schedule at all
        tally.told = len(truth)
        tally.failures.extend(f"{label} {t.trip_id}: no schedule header read" for t in truth)
        return tally
    got_by_id = {t.trip_id: t for t in got.trips}
    told_ids = {t.trip_id for t in got.trips if any(t.trip_id in i.message for i in got.issues)}
    for trip in truth:
        read = got_by_id.get(trip.trip_id)
        if read == trip and trip.trip_id not in told_ids:
            tally.exact += 1
        elif read is None and (result.review or got.issues) or trip.trip_id in told_ids:
            tally.told += 1
            tally.failures.append(f"{label} {trip.trip_id}: not recovered, user told ({len(result.review)} lines in review, {len(got.issues)} warnings)")
        else:
            tally.silent += 1
            tally.failures.append(f"{label} {trip.trip_id}: " + ("not on the page and nothing said" if read is None else "parsed with no warning and wrong"))
    extra = [t for t in got.trips if t.trip_id not in {x.trip_id for x in truth} and not any(t.trip_id in i.message for i in got.issues)]
    tally.silent += len(extra)
    tally.failures.extend(f"{label} {t.trip_id}: a trip that is not in the schedule, no warning" for t in extra)
    return tally


def measure_statement(found, truth_text: str, min_confidence: float, label: str) -> Tally:
    from stubmatch.ocr import classify_lines
    from stubmatch.statement import parse_statement

    truth = Counter((l.trip, l.code, l.minutes, l.rate, l.amount) for l in parse_statement(truth_text).lines)
    result = classify_lines(found, min_confidence, label=label)
    got = parse_statement(result.text)
    got_lines = Counter((l.trip, l.code, l.minutes, l.rate, l.amount) for l in got.lines)
    tally = Tally(total=sum(truth.values()))
    tally.exact = sum((truth & got_lines).values())
    missing, wrong = truth - got_lines, got_lines - truth
    caught = bool(result.review) or any(i.severity == "error" for i in got.issues)
    for line in missing.elements():
        if caught:
            tally.told += 1
            tally.failures.append(f"{label} {line[0]} {line[1]}: not recovered, user told ({len(result.review)} lines in review, {len(got.issues)} statement issues)")
        else:
            tally.silent += 1
            tally.failures.append(f"{label} {line[0]} {line[1]}: not recovered, no warning")
    if not caught:
        for line in wrong.elements():
            tally.failures.append(f"{label} {line[0]} {line[1]}: a line that is not on the statement, no warning")
    return tally


def run_measure(min_confidence: float = 70.0, sizes=SIZES, seeds=SEEDS, save_dir: Path | None = None, cache: dict | None = None):
    from stubmatch.ocr import ocr_lines

    cache = {} if cache is None else cache
    data = ROOT / "data"
    schedule_text = (data / "schedule.txt").read_text(encoding="utf-8")
    statement_text = (data / "statement.txt").read_text(encoding="utf-8")
    table: dict[tuple[str, int], Tally] = {}
    for kind, text, fn in (("schedule", schedule_text, measure_schedule), ("statement", statement_text, measure_statement)):
        for size in sizes:
            tally = Tally()
            for seed in seeds:
                key = (kind, size, seed)
                if key not in cache or save_dir:
                    image = render_text_image(text, size, seed)
                    if save_dir:
                        save_dir.mkdir(parents=True, exist_ok=True)
                        image.save(save_dir / f"{kind}_{size}px_seed{seed}.png")
                    cache[key] = ocr_lines(image)
                tally.add(fn(cache[key], text, min_confidence, f"{kind}-{size}px-seed{seed}"))
            table[(kind, size)] = tally
    return table


def format_table(table, min_confidence: float, sizes=SIZES, seeds=SEEDS) -> str:
    out = [f"OCR on rendered samples: DejaVu Sans, Gaussian noise sigma {SIGMA:g}, {len(seeds)} noise seeds per size, review threshold {min_confidence:g}", ""]
    out.append(f"{'':10} {'size':>5} {'items':>6} {'exact':>6} {'share':>7} {'told':>5} {'silent':>7}")
    for kind, unit in (("schedule", "trips"), ("statement", "pay lines")):
        sub = Tally()
        for size in sizes:
            t = table[(kind, size)]
            sub.add(t)
            out.append(f"{unit:10} {size:>3}px {t.total:>6} {t.exact:>6} {100 * t.exact / t.total:>6.1f}% {t.told:>5} {t.silent:>7}")
        out.append(f"{unit:10} {'all':>5} {sub.total:>6} {sub.exact:>6} {100 * sub.exact / sub.total:>6.1f}% {sub.told:>5} {sub.silent:>7}")
        out.append("")
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-confidence", type=float, default=70.0)
    parser.add_argument("--seeds", type=int, nargs="+", default=list(SEEDS), help="noise seeds to render")
    parser.add_argument("--sweep", action="store_true", help="also show the table at 0, 60, 70, 90 and 95")
    parser.add_argument("--save-dir", type=Path)
    parser.add_argument("--failures", action="store_true", help="list every item that did not come back exactly")
    args = parser.parse_args()
    cache: dict = {}
    seeds = tuple(args.seeds)
    table = run_measure(args.min_confidence, seeds=seeds, save_dir=args.save_dir, cache=cache)
    print(format_table(table, args.min_confidence, seeds=seeds))
    if args.sweep:
        for threshold in (0, 60, 70, 90, 95):
            print(format_table(run_measure(threshold, seeds=seeds, cache=cache), threshold, seeds=seeds))
    if args.failures:
        for t in table.values():
            for f in t.failures:
                print(f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
