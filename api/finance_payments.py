"""Explicit, versioned payment events; legacy balances retain unknown dates."""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import UUID

CENT = Decimal('0.01')
LIMIT = Decimal('999999999999.99')
FIELDS = {'receivables': 'received', 'payables': 'paid'}
LEDGER = 'paymentLedger'


def amount(value, *, exact=False):
    try:
        raw = Decimal(str(value))
        if not raw.is_finite() or raw < 0 or raw > LIMIT:
            raise ValueError()
        result = raw.quantize(CENT, rounding=ROUND_HALF_UP)
        if exact and raw != result:
            raise ValueError()
        return result
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('金額無效或超出精度範圍。') from None


def payment_request(payload, today):
    try:
        key = str(UUID(str(payload.get('transactionId'))))
        day = date.fromisoformat(str(payload.get('paymentDate')))
        if str(payload.get('paymentDate')) != day.isoformat() or day > today:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError('請提供有效的交易識別碼及實際收付款日期。') from None
    value = amount(payload.get('amount'))
    if value <= 0:
        raise ValueError('交易金額必須大於零。')
    return {'id': key, 'date': day.isoformat(), 'amount': str(value)}


def apply_payment(entity, item, request, actor, recorded_at):
    """Return updated row and replay flag. Caller must commit with CAS."""
    field = FIELDS[entity]
    old = item.get(LEDGER)
    if old is None:
        old = {'opening': str(amount(item.get(field) or 0, exact=True)), 'entries': []}
    entries = old['entries']
    for entry in entries:
        if entry['id'] == request['id']:
            if any(entry[key] != value for key, value in request.items()):
                raise ValueError('交易識別碼已使用於不同的交易。')
            return item, True
    running = amount(old['opening'], exact=True) + sum((amount(e['amount'], exact=True) for e in entries), Decimal(0))
    if running != amount(item.get(field) or 0, exact=True):
        raise ValueError('流水帳與累計款項不一致，請先核對。')
    total = amount(item.get('amount'), exact=True)
    updated = running + amount(request['amount'], exact=True)
    if updated > total:
        raise ValueError('收付款金額超過剩餘帳款。')
    event = {**request, 'actor': str(actor), 'recordedAt': recorded_at}
    return {**item, field: float(updated), LEDGER: {'opening': old['opening'], 'entries': [*entries, event]}}, False


def protect_payment_fields(entity, previous, proposed):
    """Prevent ordinary edits from overwriting an enrolled account's ledger."""
    previous = previous or {}
    field = FIELDS[entity]
    if LEDGER in previous:
        if proposed.get(LEDGER) != previous[LEDGER] or amount(proposed.get(field) or 0, exact=True) != amount(previous.get(field) or 0, exact=True):
            raise ValueError('已有交易流水帳，請使用收付款交易操作。')
        if amount(proposed.get('amount'), exact=True) < amount(previous.get(field) or 0, exact=True):
            raise ValueError('帳款金額不得低於已入帳金額。')
    elif LEDGER in proposed:
        raise ValueError('不可直接設定交易流水帳。')


def protect_payment_delete(item):
    if item and LEDGER in item:
        raise ValueError('已有收付款交易紀錄，不可刪除帳款。')


def actual_cashflow(rows, start, end):
    """Only verified, dated events enter monthly totals; opening balances do not."""
    months = {}
    undated = {entity: Decimal(0) for entity in FIELDS}
    invalid = []
    seen = {}
    for entity, field in FIELDS.items():
        for row in rows[entity]:
            ledger = row.get(LEDGER)
            if isinstance(ledger, dict) and isinstance(ledger.get('entries'), list):
                for event in ledger['entries']:
                    if isinstance(event, dict) and isinstance(event.get('id'), str) and event['id']:
                        seen.setdefault(event['id'], []).append((entity, row['id']))
    for entity, field in FIELDS.items():
        for row in rows[entity]:
            try:
                ledger = row.get(LEDGER)
                if ledger is None:
                    undated[entity] += amount(row.get(field) or 0, exact=True)
                    continue
                opening = amount(ledger['opening'], exact=True)
                entries = ledger['entries']
                parsed = []
                for event in entries:
                    day = date.fromisoformat(event['date'])
                    value = amount(event['amount'], exact=True)
                    if day.isoformat() != event['date'] or value <= 0 or len(seen[event['id']]) != 1:
                        raise ValueError()
                    parsed.append((day, value))
                if opening + sum((value for _, value in parsed), Decimal(0)) != amount(row.get(field) or 0, exact=True):
                    raise ValueError()
                undated[entity] += opening
                for day, value in parsed:
                    if start <= day <= end:
                        bucket = months.setdefault(day.isoformat()[:7], {key: Decimal(0) for key in FIELDS})
                        bucket[entity] += value
            except (ValueError, TypeError, KeyError, AttributeError):
                invalid.append({'entity': entity, 'id': row['id']})
    return {
        'months': [{'month': month, 'income': str(values['receivables'].quantize(CENT)),
                    'expense': str(values['payables'].quantize(CENT)),
                    'net': str((values['receivables'] - values['payables']).quantize(CENT))}
                   for month, values in sorted(months.items(), reverse=True)],
        'undatedOpening': {'income': str(undated['receivables'].quantize(CENT)),
                           'expense': str(undated['payables'].quantize(CENT))},
        'unreconciledCount': len(invalid), 'unreconciled': invalid[:100],
    }
