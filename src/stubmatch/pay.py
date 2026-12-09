"""Expected pay: what the schedule says the pilot should have been paid, line by line."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .money import cents, pay_for
from .rates import RateCard
from .schedule import Schedule, Trip

PAY, PREMIUM, PER_DIEM = "PAY", "PRM", "PDM"
CODES = (PAY, PREMIUM, PER_DIEM)


@dataclass(frozen=True)
class PayLine:
    trip: str
    code: str
    minutes: int
    rate: Decimal  # per hour, stated to the cent
    amount: Decimal

    def signature(self) -> tuple[int, Decimal, Decimal]:
        return (self.minutes, self.rate, self.amount)


def credit_minutes(trip: Trip, card: RateCard) -> int:
    """Credit is the block flown, but each duty day is guaranteed at least the card's daily minimum."""
    return sum(max(block, card.min_daily_credit) for _, block in trip.duty_days())


def expected_lines(schedule: Schedule, card: RateCard) -> list[PayLine]:
    lines: list[PayLine] = []
    for trip in schedule.trips:
        if not trip.legs:
            continue
        hourly = card.rate_for(schedule.seat, trip.fleet or schedule.fleet)
        credit = credit_minutes(trip, card)
        lines.append(PayLine(trip.trip_id, PAY, credit, hourly, pay_for(credit, hourly)))
        if trip.premium and card.premium_multiplier > 1:
            extra = hourly * (card.premium_multiplier - 1)
            lines.append(PayLine(trip.trip_id, PREMIUM, credit, cents(extra), pay_for(credit, extra)))
        if trip.tafb is not None:
            lines.append(PayLine(trip.trip_id, PER_DIEM, trip.tafb, card.per_diem_per_hour, pay_for(trip.tafb, card.per_diem_per_hour)))
    return lines


def published_credit_issues(schedule: Schedule, card: RateCard) -> list[str]:
    """Trips whose printed CREDIT differs from what the card's guarantee rule gives."""
    notes = []
    for trip in schedule.trips:
        if trip.credit_published is not None and trip.legs:
            computed = credit_minutes(trip, card)
            if computed != trip.credit_published:
                notes.append(f"{trip.trip_id}: schedule prints credit {trip.credit_published} min, the card's rule gives {computed} min")
    return notes
