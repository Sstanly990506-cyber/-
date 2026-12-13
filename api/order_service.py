"""Prepare versioned order, audit and receivable writes for one transaction."""
import uuid
import math
from datetime import datetime, timezone

from api import storage
from api.business_dates import TAIPEI, business_day
from api.errors import ApiError
from api.finance_amounts import money_decimal
from api.records import customer_candidates_by_name, orders_by_number, related_receivables, snapshot_entity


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
    delivery = order.get('orderDate')
    if delivery not in (None, '', previous.get('orderDate')) and business_day(delivery) is None:
        raise ApiError('交貨日期必須是有效日期（YYYY-MM-DD）。', 400)
    names = {
        'billingCustomerId': (order.get('billingCustomer') or order.get('upstream'), previous.get('billingCustomer') or previous.get('upstream')),
        'upstreamCustomerId': (order.get('upstream'), previous.get('upstream')),
        'downstreamCustomerId': (order.get('downstream'), previous.get('downstream')),
    }
    unmatched = [name for field, (name, old) in names.items() if name and (name != old or not previous.get(field))]
    customers = customer_candidates_by_name(unmatched, include_inactive=True)
    customer_guards = {}
    for field, (name, old) in names.items():
        order.pop(field, None)
        customer_id = previous.get(field) if name and name == old else None
        if not customer_id:
            candidates = customers.get(str(name or '').strip().lower(), [])
            active = [row for row in candidates if row['active']]
            if candidates and not active and name != old:
                raise ApiError('這個客戶已停用，請先核對或重新啟用客戶再建立交易。', 409, conflict=True)
            if len(active) == 1:
                selected = active[0]
                customer_id = selected['id']
                customer_guards[('customers', customer_id)] = int(selected['version'])
        if customer_id:
            order[field] = customer_id
    for field, status in (('completedAt', '已完成'), ('shippedAt', '已送出')):
        order.pop(field, None)
        if order.get('status') == status and previous.get('status') != status:
            order[field] = datetime.now(timezone.utc).isoformat()
        elif previous.get(field):
            order[field] = previous[field]
    writes = [('orders', record_id, order)]
    linked_writes, linked_deletes, guards = order_receivable_changes(order, record_id, previous, receivables, orders)
    writes.extend(linked_writes)
    guards.update(customer_guards)
    guards[('orders', record_id)] = int((previous or {}).get('_updatedAt') or 0)
    if previous:
        for field, label in (('totalPrice', '總價'), ('status', '狀態'), ('actualCost', '實際成本'),
                             ('sheetCount','計算張數'), ('sheetCountText','數量'), ('sizeLength','天'), ('sizeWidth','地'),
                             ('sizeUnit','單位'), ('glossType','上光'), ('address','送貨地址'), ('orderNumber','工單編號'),
                             ('orderDate','交貨日期'), ('billingCustomer','客戶'), ('upstream','上游'), ('downstream','下游'),
                             ('itemName','品名'), ('unitPrice','單價'), ('pricingMode','計價方式'),
                             ('machineType','尺寸級距'), ('note','備註')):
            if previous.get(field) == order.get(field):
                continue
            audit_id = str(uuid.uuid4())
            writes.append(('audits', audit_id, {
                'id': audit_id, 'recordId': record_id, 'orderNumber': order.get('orderNumber') or previous.get('orderNumber'),
                'field': label, 'before': previous.get(field), 'after': order.get(field),
                'changedAt': datetime.now(timezone.utc).isoformat(),
                'actorId': account.get('id'), 'user': account.get('display') or account.get('username'), 'device': '工單 API',
            }))
    return writes, linked_deletes, guards


def adjusted_receivable_terms(receipt, previous):
    prior_date = previous.get('orderDate') or business_day(previous.get('completedAt'))
    prior_values = {
        'date': str(prior_date) if prior_date else None,
        'customer': previous.get('billingCustomer') or previous.get('upstream') or '-',
        'amount': money_decimal(previous.get('totalPrice')),
    }
    adjusted = {}
    for field, prior in prior_values.items():
        value = receipt.get(field)
        if value is not None and (field in (receipt.get('financeAdjustedFields') or [])
                                  or (money_decimal(value) if field == 'amount' else value) != prior):
            adjusted[field] = value
    return adjusted


def keep_receivable(receipt, adjusted):
    return bool(receipt.get('source') != 'auto-order' or money_decimal(receipt.get('received'))
                or adjusted or receipt.get('financeReviewed') or receipt.get('_paymentHistory') or receipt.get('note') or receipt.get('dueDate'))


def order_receivable_changes(order, record_id, previous=None, receivables=None, orders=None):
    previous = previous or {}
    key = str(order.get('orderNumber') or '').strip() or f'ORDER-{record_id}'
    old_key = str(previous.get('orderNumber') or '').strip() or key
    numbers = {key.lower(), old_key.lower()}
    if receivables is None:
        receivables = find_related_receivables([record_id], numbers)
    def number(row):
        return str(row.get('orderNumber') or '').strip().lower()
    linked = [row for row in receivables if row.get('orderId') == record_id]
    legacy = [row for row in receivables if not row.get('orderId') and number(row) in numbers]
    if legacy:
        candidates = orders if orders is not None else find_orders_by_number(numbers)
        if len(legacy) > 1 or linked or any(row['id'] != record_id and number(row) in numbers for row in candidates):
            if previous and all(order.get(f) == previous.get(f) for f in
                                ('status', 'orderNumber', 'totalPrice', 'billingCustomer', 'upstream', 'orderDate')):
                return [], [], {}
            raise ApiError('舊帳款存在重複工號，請先在財務資料核對工單關聯，避免覆蓋收款。', 409, conflict=True)
    matches = linked or legacy
    guards = {('receivables', row['id']): int(row.get('_updatedAt') or 0) for row in matches}
    if len(matches) > 1:
        # Preserve every source row until finance reconciles the duplicates.
        return [], [], guards
    existing = matches[0] if matches else None
    row_id = existing['id'] if existing else f'auto-order-{record_id}'
    guards.setdefault(('receivables', row_id), 0)
    if existing and existing.get('source') != 'auto-order':
        if existing.get('orderId') == record_id and existing.get('orderNumber') == key:
            return [], [], guards
        row = {k: v for k, v in existing.items() if k != '_updatedAt'}
        row.update(orderId=record_id, orderNumber=key)
        return [('receivables', row_id, row)], [], guards

    original = {k: v for k, v in (existing or {}).items() if k != '_updatedAt'}
    adjusted = adjusted_receivable_terms(original, previous)
    if order.get('status') not in {'已完成', '已送出'} or _amount(order.get('totalPrice')) <= 0:
        if existing and keep_receivable(existing, adjusted):
            # Remember overrides across reopening even if the interim order happens
            # to equal the adjusted amount, date or customer on the next edit.
            row = {**original, 'orderId': record_id, 'orderNumber': key}
            if adjusted:
                row['financeAdjustedFields'] = sorted(adjusted)
            if row != original:
                return [('receivables', row_id, row)], [], guards
            return [], [], guards
        return [], [('receivables', row_id)] if existing else [], guards

    customer = order.get('billingCustomer') or order.get('upstream') or '-'
    row = {
        **original, 'id': row_id, 'source': 'auto-order', 'orderId': record_id,
        'date': order.get('orderDate') or (existing or {}).get('date') or datetime.now(TAIPEI).date().isoformat(),
        'customer': customer, 'orderNumber': key, 'amount': _amount(order.get('totalPrice')),
        'received': _amount((existing or {}).get('received')), **adjusted,
    }
    # If the order catches up to an independent adjustment, comparing the
    # values on the next edit would no longer detect that override.
    next_terms = {'customer': customer, 'date': order.get('orderDate'), 'amount': money_decimal(order.get('totalPrice'))}
    if any((money_decimal(value) if field == 'amount' else value) == next_terms[field]
           for field, value in adjusted.items()):
        row['financeAdjustedFields'] = sorted(adjusted)
    if row['customer'] == customer:
        if order.get('billingCustomerId'):
            row['customerId'] = order['billingCustomerId']
        else:
            row.pop('customerId', None)
    if row == original:
        return [], [], guards
    return [('receivables', row_id, row)], [], guards


def find_related_receivables(ids, numbers):
    return related_receivables(ids, numbers) if storage.DATABASE_URL else snapshot_entity('receivables')


def find_orders_by_number(numbers):
    return orders_by_number(numbers) if storage.DATABASE_URL else snapshot_entity('orders')
