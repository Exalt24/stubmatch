"""Money in Decimal only. A float anywhere near an amount is refused, never rounded away."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

CENT = Decimal("0.01")


def dec(value: object) -> Decimal:
    """Turn a str, int or Decimal into a Decimal. A float or bool raises TypeError."""
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"{type(value).__name__} is refused for money: pass a str, int or Decimal")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (str, int)):
        try:
            return Decimal(value)
        except InvalidOperation:
            raise ValueError(f"not a decimal number: {value!r}") from None
    raise TypeError(f"cannot read {type(value).__name__} as money")


def cents(value: object) -> Decimal:
    """Round to whole cents, halves going up."""
    return dec(value).quantize(CENT, rounding=ROUND_HALF_UP)


def pay_for(minutes: int, hourly_rate: object) -> Decimal:
    """Pay for a number of minutes at an hourly rate, rounded once, at the end."""
    with localcontext() as ctx:
        ctx.prec = 60
        return cents(dec(hourly_rate) * minutes / 60)


def to_cents(amount: Decimal) -> int:
    """Whole cents as an int. An amount with fractions of a cent is an error."""
    scaled = dec(amount) / CENT
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{amount} has fractions of a cent")
    return int(scaled)


def from_cents(n: int) -> Decimal:
    return (Decimal(n) * CENT).quantize(CENT)


def allocate(total: Decimal, weights: list[int]) -> list[Decimal]:
    """Split an amount across weights so the parts add back to the total exactly.

    Largest remainder: every part gets its floored share, then the leftover cents go one each to the
    biggest remainders, earlier positions first on a tie. A negative total is split as its absolute value.
    """
    if not weights or any(w < 0 for w in weights) or sum(weights) == 0:
        raise ValueError("weights must be non-negative and not all zero")
    total_c = to_cents(total)
    sign = -1 if total_c < 0 else 1
    magnitude = abs(total_c)
    weight_sum = sum(weights)
    base = [magnitude * w // weight_sum for w in weights]
    remainders = [magnitude * w % weight_sum for w in weights]
    leftover = magnitude - sum(base)
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for i in order[:leftover]:
        base[i] += 1
    return [from_cents(sign * b) for b in base]


def fmt_money(amount: Decimal) -> str:
    return f"{cents(amount):,.2f}"
