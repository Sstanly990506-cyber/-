"""Version-guarded payment history; no invented historical transactions."""
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from api.finance_amounts import nonnegative_number

ENTITY = 'financeMovements'
PAID_FIELDS = {'receivables':'received','payables':'paid'}


def _decimal(value):
    if not nonnegative_number(value):
        return None
    return Decimal(str(value))


def _balance(row, field):
    if not row or field not in row:
        return Decimal(0)
    return _decimal(row[field])


def has_payment_history(entity, row):
    if not row:
        return False
    balance = _balance(row, PAID_FIELDS[entity])
    return bool(row.get('_paymentHistory') or balance is None or balance != 0)


def payment_change(account, entity, rid, previous, current, *, action='adjustment', reason='', reversal_of=None):
    """Record the observed change, not a guessed historical payment date."""
    field = PAID_FIELDS[entity]
    if previous and type(previous.get(field)) is type(current.get(field)) and previous.get(field) == current.get(field):
        return []
    before, after = _balance(previous,field), _balance(current,field)
    if before == after:
        return []
    if after is None:
        raise ValueError('累計付款須為有效的非負金額。')
    with localcontext() as context:
        context.prec = 800
        delta = after-before if before is not None else None
    now = datetime.now(timezone.utc).isoformat()
    eid = 'reverse-' + reversal_of if reversal_of else str(uuid.uuid4())
    current['_paymentHistory'] = True
    if current.get('source') == 'auto-order':
        current['financeReviewed'] = True
    return [(ENTITY,eid,{'id':eid,'recordId':rid,'recordEntity':entity,
        'action': action if before is not None else 'legacyCorrection',
        'before':str(before) if before is not None else None,'after':str(after),
        'delta':str(delta) if delta is not None else None,
        'recordedAt':now,'reason':reason,'actorId':account.get('id'),
        'user':account.get('display') or account.get('username') or '',
        'orderNumber':str(current.get('orderNumber') or ''),
        'party':str(current.get('customer') or current.get('vendor') or ''),
        **({'reversalOf':reversal_of} if reversal_of else {})})]


def explicit_payment(entity, row, payload):
    action = payload.get('action')
    reason = payload.get('reason')
    if not isinstance(reason,str) or not reason.strip() or len(reason.strip()) > 500:
        raise ValueError('請輸入收付款或退款原因（最多 500 字）。')
    value = payload.get('amount')
    if type(value) not in (str,int,float) or len(str(value)) > 80:
        raise ValueError('請輸入有效的金額。')
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or not Decimal(0) < amount <= Decimal('999999999999.99') or amount != amount.quantize(Decimal('.01')):
            raise ValueError()
    except (InvalidOperation,ValueError):
        raise ValueError('本次金額須大於零，最多兩位小數且不超過 999999999999.99。') from None
    return apply_delta(entity,row,amount if action == 'payment' else -amount), reason.strip()


def apply_delta(entity,row,delta):
    field = PAID_FIELDS[entity]
    before = _balance(row,field)
    if before is None:
        raise ValueError('既有累計金額無效，請先核對舊帳。')
    with localcontext() as context:
        context.prec = 800
        after = before + delta
    if after < 0:
        raise ValueError('退款不可超過已收付款金額。')
    # Existing reports use JSON numbers. Reject an unrepresentable result instead of rounding it silently.
    try:
        numeric = float(after)
        if Decimal(str(numeric)) != after:
            raise ValueError()
    except (ValueError,OverflowError,InvalidOperation):
        raise ValueError('金額超出精確儲存範圍，請先核對舊帳。') from None
    return {**row,field:numeric}


def payment_warnings(entity,row):
    paid = _balance(row,PAID_FIELDS[entity])
    total = _balance(row,'amount')
    return ['累計收付款超過帳款金額，請核對溢收或溢付。'] if paid is not None and total is not None and paid > total else []

def prepare_reversal(entity, row, original, payload):
    reason = payload.get('reason')
    if not isinstance(reason,str) or not reason.strip() or len(reason.strip())>500:
        raise ValueError('請輸入沖銷原因（最多 500 字）。')
    if (not original or original.get('recordId') != row.get('id')
            or original.get('recordEntity') != entity
            or original.get('action') not in ('payment','refund','complete')):
        raise ValueError('只能沖銷同一款項的已記錄交易。')
    try:
        delta = Decimal(original['delta'])
        if not delta.is_finite() or delta == 0:
            raise ValueError()
    except (InvalidOperation,ValueError,TypeError,KeyError):
        raise ValueError('原交易金額無法確認，不可沖銷。') from None
    return apply_delta(entity,row,delta.copy_negate()), reason.strip()
