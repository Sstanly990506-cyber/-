"""Accounting-period policy used by the record transaction."""
from datetime import date
from api.business_dates import business_day

CLOSURES = 'financeClosures'
FINANCE_ENTITIES = {'orders', 'receivables', 'payables'}
IGNORED_FIELDS = {'_updatedAt', '_expectedVersion', '_saveOperation', '_operationId', 'sortOrder', '_recycledAt'}


def accounting_month(value):
    day = business_day(value)
    return day.isoformat()[:7] if day else None


def validate_month(value):
    if not isinstance(value, str):
        raise ValueError('月份格式無效。')
    try:
        day = date.fromisoformat(value + '-01')
        if day.isoformat()[:7] != value:
            raise ValueError()
    except ValueError:
        raise ValueError('月份格式無效。') from None
    return value


def period_change(entity, previous, proposed, closed, *, payment=False):
    """Freeze invoice-month changes; explicit payments use their actual month."""
    if entity not in FINANCE_ENTITIES or not closed:
        return
    old = previous or {}
    new = proposed or {}
    if payment:
        if entity == 'orders' or not previous or not proposed:
            raise ValueError('收付款交易必須對應既有帳款。')
        field = 'received' if entity == 'receivables' else 'paid'
        ignored = IGNORED_FIELDS | {field, 'paymentLedger'}
        if {k: v for k, v in old.items() if k not in ignored} != {k: v for k, v in new.items() if k not in ignored}:
            raise ValueError('收付款操作不可同時修改帳款。')
        event = new['paymentLedger']['entries'][-1]
        month = accounting_month(event.get('date'))
        if not month or month in closed:
            raise ValueError('交易日期所屬月份已鎖定或無效。')
        return
    if previous and proposed and {k: v for k, v in old.items() if k not in IGNORED_FIELDS} == {k: v for k, v in new.items() if k not in IGNORED_FIELDS}:
        return
    field = 'orderDate' if entity == 'orders' else 'date'
    if any(accounting_month(row.get(field)) in closed for row in (old, new)):
        raise ValueError('帳款或工單所屬月份已鎖定，請先取得授權重新開帳。')
