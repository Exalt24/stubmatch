"""One live run of the model reader on the invented messy sample, scored against the answer key.

    GROQ_API_KEY=... python tools/llm_live.py          (the key is read from the environment and never printed)

The pasted text is data/schedule_messy.txt, written by tools/make_messy.py from data/schedule.txt. The score counts trips
that equal the answer key exactly (every leg, layover, hotel and total). Only invented data is sent.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from stubmatch.llm import LlmConfig, parse_messy  # noqa: E402
from stubmatch.schedule import parse_schedule  # noqa: E402


def main() -> int:
    config = LlmConfig.from_env()
    if config is None:
        print("no STUBMATCH_LLM_API_KEY or GROQ_API_KEY in the environment")
        return 2
    text = (ROOT / "data" / "schedule_messy.txt").read_text(encoding="utf-8")
    truth = parse_schedule((ROOT / "data" / "schedule.txt").read_text(encoding="utf-8"))
    started = time.perf_counter()
    outcome = parse_messy(text, config)
    seconds = time.perf_counter() - started
    print(f"provider host {config.host}, model {config.model}, {seconds:.1f}s")
    print(f"read by: {outcome.source}, complete: {outcome.complete}")
    for note in outcome.notes:
        print(f"note: {note}")
    for item in outcome.review:
        print(f"review: {item}")
    if outcome.schedule is None:
        print("no schedule came back")
        return 1
    got = {t.trip_id: t for t in outcome.schedule.trips}
    exact = [t.trip_id for t in truth.trips if got.get(t.trip_id) == t]
    wrong = [t.trip_id for t in truth.trips if t.trip_id not in exact]
    print(f"trips equal to the answer key: {len(exact)} of {len(truth.trips)}; not equal: {wrong or 'none'}")
    header = (outcome.schedule.pilot, outcome.schedule.base, outcome.schedule.seat, outcome.schedule.fleet, outcome.schedule.year, outcome.schedule.month)
    print(f"header equal to the answer key: {header == (truth.pilot, truth.base, truth.seat, truth.fleet, truth.year, truth.month)}")
    return 0 if not wrong else 1


if __name__ == "__main__":
    sys.exit(main())
