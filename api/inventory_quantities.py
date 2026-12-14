"""Inventory quantity and explicit unit conversion rules (no implicit rounding)."""
from decimal import Decimal, InvalidOperation, localcontext

MAX_QUANTITY = Decimal(2**53 - 1)
UNITS = {
    'kg': ('mass', 3), '公斤': ('mass', 3), 'g': ('mass', 0), '公克': ('mass', 0),
    'l': ('volume', 3), '公升': ('volume', 3), 'ml': ('volume', 0), '毫升': ('volume', 0),
    'm': ('length', 3), '公尺': ('length', 3), 'cm': ('length', 1), '公分': ('length', 1),
    'mm': ('length', 0), '毫米': ('length', 0),
}


def quantity(value, *, legacy=False):
    """Read a JSON number exactly as sent; legacy records may contain numeric strings."""
    if legacy and value in (None, ''):
        value = 0
    if type(value) not in ((int, float, str) if legacy else (int, float)):
        raise ValueError('庫存與安全庫存須為有效的非負數字。')
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError('庫存與安全庫存須為有效的非負數字。') from None
    if not result.is_finite() or result < 0 or result > MAX_QUANTITY:
        raise ValueError('庫存與安全庫存超出有效數量範圍。')
    if result and result.adjusted() < -99:
        raise ValueError('庫存數量超出既有查詢支援的精度。')
    return result


def json_quantity(value):
    """Keep the existing JSON-number contract, rejecting lossy conversions."""
    if value < 0 or value > MAX_QUANTITY or (value and value.adjusted() < -99):
        raise ValueError('換算結果超出有效庫存範圍。')
    if value == value.to_integral_value():
        return int(value)
    number = float(value)
    if Decimal(str(number)) != value:
        raise ValueError('換算結果超出現有數字精度，不得自動四捨五入。')
    return number


def unit_key(unit):
    return str(unit or 'kg').strip().casefold() or 'kg'


def converted_quantities(previous, target_unit):
    source = unit_key(previous.get('unit'))
    target = unit_key(target_unit)
    values = {field: quantity(previous.get(field), legacy=True)
              for field in ('stock', 'safetyStock')}
    if source != target:
        old, new = UNITS.get(source), UNITS.get(target)
        if not old or not new or old[0] != new[0]:
            if any(values.values()):
                raise ValueError('單位無法直接換算，請先核對實際庫存及安全庫存。')
        else:
            with localcontext() as ctx:
                ctx.prec = 100
                values = {field: value.scaleb(old[1] - new[1]) for field, value in values.items()}
    return {field: json_quantity(value) for field, value in values.items()}


def legacy_quantity(value):
    try:
        return quantity(value, legacy=True)
    except ValueError:
        return Decimal(0)


def difference(left, right):
    with localcontext() as ctx:
        ctx.prec = 150
        return left - right


def replenish_quantity(row):
    shortage = max(Decimal(0), difference(legacy_quantity(row.get('safetyStock')),
                                           legacy_quantity(row.get('stock'))))
    return format(shortage, 'f')
