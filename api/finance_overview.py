"""Compute the finance landing figures without transferring report records."""
from collections import defaultdict

from api import records
from api.business_dates import business_day
from api.finance_amounts import ZERO, money_decimal


def linked_receivables(rows):
    receivables = {}
    ids_by_number = defaultdict(list)
    for order in rows['orders']:
        if order.get('status') not in ('已完成', '已送出'):
            continue
        number = str(order.get('orderNumber') or '').strip() or f"ORDER-{order['id']}"
        ids_by_number[number].append(order['id'])
        receivables[order['id']] = {
            'customerId': order.get('billingCustomerId'), 'key': order['id'], 'orderId': order['id'], '_updatedAt': order.get('_updatedAt', 0),
            'customer': order.get('billingCustomer') or order.get('downstream') or order.get('upstream') or '-',
            'orderNumber': number, 'date': order.get('orderDate') or '',
            'amount': money_decimal(order.get('totalPrice')), 'received': ZERO,
        }
    orders_by_id = dict(receivables)
    receipt_keys = []
    counts = defaultdict(int)
    for receipt in rows['receivables']:
        number = str(receipt.get('orderNumber') or '').strip()
        candidates = ids_by_number[number]
        key = receipt.get('orderId') or (candidates[0] if len(candidates) == 1 else ('legacy:' + number if number else receipt['id']))
        receipt_keys.append((receipt, key, len(candidates) > 1 and not receipt.get('orderId')))
        counts[key] += 1
    for receipt, key, ambiguous_order in receipt_keys:
        order = orders_by_id.get(key)
        duplicate = counts[key] > 1 or ambiguous_order
        if duplicate:
            # Keep each source record visible without silently selecting one.
            linked = dict(order or {'orderId': receipt.get('orderId'), 'orderNumber': receipt.get('orderNumber') or '(未命名工單)',
                                    'date': '', 'customer': '-', 'amount': ZERO})
            linked['key'] = 'receivable:' + str(receipt['id'])
            linked['needsReview'] = True
        else:
            linked = receivables.setdefault(key, {'key': key, 'orderId': receipt.get('orderId'), 'orderNumber': receipt.get('orderNumber') or '(未命名工單)',
                                                 'date': '', 'customer': '-', 'amount': ZERO})
        # A legacy receipt's name can match multiple customer records. Its
        # customer identity must never be inferred from its linked order.
        if receipt.get('customerId'):
            linked['customerId'] = receipt['customerId']
        elif receipt.get('customer'):
            linked['customerId'] = None
        linked['receivableId'] = receipt['id']
        linked['_updatedAt'] = receipt.get('_updatedAt', 0)
        if receipt.get('amount') is not None:
            linked['amount'] = money_decimal(receipt['amount'])
        linked['date'] = receipt.get('date') or linked['date']
        linked['customer'] = receipt.get('customer') or linked['customer']
        linked['received'] = money_decimal(receipt.get('received'))
        if duplicate:
            receivables.pop(key, None)
            receivables[linked['key']] = linked
    return list(receivables.values())


def within_dates(value, start, end):
    day = business_day(value)
    return day is None or start <= day <= end


def range_receivables(rows, start, end):
    return [row for row in linked_receivables(rows) if within_dates(row['date'], start, end)]


def finance_overview(start, end, today, receivable_days, payable_days, *, rows=None, receivables=None):
    if rows is None:
        rows = records.finance_overview_rows(start, end, include_linked=True)
    if receivables is None:
        receivables = range_receivables(rows, start, end)
    duplicate_receipts = {row.get('receivableId') for row in receivables if row.get('needsReview')}
    def age(value):
        date = business_day(value)
        return (today - date).days if date else 0

    def current_month(value):
        date = business_day(value)
        return date is not None and (date.year, date.month) == (today.year, today.month)

    outstanding, payable, income, expense = ZERO, ZERO, ZERO, ZERO
    concerns = 0
    for row in receivables:
        if row.get('needsReview'):
            continue
        remains = max(ZERO, row['amount'] - row['received'])
        outstanding += remains
        concerns += remains > 0 and age(row['date']) >= receivable_days
    for row in rows['receivables']:
        if row.get('id') in duplicate_receipts:
            continue
        if within_dates(row.get('date'), start, end) and current_month(row.get('date')):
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
    summary = {
        'receivable': float(outstanding), 'payable': float(payable),
        'income': float(income), 'expense': float(expense), 'net': float(income - expense),
        'concerns': concerns,
    }
    duplicates = sum(bool(row.get('needsReview')) for row in receivables)
    if duplicates:
        summary['duplicateReceivables'] = duplicates
    return summary
