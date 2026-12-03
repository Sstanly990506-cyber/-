"""Financial summary, report snapshot and statement queries."""
import re
from datetime import date, datetime

from api.business_dates import TAIPEI, business_day
from api.errors import ApiError
from api.finance_amounts import money_decimal
from api.finance_overview import finance_overview
from api.records import get_record, list_statement_orders, snapshot_entities
from api.storage import read_state


def overview_payload(start, end):
    today = datetime.now(TAIPEI).date()
    start_date = today.replace(day=1) if start is None else (business_day(start) if start else date.min)
    end_date = today if end is None else (business_day(end) if end else date.max)
    if not start_date or not end_date or start_date > end_date:
        raise ApiError('報表日期區間無效。', 400)
    settings = read_state().get('settings') or {}
    summary = finance_overview(start_date, end_date, today,
                               money_decimal(settings.get('receivableOverdueDays')) or 30,
                               money_decimal(settings.get('payableWarningDays')) or 14)
    return {'ok': True, 'summary': summary}


def details_payload():
    entities = ('orders', 'customers', 'receivables', 'payables', 'audits')
    rows, cursor = snapshot_entities(entities, with_cursor=True)
    return {'ok': True, 'records': rows, 'cursor': cursor}

def statement_payload(customer_id, month, include_pending):
    if not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', month):
        raise ApiError('請選擇正確的帳單月份。', 400)
    customer = get_record('customers', customer_id)
    name = str((customer or {}).get('name') or '').strip()
    if not name:
        raise ApiError('找不到帳單客戶。', 404)
    statuses = ['已完成', '已送出']
    if include_pending == '1':
        statuses.extend(['未完成', '進行中'])
    return {'ok': True, 'items': list_statement_orders(name, month, statuses, customer_id)}
