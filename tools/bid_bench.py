"""Measure the trip bidding optimizer: agreement with brute force, timing on larger generated months, swaps.

    python tools/bid_bench.py            full run (about a minute)
    python tools/bid_bench.py --quick    fewer instances

Everything here is invented data from stubmatch.bidding.generate_open_trips and generate_pilot. It is a lab model with
invented rules, not an airline's bidding system.
"""

from __future__ import annotations

import argparse
import platform
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from stubmatch.bidding import (  # noqa: E402
    Pilot, Problem, apply_swaps, brute_force, generate_open_trips, generate_pilot, roster_value, solve, violations,
)


def agreement(instances: int) -> None:
    agreed = nontrivial = 0
    for seed in range(instances):
        n = 12 + seed % 7  # 12 to 18 open trips
        trips = generate_open_trips(n, seed)
        problem = Problem(trips, generate_pilot("A", trips, 1000 + seed, wants=0.85, max_credit=(30 + seed % 40) * 60, days_off=8 + seed % 8))
        solved = solve(problem)
        value, _ = brute_force(problem)
        agreed += solved.value == value and solved.optimal and not violations(problem, solved.trip_ids)
        nontrivial += len(solved.trip_ids) >= 2
    print(f"agreement with brute force: {agreed} of {instances} instances (12 to 18 open trips each) gave the same best value with no rule broken; {nontrivial} of them picked 2 or more trips")


def timing(sizes, label: str, **limits) -> None:
    print(f"\n{label}\n{'open trips':>10} {'wanted':>7} {'eligible':>9} {'picked':>7} {'optimal':>8} {'seconds':>8}")
    for n in sizes:
        trips = generate_open_trips(n, 7)
        problem = Problem(trips, generate_pilot("A", trips, 8, **limits))
        solved = solve(problem, time_limit=120)
        assert not violations(problem, solved.trip_ids)
        print(f"{n:>10} {len(problem.pilot.prefs):>7} {len(problem.eligible):>9} {len(solved.trip_ids):>7} {str(solved.optimal):>8} {solved.seconds:>8.2f}")


def one_pair(seed: int):
    """A month of 60 open trips awarded to A then B on award preferences, then both pilots change their weights."""
    trips = generate_open_trips(60, seed)
    award_a = generate_pilot("A", trips, seed + 1, wants=0.7, max_credit=70 * 60)
    award_b = generate_pilot("B", trips, seed + 2, wants=0.7, max_credit=70 * 60)
    ra = solve(Problem(trips, award_a)).trip_ids
    rb = solve(Problem(trips, Pilot("B", {k: v for k, v in award_b.prefs.items() if k not in ra}, award_b.limits))).trip_ids
    now_a = generate_pilot("A", trips, seed + 3, wants=0.7, max_credit=70 * 60)
    now_b = generate_pilot("B", trips, seed + 4, wants=0.7, max_credit=70 * 60)
    pa = Pilot("A", {**now_a.prefs, **{t: award_a.prefs[t] for t in ra if t not in now_a.prefs}}, award_a.limits)
    pb = Pilot("B", {**now_b.prefs, **{t: award_b.prefs[t] for t in rb if t not in now_b.prefs}}, award_b.limits)
    return trips, pa, ra, pb, rb


def swap_demo(pairs: int) -> None:
    with_swaps, shown = 0, None
    for seed in range(0, pairs * 10, 10):
        trips, pa, ra, pb, rb = one_pair(seed)
        made, fa, fb = apply_swaps(trips, pa, ra, pb, rb)
        pr_a, pr_b = Problem(trips, pa), Problem(trips, pb)
        assert not violations(pr_a, fa) and not violations(pr_b, fb)
        assert not made or (roster_value(pr_a, fa) > roster_value(pr_a, ra) and roster_value(pr_b, fb) > roster_value(pr_b, rb))
        if made:
            with_swaps += 1
            shown = shown or (seed, len(ra), len(rb), made, roster_value(pr_a, ra), roster_value(pr_a, fa), roster_value(pr_b, rb), roster_value(pr_b, fb))
    print(f"\nswaps: {pairs} generated pairs of pilots (60 open trips a month, weights changed after the award): "
          f"a swap that helps both existed in {with_swaps}; every final roster passed the independent rule check")
    if shown:
        seed, na, nb, made, a0, a1, b0, b1 = shown
        print(f"  first one (seed {seed}): A held {na} trips, B held {nb}; {len(made)} swap(s) applied in turn; A value {a0} -> {a1}, B value {b0} -> {b1}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    import scipy

    print(f"scipy {scipy.__version__} milp (HiGHS), python {platform.python_version()}")
    agreement(60 if args.quick else 300)
    sizes = (100, 400) if args.quick else (100, 400, 1000, 2000)
    timing(sizes, "timing, usual limits (85 h credit, 10 h rest, 10 days off)", wants=0.6)
    timing(sizes, "timing, loose limits (140 h credit, 4 h rest, no days off: more trips fit, a harder search)", wants=0.9, max_credit=140 * 60, min_rest=4 * 60, days_off=0)
    swap_demo(20 if args.quick else 100)
    return 0


if __name__ == "__main__":
    sys.exit(main())
