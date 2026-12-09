"""A lab model of monthly trip bidding and trip swaps, solved as a 0/1 integer program.

THIS IS A LAB MODEL WITH INVENTED RULES. It is not an airline's bidding system, seniority order or contract: a pilot
states a preference weight (1 to 10) for each open trip they would fly and four limits, and the model picks the set of
trips that maximises preference-weighted credit under those limits:

* a pilot flies at most `max_credit` minutes of credit in the month;
* two trips cannot both be picked if they overlap, if there is less than `min_rest` between one's last arrival and the
  other's first departure, or if they are listed as an explicit conflict (for example two variants of one pairing);
* at least `days_off` calendar days of the month touch no picked trip;
* a trip that touches one of the pilot's `blackout_days` is never picked.

The objective is an integer (weight times credit minutes), so there is no rounding and brute force can be compared to
it exactly. The solver is scipy.optimize.milp (the HiGHS branch and cut solver). `violations` re-checks any roster
with plain loops over the trips, separately from the model, and `brute_force` tries every subset on small instances.

`find_swaps` looks for one-for-one trade between two pilots that leaves both rosters legal and both strictly better off.
"""

from __future__ import annotations

import calendar
import itertools
import random
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from .pay import credit_minutes
from .rates import RateCard
from .schedule import Leg, Trip

DEFAULT_CARD = RateCard({("CA", "X50"): Decimal("210.00")}, 240, Decimal("2.15"), Decimal("1.5"))


class BiddingError(ValueError):
    pass


@dataclass(frozen=True)
class BidTrip:
    trip_id: str
    start: datetime  # first departure
    end: datetime  # last arrival
    credit: int  # minutes
    block: int  # minutes
    days: frozenset[date]  # every calendar day the trip touches

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise BiddingError(f"{self.trip_id} ends before it starts")


def bid_trip_from(trip: Trip, card: RateCard = DEFAULT_CARD) -> BidTrip:
    """An open trip as the optimizer sees it: credit by the card's daily guarantee, days from first departure to last arrival."""
    if not trip.legs:
        raise BiddingError(f"{trip.trip_id} has no legs")
    start, end = trip.legs[0].departs, trip.legs[-1].arrives
    days = frozenset(start.date() + timedelta(days=i) for i in range((end.date() - start.date()).days + 1))
    return BidTrip(trip.trip_id, start, end, credit_minutes(trip, card), trip.block_flown, days)


@dataclass(frozen=True)
class Limits:
    year: int
    month: int
    max_credit: int  # minutes
    min_rest: int  # minutes
    days_off: int  # calendar days that must stay free
    blackout_days: frozenset[date] = frozenset()

    @property
    def days_in_month(self) -> int:
        return calendar.monthrange(self.year, self.month)[1]

    def __post_init__(self) -> None:
        if min(self.max_credit, self.min_rest, self.days_off) < 0:
            raise BiddingError("limits cannot be negative")
        if self.days_off > self.days_in_month:
            raise BiddingError("more days off than days in the month")


@dataclass(frozen=True)
class Pilot:
    name: str
    prefs: dict[str, int]  # trip id -> weight 1..10; a trip not listed is one the pilot does not want
    limits: Limits

    def __post_init__(self) -> None:
        for trip_id, weight in self.prefs.items():
            if isinstance(weight, bool) or not isinstance(weight, int) or not 1 <= weight <= 10:
                raise BiddingError(f"preference for {trip_id} must be a whole number from 1 to 10, got {weight!r}")


@dataclass(frozen=True)
class Problem:
    trips: tuple[BidTrip, ...]
    pilot: Pilot
    extra_conflicts: frozenset[frozenset[str]] = frozenset()

    def __post_init__(self) -> None:
        ids = [t.trip_id for t in self.trips]
        if len(set(ids)) != len(ids):
            raise BiddingError("trip ids must be unique")
        unknown = set(self.pilot.prefs) - set(ids)
        if unknown:
            raise BiddingError(f"preferences for trips that are not open: {sorted(unknown)}")

    @property
    def eligible(self) -> list[BidTrip]:
        """Trips the pilot wants and that do not touch a blackout day."""
        black = self.pilot.limits.blackout_days
        return [t for t in self.trips if t.trip_id in self.pilot.prefs and not (t.days & black) and t.credit <= self.pilot.limits.max_credit]

    def weight(self, trip: BidTrip) -> int:
        return self.pilot.prefs.get(trip.trip_id, 0) * trip.credit


def in_conflict(a: BidTrip, b: BidTrip, min_rest: int, extra: frozenset[frozenset[str]] = frozenset()) -> bool:
    """Overlap, too little rest between them, or an explicit conflict."""
    if frozenset((a.trip_id, b.trip_id)) in extra:
        return True
    first, second = (a, b) if a.start <= b.start else (b, a)
    return second.start - first.end < timedelta(minutes=min_rest)


@dataclass(frozen=True)
class Roster:
    trip_ids: tuple[str, ...]
    value: int  # sum of weight times credit minutes
    credit: int
    optimal: bool
    seconds: float
    status: str


def roster_value(problem: Problem, trip_ids) -> int:
    by_id = {t.trip_id: t for t in problem.trips}
    return sum(problem.weight(by_id[i]) for i in trip_ids)


def solve(problem: Problem, time_limit: float | None = None) -> Roster:
    """The best roster as a 0/1 integer program (scipy.optimize.milp, HiGHS). `optimal` is False if the time limit hit first."""
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import lil_matrix

    started = time.perf_counter()
    trips = problem.eligible
    lim = problem.pilot.limits
    n = len(trips)
    if n == 0:
        return Roster((), 0, 0, True, 0.0, "nothing to choose from")
    month_days = [date(lim.year, lim.month, d) for d in range(1, lim.days_in_month + 1)]
    day_index = {d: n + i for i, d in enumerate(month_days)}
    pairs = [(i, j) for i, j in itertools.combinations(range(n), 2) if in_conflict(trips[i], trips[j], lim.min_rest, problem.extra_conflicts)]
    link = [(i, day_index[d]) for i, t in enumerate(trips) for d in t.days if d in day_index]
    rows = 1 + len(pairs) + len(link) + 1
    a = lil_matrix((rows, n + len(month_days)))
    lo, hi = np.full(rows, -np.inf), np.zeros(rows)
    a[0, :n] = [t.credit for t in trips]  # credit limit
    hi[0] = lim.max_credit
    r = 1
    for i, j in pairs:  # at most one of two conflicting trips
        a[r, i] = a[r, j] = 1
        hi[r] = 1
        r += 1
    for i, col in link:  # a worked day is marked if any trip touches it: x_trip - worked_day <= 0
        a[r, i], a[r, col] = 1, -1
        r += 1
    a[r, n:] = 1  # worked days <= days in month - days off
    hi[r] = lim.days_in_month - lim.days_off
    cost = np.concatenate([[-problem.weight(t) for t in trips], np.zeros(len(month_days))])
    options = {"disp": False}
    if time_limit is not None:
        options["time_limit"] = time_limit
    res = milp(cost, constraints=LinearConstraint(a.tocsr(), lo, hi), integrality=np.ones(n + len(month_days)),
               bounds=Bounds(0, 1), options=options)
    seconds = time.perf_counter() - started
    if res.x is None:
        return Roster((), 0, 0, res.status == 0, seconds, res.message)
    chosen = tuple(sorted(t.trip_id for t, x in zip(trips, res.x[:n]) if x > 0.5))
    by_id = {t.trip_id: t for t in trips}
    return Roster(chosen, sum(problem.weight(by_id[i]) for i in chosen), sum(by_id[i].credit for i in chosen), res.status == 0, seconds, res.message)


def violations(problem: Problem, trip_ids, pilot: Pilot | None = None) -> list[str]:
    """Every rule a roster breaks, found with plain loops over the trips (no model, no solver)."""
    pilot = pilot or problem.pilot
    lim = pilot.limits
    by_id = {t.trip_id: t for t in problem.trips}
    picked = [by_id[i] for i in trip_ids]
    found: list[str] = []
    if len(set(trip_ids)) != len(list(trip_ids)):
        found.append("a trip is listed twice")
    credit = 0
    for t in picked:
        credit += t.credit
        if t.trip_id not in pilot.prefs:
            found.append(f"{t.trip_id} is not a trip this pilot bid for")
        if t.days & lim.blackout_days:
            found.append(f"{t.trip_id} touches a blackout day")
    if credit > lim.max_credit:
        found.append(f"credit {credit} is over the limit {lim.max_credit}")
    for x, y in itertools.combinations(picked, 2):
        first, second = (x, y) if x.start <= y.start else (y, x)
        gap = (second.start - first.end).total_seconds() / 60
        if gap < lim.min_rest:
            found.append(f"{x.trip_id} and {y.trip_id} are {gap:.0f} minutes apart, rest must be {lim.min_rest}")
        if frozenset((x.trip_id, y.trip_id)) in problem.extra_conflicts:
            found.append(f"{x.trip_id} and {y.trip_id} are listed as a conflict")
    worked: set[date] = set()
    for t in picked:
        worked |= {d for d in t.days if d.year == lim.year and d.month == lim.month}
    if lim.days_in_month - len(worked) < lim.days_off:
        found.append(f"only {lim.days_in_month - len(worked)} days off, need {lim.days_off}")
    return found


def brute_force(problem: Problem) -> tuple[int, tuple[str, ...]]:
    """The best value over every subset of the eligible trips, each checked with `violations`. For small instances only."""
    eligible = problem.eligible
    if len(eligible) > 20:
        raise BiddingError("brute force is for 20 trips or fewer")
    best_value, best = 0, ()
    for size in range(len(eligible) + 1):
        for combo in itertools.combinations(eligible, size):
            ids = tuple(sorted(t.trip_id for t in combo))
            if violations(problem, ids):
                continue
            value = sum(problem.weight(t) for t in combo)
            if value > best_value:
                best_value, best = value, ids
    return best_value, best


# ---- swaps ---------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Swap:
    give_a: str  # pilot A gives this trip to B
    give_b: str  # pilot B gives this trip to A
    gain_a: int
    gain_b: int

    @property
    def total(self) -> int:
        return self.gain_a + self.gain_b


def find_swaps(trips: tuple[BidTrip, ...], pilot_a: Pilot, roster_a, pilot_b: Pilot, roster_b,
               extra_conflicts: frozenset[frozenset[str]] = frozenset()) -> list[Swap]:
    """Every one-for-one trade that keeps both rosters legal and makes both pilots strictly better off, best first."""
    prob_a, prob_b = Problem(trips, pilot_a, extra_conflicts), Problem(trips, pilot_b, extra_conflicts)
    for prob, roster in ((prob_a, roster_a), (prob_b, roster_b)):
        bad = violations(prob, list(roster))
        if bad:
            raise BiddingError(f"{prob.pilot.name}'s starting roster is not legal: {bad[0]}")
    if set(roster_a) & set(roster_b):
        raise BiddingError("both pilots hold the same trip")
    value_a, value_b = roster_value(prob_a, roster_a), roster_value(prob_b, roster_b)
    by_id = {t.trip_id: t for t in trips}
    fast_a, fast_b = _Legal(prob_a), _Legal(prob_b)
    found: list[Swap] = []
    for give_a in roster_a:
        for give_b in roster_b:
            if give_b not in pilot_a.prefs or give_a not in pilot_b.prefs:
                continue  # a pilot is never handed a trip they did not bid for
            new_a = [i for i in roster_a if i != give_a] + [give_b]
            new_b = [i for i in roster_b if i != give_b] + [give_a]
            gain_a = roster_value(prob_a, new_a) - value_a
            gain_b = roster_value(prob_b, new_b) - value_b
            if gain_a > 0 and gain_b > 0 and fast_a.ok(new_a) and fast_b.ok(new_b):
                found.append(Swap(give_a, give_b, gain_a, gain_b))
    found.sort(key=lambda s: (-s.total, -min(s.gain_a, s.gain_b), s.give_a, s.give_b))
    return found


class _Legal:
    """Legality of a roster with the conflict pairs worked out once, a different path from `violations`."""

    def __init__(self, problem: Problem) -> None:
        lim = problem.pilot.limits
        self.limits = lim
        self.prefs = problem.pilot.prefs
        self.trips = {t.trip_id: t for t in problem.trips}
        self.black = lim.blackout_days
        self.conflicts = {
            frozenset((a.trip_id, b.trip_id))
            for a, b in itertools.combinations(problem.trips, 2)
            if in_conflict(a, b, lim.min_rest, problem.extra_conflicts)
        }

    def ok(self, ids) -> bool:
        ids = list(ids)
        if len(set(ids)) != len(ids) or any(i not in self.prefs for i in ids):
            return False
        picked = [self.trips[i] for i in ids]
        if sum(t.credit for t in picked) > self.limits.max_credit or any(t.days & self.black for t in picked):
            return False
        if any(frozenset(pair) in self.conflicts for pair in itertools.combinations(ids, 2)):
            return False
        worked = set().union(*(t.days for t in picked)) if picked else set()
        worked = {d for d in worked if d.year == self.limits.year and d.month == self.limits.month}
        return self.limits.days_in_month - len(worked) >= self.limits.days_off


def apply_swaps(trips, pilot_a, roster_a, pilot_b, roster_b, extra_conflicts=frozenset()):
    """Take the best swap again and again until none is left; returns the swaps made and the two final rosters."""
    a, b, made = list(roster_a), list(roster_b), []
    while True:
        options = find_swaps(trips, pilot_a, a, pilot_b, b, extra_conflicts)
        if not options:
            return made, tuple(sorted(a)), tuple(sorted(b))
        best = options[0]
        a = [i for i in a if i != best.give_a] + [best.give_b]
        b = [i for i in b if i != best.give_b] + [best.give_a]
        made.append(best)


# ---- invented data ---------------------------------------------------------------------------------------------------

def generate_open_trips(count: int, seed: int, year: int = 2026, month: int = 3, card: RateCard = DEFAULT_CARD) -> tuple[BidTrip, ...]:
    """A month of invented open trips: 1 to 4 days, 1 to 3 legs a day, overnight stays between days."""
    rng = random.Random(seed)
    trips = []
    last_day = calendar.monthrange(year, month)[1]
    for n in range(1, count + 1):
        length = rng.choice((1, 1, 2, 2, 3, 4))
        start = date(year, month, rng.randint(1, max(1, last_day - length + 1)))
        legs: list[Leg] = []
        here = "ZZA"
        for d in range(length):
            clock = rng.randint(5 * 60, 14 * 60)
            for k in range(rng.randint(1, 3)):
                there = rng.choice(["ZZB", "ZZC", "ZZD", "ZZE"])
                block = rng.randint(70, 240)
                dep, arr = clock, clock + block
                legs.append(Leg(f"LK{n % 1000:03d}", here, there, start + timedelta(days=d), dep, arr % 1440, block, f"N{500 + n % 400}LK"))
                if arr >= 1440:  # a late leg lands after midnight: keep the clock model simple by ending the duty day here
                    here = there
                    break
                clock = arr + rng.randint(45, 90)
                here = there
                if clock > 21 * 60:
                    break
        legs[-1] = replace(legs[-1], dest="ZZA")  # every trip ends at base
        trip = Trip(f"OT{n:04d}", start, tuple(legs))
        trips.append(bid_trip_from(trip, card))
    return tuple(trips)


def generate_pilot(name: str, trips: tuple[BidTrip, ...], seed: int, *, year: int = 2026, month: int = 3,
                   wants: float = 0.5, max_credit: int = 85 * 60, min_rest: int = 10 * 60, days_off: int = 10) -> Pilot:
    rng = random.Random(seed)
    prefs = {t.trip_id: rng.randint(1, 10) for t in trips if rng.random() < wants}
    black = frozenset(date(year, month, d) for d in rng.sample(range(1, calendar.monthrange(year, month)[1] + 1), 3))
    return Pilot(name, prefs, Limits(year, month, max_credit, min_rest, days_off, black))
