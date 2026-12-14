"""Financial summary, report snapshot and statement queries."""
import re
from datetime import date, datetime

from api.business_dates import TAIPEI, business_day
from api.errors import ApiError
from api.finance_amounts import money_decimal, validate_finance_amounts
from api.finance_payments import LEDGER, apply_payment, payment_request, protect_payment_delete, actual_cashflow
from api.finance_periods import CLOSURES, validate_month
from api.finance_prices import price_snapshot
from api.finance_overview import finance_overview
from api.finance_reports import concerns, reports
from api.records import customer_ids_by_name, RecordConflict, finance_entry_records, finance_invoice_records, get_record, statement_records, snapshot_entities, write_record_batch
from api.storage import read_state


def overview_payload(start, end):
    today = datetime.now(TAIPEI).date()
    start_date, end_date = _date_range(start, end, today)
    settings = read_state().get('settings') or {}
    summary = finance_overview(start_date, end_date, today,
                               money_decimal(settings.get('receivableOverdueDays')) or 30,
                               money_decimal(settings.get('payableWarningDays')) or 14)
    return {'ok': True, 'summary': summary}


def _date_range(start, end, today):
    start_date = today.replace(day=1) if start is None else (business_day(start) if start else date.min)
    end_date = today if end is None else (business_day(end) if end else date.max)
    if not start_date or not end_date or start_date > end_date:
        raise ApiError('報表日期區間無效。', 400)
    return start_date, end_date


def report_payload(start, end, month, pages, export, customer):
    today = datetime.now(TAIPEI).date()
    start_date, end_date = _date_range(start, end, today)
    month = month or today.isoformat()[:7]
    if month.startswith('0000-') or not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', month) or export not in ('', 'a', 'b', 'c', 'month', 'statement', 'actual', 'period'):
        raise ApiError('報表月份或匯出類型無效。', 400)
    try:
        parsed_pages = tuple(int(page) for page in pages)
        if not all(1 <= page <= 100000 for page in parsed_pages):
            raise ValueError
    except (TypeError, ValueError):
        raise ApiError('報表頁碼無效。', 400) from None
    if export == 'period':
        current = get_record(CLOSURES, month) or {}
        return {'ok': True, 'month': month, 'closed': current.get('closed') is True,
                'version': current.get('_updatedAt', 0), 'history': current.get('history', [])}
    if export == 'actual':
        return {'ok': True, **actual_cashflow(snapshot_entities(('receivables', 'payables')), start_date, end_date)}
    customer_id = customer
    customer = ''
    if export == 'statement':
        record = get_record('customers', customer_id) if customer_id else None
        if not record:
            raise ApiError('請先選擇對帳客戶。', 400)
        name = str(record.get('name') or '').strip()
        if customer_ids_by_name([name], include_inactive=True).get(name.lower()) == customer_id:
            customer = name
    settings = read_state().get('settings') or {}
    terms = money_decimal(settings.get('receivableOverdueDays')) or 30
    return {'ok': True, **reports(start_date, end_date, today, month, parsed_pages, export, customer, customer_id, payment_terms_days=terms)}


def concerns_payload(start, end):
    today = datetime.now(TAIPEI).date()
    start_date, end_date = _date_range(start, end, today)
    settings = read_state().get('settings') or {}
    return {'ok': True, **concerns(start_date, end_date, today,
                                  money_decimal(settings.get('receivableOverdueDays')) or 30,
                                  money_decimal(settings.get('payableWarningDays')) or 14)}


def period_action(payload, account):
    if not account or account.get('role') != 'admin':
        raise ApiError('僅管理員可以執行月結鎖定或重新開帳。', 403)
    try:
        month = validate_month(payload.get('month'))
        now = datetime.now(TAIPEI)
        closed = payload['action'] == 'closeMonth'
        if closed and month >= now.date().isoformat()[:7]:
            raise ValueError('只能鎖定已結束的月份。')
        reason = str(payload.get('reason') or '').strip()
        if not reason or len(reason) > 500:
            raise ValueError('請提供操作原因（最多 500 字）。')
        version = payload.get('expectedVersion')
        if type(version) is not int or version < 0:
            raise ValueError('請先核對月結版本。')
        current = get_record(CLOSURES, month) or {}
        if current.get('_updatedAt', 0) != version:
            raise RecordConflict('月結狀態已變更，請重新查詢。')
        if (current.get('closed') is True) == closed:
            raise ValueError('月結狀態未變更。')
        history = [*current.get('history', []), {
            'closed': closed, 'reason': reason, 'actor': account.get('username') or account.get('display') or 'unknown',
            'recordedAt': now.isoformat(),
        }]
        row = {'id': month, 'closed': closed, 'history': history}
        result = write_record_batch([(CLOSURES, month, row)], expected_versions={(CLOSURES, month): version})
        return {**result, 'month': month, 'closed': closed}
    except RecordConflict as err:
        raise ApiError(str(err), 409, conflict=True) from err
    except ValueError as err:
        raise ApiError(str(err), 400) from err


def action_payload(payload, account=None):
    if not isinstance(payload, dict):
        raise ApiError('缺少款項資料。', 400)
    if payload.get('action') in ('closeMonth', 'reopenMonth'):
        return period_action(payload, account)
    entity, operation = payload.get('entity'), payload.get('action')
    if entity not in ('receivables', 'payables') or operation not in ('complete', 'delete', 'link', 'payment') or (operation == 'link' and entity != 'receivables'):
        raise ApiError('款項操作無效。', 400)
    rid = str(payload.get('id') or '')
    try:
        version = int(payload.get('expectedVersion'))
    except (ValueError, TypeError, OverflowError):
        raise ApiError('請先核對款項版本。', 400) from None
    item = get_record(entity, rid) if rid else None
    guards = {}
    if operation == 'payment':
        if not item:
            raise ApiError('找不到這筆款項。', 404)
        try:
            now = datetime.now(TAIPEI)
            request = payment_request(payload, now.date())
            actor = (account or {}).get('username') or (account or {}).get('display') or 'unknown'
            updated, replay = apply_payment(entity, item, request, actor, now.isoformat())
            if replay:
                return {'ok': True, 'replayed': True, 'updatedAt': item['_updatedAt'], 'transactionId': request['id']}
            if version != item.get('_updatedAt'):
                raise RecordConflict('款項已更新，請重新核對。')
            updated.pop('_updatedAt', None)
            result = write_record_batch([(entity, rid, updated)], expected_versions={(entity, rid): version},
                                        unique_receivable_links=entity == 'receivables', payment_event_key=(entity, rid))
            return {**result, 'transactionId': request['id'], 'replayed': False}
        except RecordConflict as err:
            current = get_record(entity, rid)
            if current:
                try:
                    _, replay = apply_payment(entity, current, request, actor, now.isoformat())
                    if replay:
                        return {'ok': True, 'replayed': True, 'updatedAt': current['_updatedAt'], 'transactionId': request['id']}
                except ValueError:
                    pass
            raise ApiError(str(err), 409, conflict=True) from err
        except ValueError as err:
            raise ApiError(str(err), 400) from err
    if not rid and entity == 'receivables' and operation == 'complete':
        order_id = str(payload.get('orderId') or '')
        order = get_record('orders', order_id) if order_id else None
        if not order or order.get('status') not in ('已完成', '已送出') or order.get('_updatedAt') != version:
            raise ApiError('工單已更新，請重新核對款項。', 409, conflict=True)
        number = str(order.get('orderNumber') or '').strip() or f'ORDER-{order_id}'
        _, related = finance_entry_records(number)
        if related:
            raise ApiError('工單已有應收紀錄，請重新核對款項。', 409, conflict=True)
        rid = f'auto-order-{order_id}'
        item = {'id': rid, 'source': 'auto-order', 'orderId': order_id, 'orderNumber': number,
                'customer': order.get('billingCustomer') or order.get('downstream') or order.get('upstream') or '-',
                'date': order.get('orderDate') or datetime.now(TAIPEI).date().isoformat(),
                'amount': float(money_decimal(order.get('totalPrice'))),
                'priceSnapshot': price_snapshot(order, datetime.now(TAIPEI).isoformat())}
        guards[('orders', order_id)] = version
        version = 0
    elif not item:
        raise ApiError('找不到這筆款項。', 404)
    if operation == 'link':
        oid = str(payload.get('orderId') or '')
        order = get_record('orders', oid) if oid else None
        number = str(item.get('orderNumber') or '').strip().lower()
        if (item.get('orderId') or not number or not order
                or order.get('_updatedAt') != payload.get('expectedOrderVersion')
                or str(order.get('orderNumber') or '').strip().lower() != number):
            raise ApiError('工單或款項已變更，請重新核對應收關聯。', 409, conflict=True)
        guards[('orders', oid)] = order['_updatedAt']
        item = {**item, 'orderId': oid, 'orderNumber': order['orderNumber'], 'financeReviewed': True}
    guards[(entity, rid)] = version
    try:
        if operation == 'delete':
            protect_payment_delete(item)
            return write_record_batch([], [(entity, rid)], expected_versions=guards)
        if operation == 'complete':
            if LEDGER in item:
                raise ValueError('已有交易流水帳，請使用收付款交易操作。')
            field = 'received' if entity == 'receivables' else 'paid'
            item = {**item, field: item.get('amount') or 0}
        validate_finance_amounts(entity, item)
        item.pop('_updatedAt', None)
        return write_record_batch([(entity, rid, item)], expected_versions=guards, unique_receivable_links=entity == 'receivables')
    except RecordConflict as err:
        raise ApiError(str(err), 409, conflict=True) from err
    except ValueError as err:
        raise ApiError(str(err), 400) from err


def details_payload():
    entities = ('orders', 'customers', 'receivables', 'payables', 'audits')
    rows, cursor = snapshot_entities(entities, with_cursor=True)
    return {'ok': True, 'records': rows, 'cursor': cursor}


def invoice_payload(after_tick, after_id, full):
    try:
        after = (int(after_tick), after_id) if after_tick and after_id else None
        if bool(after_tick) != bool(after_id) or (after and not 0 <= after[0] <= 9223372036854775807) or len(after_id) > 512:
            raise ValueError
    except (ValueError, TypeError):
        raise ApiError('發票工單分頁位置無效。', 400) from None
    return finance_invoice_records(after, full == '1')


def entry_payload(number):
    number = str(number or '').strip()
    if len(number) > 200:
        raise ApiError('工單編號不可超過 200 字。', 400)
    orders, receivables = finance_entry_records(number)
    exact = [row for row in orders if str(row.get('orderNumber') or '').strip().lower() == number.lower()]
    order = exact[0] if len(exact) == 1 else None
    if order:
        order = {key: order.get(key) for key in ('id', 'orderNumber', 'billingCustomer', 'upstream', 'downstream', 'orderDate', 'totalPrice')}
    return {'ok': True, 'order': order, 'suggestions': list(dict.fromkeys(str(row['orderNumber']).strip() for row in orders)),
            'receivable': receivables[0] if len(receivables) == 1 else None, 'ambiguousReceivable': len(receivables) > 1}


def statement_payload(customer_id, month, include_pending):
    if not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', month):
        raise ApiError('請選擇正確的帳單月份。', 400)
    statuses = ['已完成', '已送出']
    if include_pending == '1':
        statuses.extend(['未完成', '進行中'])
    matches, orders = statement_records(customer_id, month, statuses)
    if not matches or not str(matches[0].get('name') or '').strip():
        raise ApiError('找不到帳單客戶。', 404)
    if len(matches) > 1:
        raise ApiError('有同名客戶，請先整理客戶名稱，避免混入其他公司的帳單。', 409)
    customer = {key: matches[0].get(key) for key in ('id', 'name', 'phone', 'fax', 'address', 'taxId')}
    return {'ok': True, 'items': orders, 'customer': customer}
