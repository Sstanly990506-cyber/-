"""Decimal arithmetic for amounts returned by the finance reports."""

from decimal import Decimal, InvalidOperation
from math import isfinite

ZERO = Decimal(0)
FINANCE_FIELDS = {
    'receivables': {'amount': '應收金額', 'received': '累計已收'},
    'payables': {'amount': '應付金額', 'paid': '累計已付'},
}


def nonnegative_number(value):
    try:
        number = Decimal(str(value))
        return number.is_finite() and number >= ZERO and isfinite(float(number))
    except (InvalidOperation, ValueError, OverflowError):
        return False


def validate_finance_amounts(entity, row, previous=None):
    previous = previous or {}
    for field, label in FINANCE_FIELDS[entity].items():
        if field not in row:
            continue
        value = row[field]
        if field in previous and type(value) is type(previous[field]) and value == previous[field]:
            continue
        if not nonnegative_number(value):
            raise ValueError(f'{label}必須是有效的非負數字。')


def money_decimal(value):
    try:
        number = Decimal(str(value or 0))
    except InvalidOperation:
        return ZERO
    return number if number.is_finite() and isfinite(float(number)) else ZERO


def outstanding_balance(rows, paid_field):
    balance = sum(max(ZERO, money_decimal(row.get('amount')) - money_decimal(row.get(paid_field))) for row in rows)
    return float(balance)
