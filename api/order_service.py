"""Prepare versioned order, audit and receivable writes for one transaction."""
import uuid
import math
from datetime import datetime, timezone

from api import storage
from api.business_dates import TAIPEI
from api.errors import ApiError
from api.finance_amounts import money_decimal
from api.records import customer_ids_by_name, orders_by_number, related_receivables, snapshot_entity


def _amount(value):
    return float(money_decimal(value))


def prepare_order_write(account, record_id, order, previous, receivables=None, orders=None):
    previous = previous or {}
    fields = {'sheetCount': '數量', 'sizeLength': '長度', 'sizeWidth': '寬度',
              'totalPrice': '總價', 'unitPrice': '單價', 'actualCost': '實際成本'}
    for field, label in fields.items():
        value = order.get(field)
        if value is None or value == '':
            continue
        try:
            valid = not isinstance(value, bool) and math.isfinite(float(value)) and float(value) >= 0
        except (TypeError, ValueError, OverflowError):
            valid = False
        # Preserve pre-existing legacy data while allowing other fields to be edited.
        if not valid and (field not in previous or type(value) is not type(previous[field]) or value != previous[field]):
            raise ApiError(f'{label}必須是有效的非負數字。', 400)
    names = {
        'billingCustomerId': (order.get('billingCustomer') or order.get('upstream'), previous.get('billingCustomer') or previous.get('upstream')),
        'upstreamCustomerId': (order.get('upstream'), previous.get('upstream')),
        'downstreamCustomerId': (order.get('downstream'), previous.get('downstream')),
    }
    unmatched = [name for field, (name, old) in names.items() if name and (name != old or not previous.get(field))]
    customers = customer_ids_by_name(unmatched)
    for field, (name, old) in names.items():
        order.pop(field, None)
        customer_id = previous.get(field) if name and name == old else None
        customer_id = customer_id or customers.get(str(name or '').strip().lower())
        if customer_id:
            order[field] = customer_id
    order.pop('completedAt', None)
    if order.get('status') == '已完成' and (previous or {}).get('status') != '已完成':
        order['completedAt'] = datetime.now(timezone.utc).isoformat()
    elif (previous or {}).get('completedAt'):
        order['completedAt'] = previous['completedAt']
    writes = [('orders', record_id, order)]
    linked_writes, linked_deletes, guards = order_receivable_changes(order, record_id, previous, receivables, orders)
    writes.extend(linked_writes)
    guards[('orders', record_id)] = int((previous or {}).get('_updatedAt') or 0)
    if previous:
        for field, label in (('totalPrice', '總價'), ('status', '狀態'), ('actualCost', '實際成本')):
            if previous.get(field) == order.get(field):
                continue
            audit_id = str(uuid.uuid4())
            writes.append(('audits', audit_id, {
                'id': audit_id, 'orderNumber': order.get('orderNumber') or previous.get('orderNumber'),
                'field': label, 'before': previous.get(field), 'after': order.get(field),
                'changedAt': datetime.now(timezone.utc).isoformat(),
                'user': account.get('display') or account.get('username'), 'device': '工單 API',
            }))
    return writes, linked_deletes, guards


def order_receivable_changes(order, record_id, previous=None, receivables=None, orders=None):
    key=str(order.get('orderNumber') or '').strip() or f'ORDER-{record_id}'
    old_key=str((previous or {}).get('orderNumber') or '').strip() or key
    if receivables is None:
        receivables = find_related_receivables([record_id], {key, old_key})
    rows=[row for row in receivables if row.get('source')=='auto-order']
    existing=next((row for row in rows if row.get('orderId')==record_id),None)
    if not existing:
        legacy=[row for row in rows if not row.get('orderId') and str(row.get('orderNumber') or '').strip() in {key,old_key}]
        if legacy:
            candidates = orders if orders is not None else find_orders_by_number({key, old_key})
            others=[row for row in candidates if row.get('id')!=record_id and str(row.get('orderNumber') or '').strip() in {key,old_key}]
            if len(legacy)>1 or others:
                raise ApiError('舊帳款存在重複工號，請先在財務資料核對工單關聯，避免覆蓋收款。',409,conflict=True)
            existing=legacy[0]
    row_id=(existing or {}).get('id') or f'auto-order-{record_id}'
    guards = {('receivables', row_id): int((existing or {}).get('_updatedAt') or 0)}
    if order.get('status') not in {'已完成','已送出'} or _amount(order.get('totalPrice')) <= 0:
        # Reopening an order does not cancel payments or the related balance.
        if existing and _amount(existing.get('received')) != 0:
            return [], [], guards
        return [], [('receivables', row_id)] if existing else [], guards
    row={
        'id':row_id,'source':'auto-order','orderId':record_id,
        'date':order.get('orderDate') or datetime.now(TAIPEI).date().isoformat(),
        'customer':order.get('billingCustomer') or order.get('upstream') or '-',
        'orderNumber':key,'amount':_amount(order.get('totalPrice')),
        'received':_amount((existing or {}).get('received')),
    }
    if existing:
        previous = previous or {}
        prior_values = {
            'date': previous.get('orderDate'),
            'customer': previous.get('billingCustomer') or previous.get('upstream') or '-',
            'amount': _amount(previous.get('totalPrice')),
        }
        for field, prior in prior_values.items():
            # Finance may agree a different amount, customer or accounting date.
            # Only values that still track the old order should follow an edit.
            if existing.get(field) is not None and existing[field] != prior:
                row[field] = existing[field]
        original = {k: v for k, v in existing.items() if k != '_updatedAt'}
        row = {**original, **row}
        if row == original:
            return [], [], guards
    if row.get('customer') == (order.get('billingCustomer') or order.get('upstream') or '-'):
        if order.get('billingCustomerId'):
            row['customerId'] = order['billingCustomerId']
        else:
            row.pop('customerId', None)
    return [('receivables',row_id,row)], [], guards


def find_related_receivables(ids, numbers):
    return related_receivables(ids, numbers) if storage.DATABASE_URL else snapshot_entity('receivables')


def find_orders_by_number(numbers):
    return orders_by_number(numbers) if storage.DATABASE_URL else snapshot_entity('orders')
