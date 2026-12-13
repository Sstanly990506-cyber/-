"""Inventory mutation history using the existing transactional audit store."""
import uuid
import math
from decimal import Decimal, InvalidOperation, localcontext
from datetime import datetime, timezone


def inventory_audit(account, record_id, previous, current, action, *, details=None):
    """Return one server-authored audit entry for a stock or unit change.

    No historical opening balance is invented. A missing snapshot means creation
    or deletion, not zero. Unit changes are recorded without assuming conversion.
    """
    fields = ('stock', 'safetyStock', 'unit', 'unitConversions')
    def snapshot(row):
        if row is None:
            return None
        return {key: row[key] for key in fields if key in row}
    before, after = snapshot(previous), snapshot(current)
    if before == after and details is None:
        return []
    row = current if current is not None else previous
    def display(value):
        if value is None:
            return '—'
        return f"{value.get('stock', '—')} {value.get('unit') or ''}".strip()
    aid = str(uuid.uuid4())
    return [('audits', aid, {
        'id': aid, 'recordId': record_id, 'entity': 'inventory',
        'orderNumber': str(row.get('material') or row.get('name') or record_id),
        'field': '庫存異動', 'action': action,
        'before': display(before), 'after': display(after),
        'inventoryBefore': before, 'inventoryAfter': after,
        'changedAt': datetime.now(timezone.utc).isoformat(),
        'actorId': account.get('id'), 'user': account.get('display') or account.get('username') or '',
        'device': '庫存 API',
        **(details or {}),
    })]

def quantity(value):
    """Accept a finite decimal quantity representable by the existing JSON API."""
    if type(value) not in (str, int, float) or len(str(value)) > 80:
        raise ValueError('請輸入有效的非負數量。')
    try:
        number = Decimal(str(value))
        as_float = float(number)
        if not number.is_finite() or number < 0 or not math.isfinite(as_float) or Decimal(str(as_float)) != number:
            raise ValueError()
        return number
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError('請輸入有效的非負數量，或減少小數位數。') from None


def normalize_conversions(value, base):
    if not isinstance(value, dict) or len(value) > 20:
        raise ValueError('單位換算須為最多 20 組單位及正數比例。')
    result = {}
    for unit, factor in value.items():
        if not isinstance(unit, str) or not unit.strip() or len(unit.strip()) > 30:
            raise ValueError('換算單位名稱無效。')
        unit = unit.strip()
        if unit == base or unit in result or quantity(factor) <= 0:
            raise ValueError('換算單位不能重複、等同基本單位或使用零比例。')
        result[unit] = str(quantity(factor))
    return result


def prepare_inventory_conversion(previous, data):
    previous = previous or {}
    base = str(data.get('unit') or 'kg').strip()
    if 'unitConversions' in data:
        data['unitConversions'] = normalize_conversions(data['unitConversions'], base)
    elif base == str(previous.get('unit') or 'kg').strip() and 'unitConversions' in previous:
        data['unitConversions'] = previous['unitConversions']
    # A base-unit change never carries old factors into the new unit implicitly.


def prepare_movement(row, payload):
    action = payload.get('action')
    if action not in ('receive', 'issue', 'count', 'adjust'):
        raise ValueError('請選擇有效的庫存異動類型。')
    reason = payload.get('reason')
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
        raise ValueError('請輸入異動原因（最多 500 字）。')
    base = str(row.get('unit') or 'kg').strip()
    unit = payload.get('unit')
    if not isinstance(unit, str):
        raise ValueError('請選擇異動單位。')
    unit = unit.strip()
    if unit == base:
        factor = Decimal(1)
    else:
        factors = normalize_conversions(row.get('unitConversions', {}), base)
        if unit not in factors:
            raise ValueError('尚未設定此品項的單位換算比例。')
        factor = quantity(factors[unit])
    amount = quantity(payload.get('quantity'))
    if action in ('receive', 'issue') and amount <= 0:
        raise ValueError('進料及領料數量必須大於零。')
    current = quantity(row.get('stock'))
    with localcontext() as context:
        # The maximum span of finite IEEE-754 decimal exponents is below 650.
        context.prec = 800
        converted = quantity(str(amount * factor))
        target = current + converted if action == 'receive' else current - converted if action == 'issue' else converted
        if target < 0:
            raise ValueError('庫存不足，本次領料未儲存。')
        target = quantity(str(target))
    data = {key: value for key, value in row.items() if key not in ('_updatedAt', '_expectedVersion', '_saveOperation')}
    data['stock'] = float(target)
    data['updatedAt'] = datetime.now(timezone.utc).isoformat()
    return data, {'reason':reason.strip(), 'inputQuantity':str(amount),
                  'inputUnit':unit, 'baseQuantity':str(converted), 'baseUnit':base,
                  'conversionFactor':str(factor)}


def low_stock_notice(account, record_id, previous, current):
    """Notify inside the app when a stock item enters its low-stock state."""
    def low(row):
        if not row:
            return False
        try:
            return quantity(row.get('stock')) <= quantity(row.get('safetyStock'))
        except ValueError:
            return False
    if not low(current) or low(previous):
        return []
    rid = str(uuid.uuid4())
    name = str(current.get('material') or current.get('name') or record_id)
    now = datetime.now(timezone.utc).isoformat()
    return [('events', rid, {'id':rid, 'kind':'inventory_low', 'level':'warning',
        'recordId':record_id, 'message':f'庫存提醒：{name} 目前 {current.get("stock")} {current.get("unit") or "kg"}，安全庫存 {current.get("safetyStock")}。',
        'at':now, 'user':account.get('display') or account.get('username') or ''})]


def protected_history(row):
    return isinstance(row, dict) and row.get('entity') == 'inventory' and (
        'inventoryBefore' in row or 'inventoryAfter' in row)
