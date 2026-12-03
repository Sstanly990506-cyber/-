"""Decimal arithmetic for amounts returned by the finance reports."""

from decimal import Decimal, InvalidOperation
from math import isfinite

ZERO = Decimal(0)


def money_decimal(value):
    try:
        number = Decimal(str(value or 0))
    except InvalidOperation:
        return ZERO
    return number if number.is_finite() and isfinite(float(number)) else ZERO


def outstanding_balance(rows, paid_field):
    balance = sum(max(ZERO, money_decimal(row.get('amount')) - money_decimal(row.get(paid_field))) for row in rows)
    return float(balance)
