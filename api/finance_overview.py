"""Compute the finance landing figures without transferring report records."""
from collections import defaultdict

from api import records
from api.business_dates import business_day
from api.finance_amounts import ZERO, money_decimal


def finance_overview(start, end, today, receivable_days, payable_days):
    rows = records.finance_overview_rows(start, end)
    receivables = {}
    ids_by_number = defaultdict(list)
    for order in rows['orders']:
        number = str(order.get('orderNumber') or '').strip() or f"ORDER-{order['id']}"
        ids_by_number[number].append(order['id'])
        receivables[order['id']] = (order.get('orderDate'), money_decimal(order.get('totalPrice')), ZERO)
    for receipt in rows['receivables']:
        candidates = ids_by_number[str(receipt.get('orderNumber') or '').strip()]
        key = receipt.get('orderId') or (candidates[0] if len(candidates) == 1 else receipt['id'])
        date, amount, _ = receivables.get(key, (None, ZERO, ZERO))
        if receipt.get('amount') is not None:
            amount = money_decimal(receipt['amount'])
        receivables[key] = (receipt.get('date') or date, amount, money_decimal(receipt.get('received')))

    def age(value):
        date = business_day(value)
        return (today - date).days if date else 0

    def current_month(value):
        date = business_day(value)
        return date is not None and (date.year, date.month) == (today.year, today.month)

    outstanding, payable, income, expense = ZERO, ZERO, ZERO, ZERO
    concerns = 0
    for date, amount, received in receivables.values():
        remains = max(ZERO, amount - received)
        outstanding += remains
        concerns += remains > 0 and age(date) >= receivable_days
    for row in rows['receivables']:
        if current_month(row.get('date')):
            income += money_decimal(row.get('received'))
    for row in rows['payables']:
        paid = money_decimal(row.get('paid'))
        remains = max(ZERO, money_decimal(row.get('amount')) - paid)
        concerns += remains > 0 and age(row.get('date')) >= payable_days
        day = business_day(row.get('date'))
        if day and not start <= day <= end:
            continue
        payable += remains
        if current_month(row.get('date')):
            expense += paid
    return {
        'receivable': float(outstanding), 'payable': float(payable),
        'income': float(income), 'expense': float(expense), 'net': float(income - expense),
        'concerns': concerns,
    }
