"""Read-only financial reconciliation; findings require human review."""
from collections import Counter, defaultdict
from api.business_dates import business_day
from api.finance_amounts import ZERO, money_decimal, nonnegative_number


def finance_anomalies(rows, start, end):
    def in_range(value):
        day = business_day(value)
        return day is None or start <= day <= end

    def number(row):
        return str(row.get('orderNumber') or '').strip().casefold()

    orders = {row['id']: row for row in rows['orders']}
    by_number = defaultdict(list)
    for order in orders.values():
        if number(order):
            by_number[number(order)].append(order)
    receipt_numbers = {number(row) for row in rows['receivables'] if number(row)}
    linked = defaultdict(list)
    findings = []

    def flag(code, entity, row, **details):
        findings.append({'code': code, 'entity': entity, 'id': row['id'], **details})

    for receipt in rows['receivables']:
        explicit = receipt.get('orderId')
        candidates = by_number.get(number(receipt), []) if not explicit else []
        order = orders.get(explicit) if explicit else (candidates[0] if len(candidates) == 1 else None)
        if order:
            linked[order['id']].append(receipt)
        if not in_range(receipt.get('date')):
            continue
        if (explicit and not order) or (receipt.get('source') == 'auto-order' and not order and not candidates):
            flag('orphan_receivable', 'receivables', receipt)
        if len(candidates) > 1:
            flag('ambiguous_order_number', 'receivables', receipt)
        if explicit and order and number(receipt) and number(receipt) != number(order):
            flag('order_number_mismatch', 'receivables', receipt, orderId=order['id'])
        adjusted = receipt.get('financeAdjustedFields')
        if order and receipt.get('source') == 'auto-order' and not (isinstance(adjusted, list) and 'amount' in adjusted):
            actual, expected = receipt.get('amount'), order.get('totalPrice')
            if nonnegative_number(actual) and nonnegative_number(expected) and money_decimal(actual) != money_decimal(expected):
                flag('order_amount_mismatch', 'receivables', receipt, orderId=order['id'])
    for order_id, receipts in linked.items():
        if len(receipts) > 1:
            for receipt in receipts:
                if in_range(receipt.get('date')):
                    flag('duplicate_receivable_link', 'receivables', receipt, orderId=order_id)
    for order in orders.values():
        if (order.get('status') in ('已完成', '已送出')
                and money_decimal(order.get('totalPrice')) > ZERO
                and not linked[order['id']]
                and in_range(order.get('orderDate'))):
            # A legacy unlinked row with this number may be the receipt.
            if number(order) in receipt_numbers:
                continue
            flag('missing_stored_receivable', 'orders', order)
    for entity, paid_field in [('receivables', 'received'), ('payables', 'paid')]:
        for row in rows[entity]:
            if not in_range(row.get('date')):
                continue
            amount, paid = row.get('amount'), row.get(paid_field)
            if not nonnegative_number(amount) or (paid not in (None, '') and not nonnegative_number(paid)):
                flag('invalid_amount', entity, row)
            elif money_decimal(paid) > money_decimal(amount):
                flag('overpayment', entity, row)
    counts = dict(Counter(item['code'] for item in findings))
    return {'total': len(findings), 'counts': counts, 'items': findings[:100]}
