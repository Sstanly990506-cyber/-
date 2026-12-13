"""Dashboard summaries for staff that do not transfer full work-order rows."""
from datetime import timedelta

from api import records, storage
from api.business_dates import business_day
from api.finance_amounts import money_decimal

FINISHED = ('已完成', '已送出', '已取消')
SUMMARY_FIELDS = ('id', 'orderNumber', 'downstream', 'upstream', 'status', 'orderDate', 'address', 'totalPrice')


def summarize_operations(today, warning_days, local_rows):
    cutoff = today - timedelta(days=max(0, min(warning_days, today.toordinal() - 1)))
    records.ensure_record_storage()
    if storage.DATABASE_URL:
        return _postgres_summary(today, cutoff)
    pending, delayed, incomplete = [], [], []
    completed = created = waiting = sheets = 0
    rows = local_rows()
    for row in rows:
        created += business_day(row.get('createdAt')) == today
        waiting += row.get('status') == '已完成'
        if row.get('status') in ('已完成', '已送出') and business_day(row.get('completedAt')) == today:
            completed += 1
            sheets += money_decimal(row.get('sheetCount'))
        if row.get('status') in FINISHED:
            continue
        pending.append(row)
        order_date = business_day(row.get('orderDate'))
        if order_date is not None and order_date <= cutoff:
            delayed.append(row)
        if not row.get('address') or money_decimal(row.get('totalPrice')) <= 0:
            incomplete.append(row)

    def project(rows):
        return [{key: row.get(key) for key in SUMMARY_FIELDS} for row in rows[:8]]

    return {
        'ok': True, 'total': len(rows),
        'pending': len(pending), 'delayedCount': len(delayed), 'incompleteCount': len(incomplete),
        'createdToday': created, 'waitingDispatch': waiting, 'completedSheets': float(sheets),
        'completedToday': completed, 'waitingRevenue': float(sum(money_decimal(row.get('totalPrice')) for row in pending)),
        'delayed': project(delayed), 'incomplete': project(incomplete),
    }


def _postgres_summary(today, cutoff):
    price = records._numeric_field('totalPrice')
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        cur.execute(f'''
            WITH entries AS MATERIALIZED (
                SELECT record_id, updated_at, data_json,
                       COALESCE(data_json->>'status', '') <> ALL(%s) AS pending,
                       app_business_day(data_json->>'orderDate') <= %s AS overdue,
                       (COALESCE(data_json->>'address', '')='' OR {price} <= 0) AS missing,
                       app_business_day(data_json->>'completedAt')=%s AND data_json->>'status' IN ('已完成','已送出') AS done_today,
                       app_business_day(data_json->>'createdAt')=%s AS created_today,
                       {records._numeric_field('sheetCount')} AS sheets, {price} AS price
                  FROM app_records WHERE entity='orders' AND NOT deleted
            ), totals AS (
                SELECT count(*) AS total, count(*) FILTER (WHERE pending) AS pending,
                       count(*) FILTER (WHERE pending AND overdue) AS delayed,
                       count(*) FILTER (WHERE pending AND missing) AS incomplete,
                       count(*) FILTER (WHERE created_today) AS created,
                       count(*) FILTER (WHERE data_json->>'status'='已完成') AS waiting,
                       coalesce(sum(sheets) FILTER (WHERE done_today), 0) AS sheets,
                       count(*) FILTER (WHERE done_today) AS completed,
                       coalesce(sum(price) FILTER (WHERE pending), 0) AS revenue
                  FROM entries
            )
            SELECT totals.*,
                   ARRAY(SELECT jsonb_build_object('id', record_id)
                         || (SELECT jsonb_object_agg(key, data_json->key) FROM unnest(%s::text[]) AS fields(key))
                         FROM entries WHERE pending AND overdue ORDER BY updated_at DESC, record_id LIMIT 8) AS delayed_list,
                   ARRAY(SELECT jsonb_build_object('id', record_id)
                         || (SELECT jsonb_object_agg(key, data_json->key) FROM unnest(%s::text[]) AS fields(key))
                         FROM entries WHERE pending AND missing ORDER BY updated_at DESC, record_id LIMIT 8) AS incomplete_list
              FROM totals
        ''', (list(FINISHED), cutoff, today, today, list(SUMMARY_FIELDS[1:]), list(SUMMARY_FIELDS[1:])))
        summary = cur.fetchone()
    return {
        'ok': True, 'total': summary['total'], 'pending': summary['pending'], 'delayedCount': summary['delayed'],
        'createdToday': summary['created'], 'waitingDispatch': summary['waiting'], 'completedSheets': float(summary['sheets']),
        'incompleteCount': summary['incomplete'], 'completedToday': summary['completed'],
        'waitingRevenue': float(summary['revenue']), 'delayed': summary['delayed_list'], 'incomplete': summary['incomplete_list'],
    }
