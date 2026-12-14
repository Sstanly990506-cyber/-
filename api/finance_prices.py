"""Server-side price evidence captured when a new receivable is created."""
from decimal import Decimal, InvalidOperation

PRICE_SNAPSHOT = 'priceSnapshot'


def _price_text(value):
    if value is None or value == '' or isinstance(value, bool):
        return None
    try:
        value = Decimal(str(value))
        return str(value) if value.is_finite() and value >= 0 else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def price_snapshot(order, captured_at):
    """Capture known order terms only; never look up today's price rules."""
    return {
        'orderId': order.get('id'),
        'unitPrice': _price_text(order.get('unitPrice')),
        'totalPrice': _price_text(order.get('totalPrice')),
        'sheetCount': _price_text(order.get('sheetCount')),
        'priceUnit': order.get('priceUnit'),
        'capturedAt': captured_at,
    }


def preserve_price_snapshot(previous, proposed):
    """Historical evidence cannot be replaced by an ordinary edit."""
    if previous and PRICE_SNAPSHOT in previous:
        if proposed.get(PRICE_SNAPSHOT) != previous[PRICE_SNAPSHOT]:
            raise ValueError('歷史價格快照不可覆寫。')
    elif previous and PRICE_SNAPSHOT in proposed:
        raise ValueError('不得為既有帳款補造歷史價格快照。')
