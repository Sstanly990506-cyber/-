"""Server-side status vocabulary and transition checks for orders."""
ALIASES = {'完成': '已完成', '送出': '已送出', '已出貨': '已送出', '取消': '已取消'}
TRANSITIONS = {
    '未完成': {'未完成', '進行中', '已完成', '已送出', '已取消'},
    '進行中': {'未完成', '進行中', '已完成', '已送出', '已取消'},
    '已完成': {'未完成', '已完成', '已送出', '已取消'},
    '已送出': {'未完成', '已送出'},
    '已取消': {'未完成', '已取消'},
}


def canonical_status(value):
    if value is None or value == '':
        return '未完成'
    if not isinstance(value, str):
        raise ValueError('工單狀態格式錯誤。')
    status = ALIASES.get(value.strip(), value.strip())
    if status not in TRANSITIONS:
        raise ValueError('無法辨識工單狀態，請重新選擇。')
    return status


def validate_order_status(order, previous, *, historical_revert=False):
    incoming = order.get('status')
    if previous and incoming == previous.get('status'):
        # Keep old spelling or an unknown historical status on unrelated edits.
        return
    target = canonical_status(incoming)
    if previous and not historical_revert:
        try:
            source = canonical_status(previous.get('status'))
        except ValueError:
            source = None
        if source is None and target != '未完成':
            raise ValueError('歷史工單狀態異常，請先修正為未完成。')
        if source is not None and target not in TRANSITIONS[source]:
            raise ValueError(f'工單不可由「{source}」直接改為「{target}」，請先核對並撤回。')
    order['status'] = target
