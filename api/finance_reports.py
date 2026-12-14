"""Finance tables and exports calculated from a single projected snapshot."""
from calendar import monthrange
from datetime import date
from collections import defaultdict
from decimal import Decimal, InvalidOperation

from api.business_dates import business_day
from api.finance_amounts import ZERO, money_decimal
from api.finance_aging import aging_fields, due_delta
from api.finance_anomalies import finance_anomalies
from api.finance_overview import finance_overview, linked_receivables, range_receivables, within_dates
from api.errors import ApiError
from api.records import finance_overview_rows, list_records

PAGE_SIZE = 50


def _amounts(rows):
    for row in rows:
        yield {key: float(value) if isinstance(value, Decimal) else value for key, value in row.items()}


def _page(rows, page, full):
    if full:
        return list(_amounts(rows))
    start = (page - 1) * PAGE_SIZE
    return {'items': list(_amounts(rows[start:start + PAGE_SIZE])), 'total': len(rows), 'pageSize': PAGE_SIZE}


def _month(value):
    day = business_day(value)
    return day.isoformat()[:7] if day else '日期未填'


def _cost(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        cost = Decimal(str(value))
        return cost if cost.is_finite() and 0 <= cost <= Decimal('1.7976931348623157e308') else None
    except InvalidOperation:
        return None


def _cashflow(rows, start, end):
    months = defaultdict(lambda: [ZERO, ZERO])
    duplicates = {row.get('receivableId') for row in linked_receivables(rows) if row.get('needsReview')}
    for item in rows['receivables']:
        if item.get('id') in duplicates:
            continue
        if within_dates(item.get('date'), start, end):
            months[_month(item.get('date'))][0] += money_decimal(item.get('received'))
    for item in rows['payables']:
        day = business_day(item.get('date'))
        if not day or start <= day <= end:
            months[_month(item.get('date'))][1] += money_decimal(item.get('paid'))
    return [{'month': month, 'income': income, 'expense': expense, 'net': income - expense}
            for month, (income, expense) in sorted(months.items(), reverse=True)]


def _age_receivables(rows, today, payment_terms_days=30):
    for row in rows:
        row['remain'] = max(ZERO, row['amount'] - row['received'])
        day = business_day(row['date'])
        row['age'] = (today - day).days if day else 0
        row.update(aging_fields(row, today, payment_terms_days))


def concerns(start, end, today, receivable_days, payable_days):
    rows = finance_overview_rows(start, end, reports=True, include_linked=True)
    receivables = range_receivables(rows, start, end)
    _age_receivables(receivables, today, receivable_days)
    unpaid_receivables = [row for row in receivables if row['remain'] > 0 and not row.get('needsReview')]
    review_receivables = [row for row in receivables if row.get('needsReview')]
    payables = [{**row, 'unpaid': money_decimal(row.get('amount')) - money_decimal(row.get('paid'))} for row in rows['payables']]
    unpaid_payables = [row for row in payables if row['unpaid'] > 0]
    due_by_key = {row['key']: due_delta(row, today, receivable_days) for row in unpaid_receivables}
    due = sorted((row for row in unpaid_receivables if due_by_key[row['key']] is not None and -7 <= due_by_key[row['key']] <= 0), key=lambda row: -due_by_key[row['key']])
    overdue = sorted((row for row in unpaid_receivables if row['overdueDays'] is not None and row['overdueDays'] > 0), key=lambda row: -row['overdueDays'])
    aging = {key: {'count': 0, 'amount': ZERO} for key in ('not_due', '1_30', '31_60', '61_90', 'over_90', 'unknown')}
    for row in unpaid_receivables:
        bucket = aging[row['agingBucket']]
        bucket['count'] += 1
        bucket['amount'] += row['remain']
    recent = list_records('audits', 1, 5)['items']
    audit_fields = ('changedAt', 'orderNumber', 'field', 'before', 'after')
    audits = [{key: row.get(key) for key in audit_fields} for row in recent]
    return {
        'summary': finance_overview(start, end, today, receivable_days, payable_days, rows=rows, receivables=receivables),
        'amount': float(sum((row['amount'] for row in receivables if not row.get('needsReview')), ZERO)),
        'received': float(sum((row['received'] for row in receivables if not row.get('needsReview')), ZERO)),
        'remaining': float(sum((row['remain'] for row in receivables if not row.get('needsReview')), ZERO)),
        'overdue': list(_amounts(overdue[:50])), 'overdueCount': len(overdue), 'audits': audits, 'dueCount': len(due), 'dueSoon': list(_amounts(due[:50])),
        'reviewReceivables': list(_amounts(review_receivables)),
        'anomalies': finance_anomalies(rows, start, end),
        'aging': {key: {'count': bucket['count'], 'amount': float(bucket['amount'])} for key, bucket in aging.items()},
        'receivables': list(_amounts(sorted(unpaid_receivables, key=lambda row: row['remain'], reverse=True)[:8])),
        'payables': list(_amounts(sorted(unpaid_payables, key=lambda row: row['unpaid'], reverse=True)[:8])),
        'payablesToday': list(_amounts([row for row in unpaid_payables if business_day(row.get('date')) == today][:50])),
        'receivablesToday': list(_amounts([row for row in unpaid_receivables if due_by_key[row['key']] == 0][:50])),
        'critical': list(_amounts(overdue[:5])),
        'soon': list(_amounts(due[:5])),
        'unpaid': list(_amounts(unpaid_payables[:5])),
        'cashflow': list(_amounts(_cashflow(rows, start, end)[:6])),
    }


def reports(start, end, today, close_month, pages, export='', customer='', customer_id='', payment_terms_days=30):
    monthly_only = export in ('month', 'statement')
    if not monthly_only:
        rows = finance_overview_rows(start, end, reports=True, include_linked=export in ('', 'a', 'c'))
    if export in ('', 'a'):
        report_a = range_receivables(rows, start, end)
        _age_receivables(report_a, today, payment_terms_days)
    if export in ('', 'b'):
        report_b = []
        for row in rows['orders']:
            if not within_dates(row.get('orderDate'), start, end):
                continue
            revenue = money_decimal(row.get('totalPrice'))
            cost = _cost(row.get('actualCost'))
            report_b.append({'orderNumber': row.get('orderNumber') or '', 'customer': row.get('billingCustomer') or
                             row.get('downstream') or row.get('upstream') or '', 'revenue': revenue,
                             'cost': cost, 'gross': revenue - cost if cost is not None else None})
    if export in ('', 'c'):
        report_c = _cashflow(rows, start, end)
    if export == 'a':
        return {'items': _page(report_a, 1, True)}
    if export == 'b':
        return {'items': _page(report_b, 1, True)}
    if export == 'c':
        return {'items': _page(report_c, 1, True)}

    month_start = date.fromisoformat(close_month + '-01')
    month_end = month_start.replace(day=monthrange(month_start.year, month_start.month)[1])
    monthly_rows = finance_overview_rows(month_start, month_end, reports=True, include_linked=True)
    month_receivables = [row for row in linked_receivables(monthly_rows) if _month(row['date']) == close_month]
    _age_receivables(month_receivables, today, payment_terms_days)
    if export == 'statement':
        matches = [row for row in month_receivables if (row['customerId'] == customer_id if row.get('customerId')
                      else customer and customer.casefold() == row['customer'].strip().casefold())]
        if any(row.get('needsReview') for row in matches):
            raise ApiError('此客戶有重複關聯的應收資料，請先在財務疑慮待辦核對後，再輸出對帳單。', 409)
        return {'items': list(_amounts(sorted(matches, key=lambda row: row['date'])))}
    duplicate_count = sum(bool(row.get('needsReview')) for row in month_receivables)
    month_receivables = [row for row in month_receivables if not row.get('needsReview')]
    month_payables = [{**row, 'amount': money_decimal(row.get('amount')), 'paid': money_decimal(row.get('paid'))} for row in monthly_rows['payables'] if _month(row.get('date')) == close_month]
    for row in month_payables:
        row['unpaid'] = max(ZERO, row['amount'] - row['paid'])
    receivable = sum((row['amount'] for row in month_receivables), ZERO)
    received = sum((row['received'] for row in month_receivables), ZERO)
    payable = sum((row['amount'] for row in month_payables), ZERO)
    paid = sum((row['paid'] for row in month_payables), ZERO)
    month = {'month': close_month, 'receivableTotal': float(receivable), 'receivedTotal': float(received),
             'payableTotal': float(payable), 'paidTotal': float(paid), 'cashNet': float(received - paid),
             'receivableUnpaid': float(sum(row['remain'] for row in month_receivables)),
             'payableUnpaid': float(sum(row['unpaid'] for row in month_payables)),
             'receivedExcess': float(sum(max(ZERO, row['received'] - row['amount']) for row in month_receivables)),
             'paidExcess': float(sum(max(ZERO, row['paid'] - row['amount']) for row in month_payables))}
    month['duplicateReceivables'] = duplicate_count
    if export == 'month':
        return {'summary': month, 'receivables': list(_amounts(month_receivables)), 'payables': list(_amounts(month_payables))}
    return {'a': _page(report_a, pages[0], False), 'b': _page(report_b, pages[1], False),
            'c': _page(report_c, pages[2], False), 'summary': month}
