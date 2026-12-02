"""BTL-2026-v1 whole-VND boundaries and exact percentage arithmetic.

Rule identifiers keep their historical names. Money cells now contain whole VND;
only the external Data Pack loader converts million VND to this unit.
"""

import re
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from fractions import Fraction


def whole_vnd(value):
    """An integer or canonical digit string; binary floating-point inputs are refused."""
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"(?:0|[1-9][0-9]*)", value):
        return int(value)
    raise ValueError("INVALID_VND")


def round_money(value, quantum=Decimal(1), rounding=ROUND_HALF_UP):
    """Round a rational with integer division; no context precision or intermediate rounding."""
    if type(value) not in (int, Decimal, Fraction):
        raise ValueError("INVALID_VND")
    units = Fraction(value) / Fraction(quantum)
    sign = -1 if units < 0 else 1
    whole, remainder = divmod(abs(units.numerator), units.denominator)
    twice = remainder * 2
    if rounding == ROUND_HALF_UP:
        whole += twice >= units.denominator
    elif rounding == ROUND_HALF_EVEN:
        whole += twice > units.denominator or (twice == units.denominator and whole % 2 == 1)
    else:
        raise ValueError("UNSUPPORTED_MONEY_ROUNDING")
    # The integer-VND production quantum is 1. Decimal is retained at the engine boundary.
    parts = quantum.as_tuple()
    coefficient = int("".join(map(str, parts.digits))) * whole
    return Decimal((int(sign < 0), tuple(map(int, str(coefficient))), parts.exponent))


def split_planned_vnd(value, percentages):
    """Floor each percentage allocation and put the remainder in the final milestone."""
    total = whole_vnd(value)
    if not percentages or any(not isinstance(p, str) for p in percentages):
        raise ValueError("PAYMENT_SPLIT_INVALID")
    try:
        ratios = [Fraction(p) for p in percentages]
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError("PAYMENT_SPLIT_INVALID") from exc
    if any(p <= 0 for p in ratios) or sum(ratios) != 100:
        raise ValueError("PAYMENT_SPLIT_INVALID")
    allocated = [total * p.numerator // (100 * p.denominator) for p in ratios[:-1]]
    return [*allocated, total - sum(allocated)]


def from_million(value):
    """External test-data conversion; refuse fractions smaller than one VND."""
    scaled = Fraction(value) * 1_000_000
    if scaled < 0 or scaled.denominator != 1:
        raise ValueError("INVALID_VND")
    return scaled.numerator


def validate_limits(contract, milestone, max_contract_vnd):
    """The caller supplies configuration; the pure engine reads no environment or service."""
    maximum = whole_vnd(max_contract_vnd)
    if maximum == 0:
        raise ValueError("INVALID_MAX_CONTRACT_VND")
    # Row inputs retain legacy decimal spelling (e.g. '100.00'), but not fractional money.
    values = {}
    for key, row in (("contract_value_vnd_mn", contract), ("planned_payment_vnd_mn", milestone)):
        if row.get(key) in (None, ""):
            continue
        text = row[key]
        if not isinstance(text, str) or not re.fullmatch(r"[0-9]+(?:\.0+)?", text):
            raise ValueError("INVALID_VND")
        value = int(text.split(".")[0])
        if value > maximum:
            raise ValueError("CONTRACT_VALUE_EXCEEDS_TECHNICAL_LIMIT")
        values[key] = value
    if values.get("planned_payment_vnd_mn", 0) > values.get("contract_value_vnd_mn", maximum):
        raise ValueError("PLANNED_EXCEEDS_CONTRACT_VALUE")
