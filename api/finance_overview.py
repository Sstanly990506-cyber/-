"""Compute the finance landing figures without transferring report records."""
from collections import defaultdict

from api import records
from api.business_dates import business_day
from api.finance_amounts import ZERO, money_decimal
from api.finance_aging import due_delta


def linked_receivables(rows):
    orders_by_number = defaultdict(list)
    orders = {}
    for order in rows['orders']:
        number = str(order.get('orderNumber') or '').strip() or f"ORDER-{order['id']}"
        orders_by_number[number.lower()].append(order)
        if order.get('status') in ('已完成', '已送出'):
            orders[order['id']] = {
                'customerId': order.get('billingCustomerId'), 'key': order['id'], 'orderId': order['id'],
                '_updatedAt': order.get('_updatedAt', 0),
                'customer': order.get('billingCustomer') or order.get('downstream') or order.get('upstream') or '-',
                'orderNumber': number, 'date': order.get('orderDate') or '',
                'amount': money_decimal(order.get('totalPrice')), 'received': ZERO,
            }

    groups = defaultdict(list)
    uncertain_ids = set()
    for receipt in rows['receivables']:
        order_id = receipt.get('orderId')
        number = str(receipt.get('orderNumber') or '').strip().lower()
        candidates = orders_by_number[number] if number and not order_id else []
        if len(candidates) == 1:
            order_id = candidates[0]['id']
        elif candidates:
            uncertain_ids.update(order['id'] for order in candidates)
        key = ('order', order_id) if order_id else (('number', number) if number else ('receipt', receipt['id']))
        groups[key].append(receipt)

    # Any candidate could own the orphan receipt, even one with another receipt on file.
    for order_id in uncertain_ids.intersection(orders):
        orders[order_id]['needsReview'] = True
    items = dict(orders)
    for (kind, identity), receipts in groups.items():
        order = orders.get(identity) if kind == 'order' else None
        if order is not None:
            items.pop(identity, None)
        candidates = orders_by_number[identity] if kind == 'number' else []
        needs_review = len(receipts) > 1 or len(candidates) > 1 or (kind == 'order' and identity in uncertain_ids)
        for receipt in receipts:
            linked = dict(order or {
                'orderId': identity if kind == 'order' else None,
                'orderNumber': receipt.get('orderNumber') or '(未命名工單)',
                'date': '', 'customer': '-', 'amount': ZERO,
            })
            key = (identity if kind == 'order' else
                   ('legacy:' + identity if kind == 'number' else receipt['id']))
            if needs_review:
                key = 'receivable:' + str(receipt['id'])
                linked['needsReview'] = True
            if candidates:
                linked['candidateOrders'] = [{
                    'id': row['id'], 'orderNumber': row.get('orderNumber'), 'date': row.get('orderDate'),
                    'customer': row.get('billingCustomer') or row.get('downstream') or row.get('upstream'),
                    'amount': float(money_decimal(row.get('totalPrice'))), 'itemName': row.get('itemName'),
                    'status': row.get('status'), '_updatedAt': row.get('_updatedAt', 0),
                } for row in candidates if ('order', row['id']) not in groups]
            # A legacy receipt's customer name can refer to more than one company.
            if receipt.get('customerId') or receipt.get('customer'):
                linked['customerId'] = receipt.get('customerId') or None
            if receipt.get('amount') is not None:
                linked['amount'] = money_decimal(receipt['amount'])
            linked.update(key=key, receivableId=receipt['id'], _updatedAt=receipt.get('_updatedAt', 0),
                          date=receipt.get('date') or linked['date'], dueDate=receipt.get('dueDate'),
                          customer=receipt.get('customer') or linked['customer'],
                          received=money_decimal(receipt.get('received')))
            items[('receipt', receipt['id'])] = linked
    return list(items.values())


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
        delta = due_delta(row, today, receivable_days)
        concerns += remains > 0 and delta is not None and delta > 0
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
