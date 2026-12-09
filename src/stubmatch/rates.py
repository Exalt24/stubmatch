"""The rate card: hourly rates by seat and fleet, a daily minimum guarantee, per diem and a premium multiplier."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .money import CENT, dec
from .schedule import parse_hhmm


class RateCardError(ValueError):
    pass


@dataclass(frozen=True)
class RateCard:
    hourly: dict[tuple[str, str], Decimal]
    min_daily_credit: int  # minutes of credit a duty day is guaranteed
    per_diem_per_hour: Decimal
    premium_multiplier: Decimal

    def __post_init__(self) -> None:
        for key, rate in self.hourly.items():
            if rate <= 0 or rate != rate.quantize(CENT):
                raise RateCardError(f"hourly rate for {key} must be positive with at most 2 decimals, got {rate}")
        if self.min_daily_credit < 0:
            raise RateCardError("min_daily_credit cannot be negative")
        if self.per_diem_per_hour < 0 or self.per_diem_per_hour != self.per_diem_per_hour.quantize(CENT):
            raise RateCardError("per_diem_per_hour must be non-negative with at most 2 decimals")
        if self.premium_multiplier < 1:
            raise RateCardError("premium_multiplier cannot be below 1")

    def rate_for(self, seat: str, fleet: str) -> Decimal:
        try:
            return self.hourly[(seat, fleet)]
        except KeyError:
            raise RateCardError(f"no hourly rate for seat {seat} fleet {fleet}") from None

    def with_override(self, seat: str, fleet: str, rate: Decimal) -> "RateCard":
        merged = dict(self.hourly)
        merged[(seat, fleet)] = dec(rate)
        return RateCard(merged, self.min_daily_credit, self.per_diem_per_hour, self.premium_multiplier)


def card_from_dict(data: dict) -> RateCard:
    try:
        hourly = {(seat, fleet): dec(rate) for seat, fleets in data["hourly"].items() for fleet, rate in fleets.items()}
        return RateCard(
            hourly=hourly,
            min_daily_credit=parse_hhmm(data["min_daily_credit"]),
            per_diem_per_hour=dec(data["per_diem_per_hour"]),
            premium_multiplier=dec(data["premium_multiplier"]),
        )
    except KeyError as exc:
        raise RateCardError(f"rate card is missing {exc}") from None


def load_rate_card(path: str | Path) -> RateCard:
    """Read a rate card JSON file. Numbers are read as Decimal, never float, whatever the file holds."""
    text = Path(path).read_text(encoding="utf-8")
    data = json.loads(text, parse_float=Decimal, parse_int=Decimal)
    for section in ("hourly",):
        for fleets in data.get(section, {}).values():
            for value in fleets.values():
                if not isinstance(value, (str, Decimal)):
                    raise RateCardError("rates must be written as strings or numbers")
    return card_from_dict(data)
