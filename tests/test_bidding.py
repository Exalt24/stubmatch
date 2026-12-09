"""The bidding optimizer: hand cases for each rule, brute-force agreement, rules that cannot be broken, swaps and timing."""

import itertools
from dataclasses import replace
from datetime import date, datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stubmatch.bidding import (
    BiddingError, BidTrip, Limits, Pilot, Problem, apply_swaps, brute_force, find_swaps, generate_open_trips, generate_pilot,
    in_conflict, roster_value, solve, violations,
)

from strategies import bid_problems, bid_trips, pilots_for

H = 60


def trip(tid, day, hour, hours, credit):
    start = datetime(2026, 3, day, hour)
    end = start + timedelta(hours=hours)
    days = frozenset(start.date() + timedelta(days=i) for i in range((end.date() - start.date()).days + 1))
    return BidTrip(tid, start, end, credit * H, credit * H, days)


def pilot(prefs, max_credit=100, min_rest=10, days_off=0, blackout=()):
    return Pilot("A", prefs, Limits(2026, 3, max_credit * H, min_rest * H, days_off, frozenset(date(2026, 3, d) for d in blackout)))


def best(trips, p, extra=()):
    return solve(Problem(tuple(trips), p, frozenset(frozenset(e) for e in extra)))


# ---- hand worked cases, one rule at a time -----------------------------------------------------------------------

def test_with_no_limit_binding_every_wanted_trip_is_taken():
    trips = [trip("T1", 1, 8, 10, 10), trip("T2", 5, 8, 10, 10), trip("T3", 9, 8, 10, 10)]
    r = best(trips, pilot({"T1": 5, "T2": 5, "T3": 5}))
    assert r.trip_ids == ("T1", "T2", "T3") and r.value == 3 * 5 * 10 * H and r.optimal


def test_overlapping_trips_cannot_both_be_taken_and_the_heavier_weight_wins():
    trips = [trip("T1", 1, 8, 30, 10), trip("T2", 2, 8, 30, 10)]  # T1 runs to 14:00 on the 2nd
    r = best(trips, pilot({"T1": 4, "T2": 9}))
    assert r.trip_ids == ("T2",)


def test_rest_between_trips_decides_whether_two_trips_fit():
    t1, t2 = trip("T1", 1, 8, 10, 10), trip("T2", 1, 23, 5, 10)  # 5 hours between 18:00 and 23:00
    assert best([t1, t2], pilot({"T1": 5, "T2": 5}, min_rest=4)).trip_ids == ("T1", "T2")
    assert len(best([t1, t2], pilot({"T1": 5, "T2": 5}, min_rest=6)).trip_ids) == 1


def test_the_credit_limit_binds():
    trips = [trip("T1", 1, 8, 5, 30), trip("T2", 5, 8, 5, 30), trip("T3", 9, 8, 5, 30)]
    r = best(trips, pilot({"T1": 5, "T2": 5, "T3": 5}, max_credit=70))
    assert len(r.trip_ids) == 2 and r.credit == 60 * H


def test_days_off_binds():
    trips = [trip("T1", 1, 8, 2 * 24, 20), trip("T2", 10, 8, 2 * 24, 20), trip("T3", 20, 8, 2 * 24, 20)]  # 3 days each = 9 days worked
    assert len(best(trips, pilot({"T1": 5, "T2": 5, "T3": 5}, days_off=22)).trip_ids) == 3  # 31 - 9 = 22 free
    assert len(best(trips, pilot({"T1": 5, "T2": 5, "T3": 5}, days_off=23)).trip_ids) == 2


def test_a_blackout_day_removes_the_trip_that_touches_it():
    trips = [trip("T1", 1, 8, 10, 10), trip("T2", 5, 20, 10, 10)]  # T2 runs into the 6th
    assert best(trips, pilot({"T1": 5, "T2": 5}, blackout=[6])).trip_ids == ("T1",)


def test_an_explicit_conflict_keeps_two_variants_apart():
    trips = [trip("T1", 1, 8, 10, 10), trip("T2", 9, 8, 10, 10)]
    assert best(trips, pilot({"T1": 5, "T2": 5}), extra=[("T1", "T2")]).trip_ids in (("T1",), ("T2",))


def test_a_trip_not_bid_for_is_never_picked_and_nothing_to_choose_is_an_empty_optimal_roster():
    trips = [trip("T1", 1, 8, 10, 10)]
    r = best(trips, pilot({}))
    assert r.trip_ids == () and r.optimal and r.value == 0


def test_a_trip_longer_than_the_whole_credit_limit_is_left_out():
    assert best([trip("T1", 1, 8, 10, 120)], pilot({"T1": 9}, max_credit=100)).trip_ids == ()


def test_in_conflict_is_symmetric_on_a_hand_case():
    a, b = trip("T1", 1, 8, 10, 10), trip("T2", 1, 23, 5, 10)
    assert in_conflict(a, b, 6 * H) == in_conflict(b, a, 6 * H) is True
    assert in_conflict(a, b, 4 * H) == in_conflict(b, a, 4 * H) is False


@pytest.mark.parametrize("bad", [0, 11, -1, 2.5, True, "5"])
def test_a_preference_must_be_a_whole_number_from_1_to_10(bad):
    with pytest.raises(BiddingError):
        pilot({"T1": bad})


def test_bad_problems_are_refused():
    t = trip("T1", 1, 8, 10, 10)
    with pytest.raises(BiddingError, match="unique"):
        Problem((t, t), pilot({"T1": 5}))
    with pytest.raises(BiddingError, match="not open"):
        Problem((t,), pilot({"T9": 5}))
    with pytest.raises(BiddingError, match="more days off"):
        Limits(2026, 3, 100, 100, 40)
    with pytest.raises(BiddingError):
        BidTrip("X", datetime(2026, 3, 2), datetime(2026, 3, 1), 1, 1, frozenset())


# ---- the proof: the integer program against brute force, and rules that cannot be broken -----------------------------

@settings(max_examples=250, deadline=None)
@given(bid_problems(max_trips=11))
def test_the_integer_program_agrees_with_brute_force_on_the_best_value(problem):
    solved = solve(problem)
    brute_value, brute_ids = brute_force(problem)
    assert solved.optimal
    assert solved.value == brute_value, (solved.trip_ids, brute_ids)
    assert violations(problem, solved.trip_ids) == []


@settings(max_examples=150, deadline=None)
@given(bid_problems(max_trips=25))
def test_no_roster_the_solver_returns_ever_breaks_a_rule(problem):
    solved = solve(problem)
    assert violations(problem, solved.trip_ids) == []
    assert solved.credit <= problem.pilot.limits.max_credit
    assert set(solved.trip_ids) <= set(problem.pilot.prefs)


@settings(max_examples=100, deadline=None)
@given(bid_problems(max_trips=14), st.integers(0, 12 * H))
def test_more_required_rest_never_raises_the_best_value(problem, extra_rest):
    tighter = replace(problem, pilot=replace(problem.pilot, limits=replace(problem.pilot.limits, min_rest=problem.pilot.limits.min_rest + extra_rest)))
    assert solve(tighter).value <= solve(problem).value


@settings(max_examples=100, deadline=None)
@given(bid_problems(max_trips=14), st.integers(0, 40 * H))
def test_a_higher_credit_cap_never_lowers_the_best_value(problem, extra):
    looser = replace(problem, pilot=replace(problem.pilot, limits=replace(problem.pilot.limits, max_credit=problem.pilot.limits.max_credit + extra)))
    assert solve(looser).value >= solve(problem).value


@settings(max_examples=100, deadline=None)
@given(bid_problems(max_trips=10))
def test_the_checker_rejects_a_roster_with_one_extra_conflicting_trip(problem):
    """The checker is not vacuous: add a trip that conflicts with a picked one and it must say so."""
    solved = solve(problem)
    for picked in solved.trip_ids:
        for other in problem.pilot.prefs:
            if other not in solved.trip_ids:
                a = next(t for t in problem.trips if t.trip_id == picked)
                b = next(t for t in problem.trips if t.trip_id == other)
                if in_conflict(a, b, problem.pilot.limits.min_rest, problem.extra_conflicts):
                    assert violations(problem, list(solved.trip_ids) + [other])
                    return


def test_generated_instances_are_repeatable_and_the_solver_is_exact_on_them():
    trips = generate_open_trips(16, seed=3)
    assert trips == generate_open_trips(16, seed=3) and trips != generate_open_trips(16, seed=4)
    agreed = 0
    for seed in range(15):
        problem = Problem(trips, generate_pilot("A", trips, seed, wants=0.85))
        assert solve(problem).value == brute_force(problem)[0]
        agreed += 1
    assert agreed == 15


def test_a_large_generated_month_is_solved_to_optimality_with_no_broken_rule():
    trips = generate_open_trips(400, seed=7)
    problem = Problem(trips, generate_pilot("A", trips, 8, wants=0.6))
    r = solve(problem, time_limit=60)
    assert r.optimal and violations(problem, r.trip_ids) == [] and r.seconds < 60
    assert r.credit <= problem.pilot.limits.max_credit


# ---- swaps -------------------------------------------------------------------------------------------------------------

def award(trips, award_a, award_b):
    """The month's award: A bids first on the award preferences, B takes what is left. Both rosters are legal and disjoint."""
    ra = solve(Problem(trips, award_a)).trip_ids
    left = Pilot(award_b.name, {k: v for k, v in award_b.prefs.items() if k not in ra}, award_b.limits)
    rb = solve(Problem(trips, left)).trip_ids
    return ra, rb


def current(pilot_now, award_pilot, roster):
    """Preferences have changed since the award: new weights, but the trips already held stay on the pilot's list."""
    prefs = dict(pilot_now.prefs)
    prefs.update({t: award_pilot.prefs[t] for t in roster if t not in prefs})
    return Pilot(pilot_now.name, prefs, award_pilot.limits)


def brute_force_swaps(trips, pa, ra, pb, rb):
    """Every one-for-one trade, judged with `violations` from scratch."""
    pr_a, pr_b = Problem(trips, pa), Problem(trips, pb)
    va, vb = roster_value(pr_a, ra), roster_value(pr_b, rb)
    out = set()
    for ga, gb in itertools.product(ra, rb):
        na, nb = [i for i in ra if i != ga] + [gb], [i for i in rb if i != gb] + [ga]
        if violations(pr_a, na) or violations(pr_b, nb):
            continue
        if roster_value(pr_a, na) > va and roster_value(pr_b, nb) > vb:
            out.add((ga, gb))
    return out


@st.composite
def two_pilots(draw):
    """Rosters come from one set of preferences, swaps are judged on weights that have changed since."""
    trips = draw(bid_trips(max_trips=10))
    award_a, award_b = draw(pilots_for(trips, "A")), draw(pilots_for(trips, "B"))
    now_a, now_b = draw(pilots_for(trips, "A")), draw(pilots_for(trips, "B"))
    ra, rb = award(trips, award_a, award_b)
    return trips, current(replace(now_a, limits=award_a.limits), award_a, ra), ra, current(replace(now_b, limits=award_b.limits), award_b, rb), rb


@settings(max_examples=250, deadline=None)
@given(two_pilots())
def test_the_swap_finder_returns_exactly_the_legal_swaps_that_help_both_pilots(case):
    trips, pa, ra, pb, rb = case
    found = find_swaps(trips, pa, ra, pb, rb)
    assert {(s.give_a, s.give_b) for s in found} == brute_force_swaps(trips, pa, ra, pb, rb)
    for s in found:
        assert s.gain_a > 0 and s.gain_b > 0


@settings(max_examples=100, deadline=None)
@given(two_pilots())
def test_applying_swaps_until_none_is_left_helps_both_and_keeps_both_rosters_legal(case):
    trips, pa, ra, pb, rb = case
    made, fa, fb = apply_swaps(trips, pa, ra, pb, rb)
    pr_a, pr_b = Problem(trips, pa), Problem(trips, pb)
    assert violations(pr_a, fa) == [] and violations(pr_b, fb) == []
    assert set(fa).isdisjoint(fb) and len(fa) == len(ra) and len(fb) == len(rb)
    if made:
        assert roster_value(pr_a, fa) > roster_value(pr_a, ra) and roster_value(pr_b, fb) > roster_value(pr_b, rb)
    else:
        assert (fa, fb) == (tuple(sorted(ra)), tuple(sorted(rb)))
    assert find_swaps(trips, pa, fa, pb, fb) == []


def test_a_hand_made_swap_that_helps_both():
    # A holds T1 (weight 2 for A, 9 for B) and B holds T2 (weight 9 for A, 2 for B): trading is better for both.
    t1, t2 = trip("T1", 1, 8, 10, 10), trip("T2", 8, 8, 10, 10)
    pa, pb = pilot({"T1": 2, "T2": 9}), pilot({"T1": 9, "T2": 2})
    swaps = find_swaps((t1, t2), pa, ["T1"], pb, ["T2"])
    assert [(s.give_a, s.give_b, s.gain_a, s.gain_b) for s in swaps] == [("T1", "T2", 7 * 10 * H, 7 * 10 * H)]


def test_a_swap_that_helps_only_one_pilot_is_not_offered():
    t1, t2 = trip("T1", 1, 8, 10, 10), trip("T2", 8, 8, 10, 10)
    pa, pb = pilot({"T1": 2, "T2": 9}), pilot({"T1": 2, "T2": 9})  # B would hand over its favourite
    assert find_swaps((t1, t2), pa, ["T1"], pb, ["T2"]) == []


def test_a_swap_that_would_break_a_limit_is_not_offered():
    t1, t2 = trip("T1", 1, 8, 10, 10), trip("T2", 8, 8, 10, 40)
    pa = pilot({"T1": 2, "T2": 9}, max_credit=30)  # T2 is 40 hours of credit, over A's cap
    pb = pilot({"T1": 9, "T2": 2})
    assert find_swaps((t1, t2), pa, ["T1"], pb, ["T2"]) == []


def test_swapping_from_an_illegal_start_or_with_a_shared_trip_is_refused():
    t1, t2 = trip("T1", 1, 8, 10, 10), trip("T2", 1, 12, 10, 10)  # overlap
    pa, pb = pilot({"T1": 5, "T2": 5}), pilot({"T1": 5, "T2": 5})
    with pytest.raises(BiddingError, match="not legal"):
        find_swaps((t1, t2), pa, ["T1", "T2"], pb, [])
    with pytest.raises(BiddingError, match="same trip"):
        find_swaps((t1, t2), pa, ["T1"], pb, ["T1"])


def test_the_bid_command_prints_a_roster_the_independent_check_accepts(capsys):
    from stubmatch.cli import main

    code = main(["bid", "--trips", "30", "--seed", "2", "--swap"])
    out = capsys.readouterr().out
    assert code == 0 and "Lab model with invented rules" in out and "no rule broken" in out and "swap finder:" in out


def test_the_bid_command_is_repeatable_for_one_seed(capsys):
    from stubmatch.cli import main

    main(["bid", "--trips", "25", "--seed", "5"])
    first = capsys.readouterr().out
    main(["bid", "--trips", "25", "--seed", "5"])
    second = capsys.readouterr().out
    strip = lambda text: [l for l in text.splitlines() if "optimal in" not in l]  # the solve time differs run to run
    assert strip(first) == strip(second)
