"""Inventory mutation history using the existing transactional audit store."""
import uuid
from datetime import datetime, timezone


def inventory_audit(account, record_id, previous, current, action):
    """Return one server-authored audit entry for a stock or unit change.

    No historical opening balance is invented. A missing snapshot means creation
    or deletion, not zero. Unit changes are recorded without assuming conversion.
    """
    fields = ('stock', 'safetyStock', 'unit')
    def snapshot(row):
        if row is None:
            return None
        return {key: row[key] for key in fields if key in row}
    before, after = snapshot(previous), snapshot(current)
    if before == after:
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
    })]
