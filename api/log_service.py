"""Audit and notification views share one authoritative filter for pages and exports."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re

from api import records, storage
from api.business_dates import business_day, TAIPEI
from api.errors import ApiError
from api.service import require_entity_access, require_entity_read_access


AUDIT_FIELDS = ('orderNumber', 'field', 'before', 'after', 'changedAt', 'user', 'device')
EVENT_FIELDS = ('at', 'level', 'message', 'user', 'readAt')
ANOMALY_TEXT = re.compile('刪除|異常|修改|空白|錯誤')
NUMBER_PATTERN = r'^[+-]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][+-]?[0-9]{1,2})?$'


def _text(value):
    return '' if value is None else str(value)


def _log_day(value):
    if type(value) in (int, float):
        try:
            return datetime.fromtimestamp(value / 1000, tz=TAIPEI).date().isoformat()
        except (OSError, OverflowError, ValueError):
            return ''
    day = business_day(value)
    return day.isoformat() if day else ''


def _audit_number(value):
    text = _text(value).strip() or '0'
    return Decimal(text) if len(text) <= 64 and re.fullmatch(NUMBER_PATTERN, text) else None


def _anomaly(row):
    before = _audit_number(row.get('before'))
    after = _audit_number(row.get('after'))
    return bool(ANOMALY_TEXT.search(_text(row.get('after')))) or (
        before is not None and after is not None and before > 0 and abs(after - before) >= before * Decimal('0.3'))


def _event_instant(value):
    try:
        if type(value) in (int, float):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).timestamp()
        text = _text(value).strip().replace('/', '-')
        instant = datetime.fromisoformat(text)
        return (instant if instant.tzinfo else instant.replace(tzinfo=TAIPEI)).timestamp()
    except (OverflowError, OSError, ValueError):
        day = business_day(value)
        return datetime.combine(day, datetime.min.time(), TAIPEI).timestamp() if day else float('-inf')


def _matches(entity, row, filters):
    search_fields = ('message', 'user', 'level') if entity == 'events' else AUDIT_FIELDS
    keyword = _text(filters.get('keyword')).strip().lower()
    if keyword and not any(keyword in _text(row.get(key)).lower() for key in search_fields):
        return False
    if filters.get('start') or filters.get('end'):
        day = _log_day(row.get('at' if entity == 'events' else 'changedAt'))
        if not day or filters.get('start') and day < filters['start'] or filters.get('end') and day > filters['end']:
            return False
    if entity == 'events':
        return filters.get('level') in (None, '', 'all', row.get('level'))
    return (not filters.get('field') or row.get('field') == filters['field']) and (
        _text(filters.get('user')).lower() in _text(row.get('user')).lower()) and (
        filters.get('anomaly') != '1' or _anomaly(row))


def _page_info(total, size, requested_page, revision, filters):
    if filters.get('export') == '1' and filters.get('revision') not in (None, '', str(revision)):
        raise ApiError('匯出期間日誌已變更，請重新匯出。', 409, conflict=True)
    pages = max(1, (total + size - 1) // size)
    return {'ok': True, 'total': total, 'pages': pages, 'page': min(requested_page, pages), 'revision': str(revision)}


def _local_page(entity, filters, requested_page, size):
    fields = EVENT_FIELDS if entity == 'events' else AUDIT_FIELDS
    with records.RECORDS_LOCK:
        source = records._load_local().get(entity, {})
    revision = max((int(value['updatedAt']) for value in source.values()), default=0)
    rows = [{**{key: value['data'].get(key) for key in fields}, 'id': rid, '_updatedAt': value['updatedAt']}
            for rid, value in source.items() if not value.get('deleted')]
    if entity == 'events':
        rows.sort(key=lambda row: (-_event_instant(row['at']), row['id']))
    else:
        rows.sort(key=lambda row: (-row['_updatedAt'], row['id']))
    matched = [row for row in rows if _matches(entity, row, filters)]
    result = _page_info(len(matched), size, requested_page, revision, filters)
    offset = (result['page'] - 1) * size
    result['items'] = matched[offset:offset + size]
    if filters.get('export') == '1':
        return result
    if entity == 'events':
        levels = Counter(_text(row.get('level')) for row in rows)
        result['summary'] = {'total': len(rows), 'warning': levels['warning'], 'info': levels['info'],
                             'latestAt': rows[0]['at'] if rows and _event_instant(rows[0]['at']) != float('-inf') else None}
    else:
        counts = Counter(_log_day(row.get('changedAt')) or '未知日期' for row in matched)
        result.update(fields=sorted({_text(row['field']) for row in rows if row.get('field')}),
                      trend=sorted(counts.items())[-10:],
                      anomalies=[row for row in matched if _anomaly(row)][:8])
    return result


def _millis_sql(raw):
    # Older records used JSON numbers for epoch milliseconds; bounds protect
    # to_timestamp from malformed dates while preserving numeric and text inputs.
    return f"CASE WHEN ({raw})::numeric BETWEEN -62135596800000 AND 253402300799999 THEN to_timestamp(({raw})::double precision / 1000) END"


def _day_sql(field):
    raw = f"data_json->>'{field}'"
    return f"""CASE WHEN jsonb_typeof(data_json->'{field}') = 'number'
        THEN ({_millis_sql(raw)} AT TIME ZONE 'Asia/Taipei')::date ELSE app_business_day({raw}) END"""


def _event_time_sql():
    raw = "data_json->>'at'"
    # The common ISO format carries a zone. Undated and unzoned legacy
    # timestamps use the business timezone, matching the date filter.
    return f"""CASE WHEN jsonb_typeof(data_json->'at')='number' THEN {_millis_sql(raw)}
        WHEN {raw} ~* '(Z|[+-][0-9]{{2}}:?[0-9]{{2}})$' THEN app_order_created_time(replace({raw},'/', '-'))
        ELSE COALESCE((app_order_created_time(replace({raw}, '/', '-')) AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Taipei',
                      app_business_day({raw})::timestamp AT TIME ZONE 'Asia/Taipei') END"""


def _anomaly_sql():
    def number(field):
        raw = f"coalesce(nullif(btrim(data_json->>'{field}'), ''), '0')"
        return f"CASE WHEN length({raw}) <= 64 AND {raw} ~ '{NUMBER_PATTERN}' THEN ({raw})::numeric END"
    before, after = number('before'), number('after')
    return f"(data_json->>'after' ~ '{ANOMALY_TEXT.pattern}' OR (({before}) > 0 AND abs(({after}) - ({before})) >= 0.3 * ({before})))"


def _validate_dates(filters):
    for key in ('start', 'end'):
        raw = filters.get(key)
        if raw:
            day = business_day(raw)
            if not day or day.isoformat() != raw:
                raise ApiError('日誌日期無效。', 400)


def _sql_filter(entity, filters):
    clauses, params = ['entity=%s', 'NOT deleted'], [entity]
    keyword = _text(filters.get('keyword')).strip()
    if keyword:
        fields = ('message', 'user', 'level') if entity == 'events' else AUDIT_FIELDS
        clauses.append('(' + ' OR '.join(f"strpos(lower(data_json->>'{key}'), lower(%s)) > 0" for key in fields) + ')')
        params.extend([keyword] * len(fields))
    for name, op in [('start', '>='), ('end', '<=')]:
        if filters.get(name):
            field = 'at' if entity == 'events' else 'changedAt'
            clauses.append(f"({_day_sql(field)}) {op} %s")
            params.append(business_day(filters[name]))
    if entity == 'events' and filters.get('level') not in (None, '', 'all'):
        clauses.append("data_json->>'level'=%s")
        params.append(filters['level'])
    if entity == 'audits':
        if filters.get('field'):
            clauses.append("data_json->>'field'=%s")
            params.append(filters['field'])
        if filters.get('user'):
            clauses.append("strpos(lower(data_json->>'user'), lower(%s)) > 0")
            params.append(filters['user'])
        if filters.get('anomaly') == '1':
            clauses.append(_anomaly_sql())
    return ' AND '.join(clauses), params


def _postgres_page(entity, filters, requested_page, size):
    where, params = _sql_filter(entity, filters)
    fields = EVENT_FIELDS if entity == 'events' else AUDIT_FIELDS
    projection = ', '.join(f"""data_json->'{key}' AS "{key}" """ for key in fields)
    columns = f'record_id AS id, updated_at AS "_updatedAt", {projection}'
    ordering = _event_time_sql() + ' DESC NULLS LAST, record_id' if entity == 'events' else 'updated_at DESC, record_id'
    with storage.get_read_connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        cur.execute('SELECT COALESCE(MAX(updated_at), 0) AS revision FROM app_records WHERE entity=%s', (entity,))
        revision = cur.fetchone()['revision']
        cur.execute(f'SELECT COUNT(*) AS total FROM app_records WHERE {where}', params)
        result = _page_info(cur.fetchone()['total'], size, requested_page, revision, filters)
        cur.execute(f'SELECT {columns} FROM app_records WHERE {where} ORDER BY {ordering} LIMIT %s OFFSET %s',
                    [*params, size, (result['page'] - 1) * size])
        result['items'] = cur.fetchall()
        if filters.get('export') == '1':
            return result
        if entity == 'events':
            cur.execute("""SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE data_json->>'level'='warning') AS warning,
                                  COUNT(*) FILTER (WHERE data_json->>'level'='info') AS info
                           FROM app_records WHERE entity='events' AND NOT deleted""")
            result['summary'] = cur.fetchone()
            cur.execute(f"""SELECT data_json->'at' AS latest FROM app_records
                            WHERE entity='events' AND NOT deleted AND ({_event_time_sql()}) IS NOT NULL
                            ORDER BY {ordering} LIMIT 1""")
            result['summary']['latestAt'] = (cur.fetchone() or {}).get('latest')
        else:
            cur.execute("""SELECT DISTINCT data_json->>'field' AS field FROM app_records
                           WHERE entity='audits' AND NOT deleted AND coalesce(data_json->>'field', '') <> ''
                           ORDER BY field""")
            result['fields'] = [row['field'] for row in cur.fetchall()]
            cur.execute(f"""SELECT COALESCE(({_day_sql('changedAt')})::text, '未知日期') AS day, COUNT(*) AS count
                            FROM app_records WHERE {where} GROUP BY day ORDER BY day DESC LIMIT 10""", params)
            result['trend'] = [(row['day'], row['count']) for row in reversed(cur.fetchall())]
            cur.execute(f"""SELECT {columns} FROM app_records WHERE {where} AND {_anomaly_sql()}
                            ORDER BY {ordering} LIMIT 8""", params)
            result['anomalies'] = cur.fetchall()
        return result


def log_page_payload(token, entity, filters):
    if entity not in ('audits', 'events'):
        raise ApiError('日誌類別無效。', 400)
    require_entity_read_access(token, entity)
    _validate_dates(filters)
    try:
        page = max(1, int(filters.get('page') or 1))
    except (TypeError, ValueError):
        raise ApiError('頁碼無效。', 400) from None
    size = 250 if filters.get('export') == '1' else (40 if entity == 'events' else 100)
    records.ensure_record_storage()
    if storage.DATABASE_URL:
        return _postgres_page(entity, filters, page, size)
    return _local_page(entity, filters, page, size)


def import_audits_payload(token, payload):
    from api.service import require_backup_admin
    account = require_backup_admin(token)
    rows = payload.get('rows') if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise ApiError('CSV 沒有可匯入的稽核紀錄。', 400)
    digest = sha256(json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    now = datetime.now(timezone.utc).isoformat()
    items = []
    for index, cells in enumerate(rows, 1):
        if (not isinstance(cells, list) or len(cells) != len(AUDIT_FIELDS)
                or not all(isinstance(cell, str) for cell in cells)
                or not any(cells[i].strip() for i in (0, 1, 4))):
            raise ApiError(f'CSV 第 {index + 1} 列資料無效，請確認七個欄位及工單、欄位或時間。', 400)
        row = dict(zip(AUDIT_FIELDS, cells))
        row['id'] = f'audit-import-{digest}-{index}'
        # Imported historical claims are not server-generated evidence.
        row['source'] = 'external-import'
        row['importedBy'] = account.get('username') or account.get('id')
        row['importedAt'] = now
        for key, default in [('orderNumber', '(匯入資料)'), ('field', '匯入欄位'), ('changedAt', now),
                             ('user', 'external'), ('device', 'external-import')]:
            row[key] = row[key] or default
        items.append(row)

    records.ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            records.lock_record_entities(cur, ['audits'])
            tick = records.allocate_record_tick(cur)
            cur.execute("""INSERT INTO app_records(entity, record_id, data_json, updated_at, deleted)
                           SELECT 'audits', item->>'id', item, %s::bigint + seq, FALSE
                           FROM jsonb_array_elements(%s) WITH ORDINALITY AS batch(item, seq)
                           ON CONFLICT (entity, record_id) DO NOTHING""", (tick, storage.Jsonb(items)))
            imported = cur.rowcount
    else:
        with records.RECORDS_LOCK:
            source = records._load_local()
            table = source.setdefault('audits', {})
            tick = records.local_record_tick(source)
            imported = 0
            for item in items:
                if item['id'] not in table:
                    imported += 1
                    table[item['id']] = {'data': item, 'updatedAt': tick + imported, 'deleted': False}
            if imported:
                records._write_local(source)
    return {'ok': True, 'imported': imported, 'existing': len(items) - imported}


def mark_events_read_payload(token, filters):
    from api.service import require_entity_write_access
    require_entity_write_access(token, 'events')
    if not isinstance(filters, dict) or any(not isinstance(v, str) for v in filters.values()):
        raise ApiError('通知篩選條件無效。', 400)
    _validate_dates(filters)
    now = datetime.now(timezone.utc).isoformat()
    # Take the same entity lock as LINE and the CRUD APIs before checking which rows
    # still match. Update only readAt, retaining any concurrently saved task details.
    records.ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            records.lock_record_entities(cur, ['events'])
            where, params = _sql_filter('events', filters)
            tick = records.allocate_record_tick(cur)
            cur.execute(f"""WITH targets AS (
                                SELECT record_id, row_number() OVER (ORDER BY record_id) AS seq
                                FROM app_records WHERE {where} AND coalesce(data_json->>'readAt','')=''
                            )
                            UPDATE app_records AS r SET data_json=jsonb_set(data_json, '{{readAt}}', to_jsonb(%s::text)),
                                updated_at=%s::bigint + targets.seq
                            FROM targets WHERE r.entity='events' AND r.record_id=targets.record_id""", [*params, now, tick])
            marked = cur.rowcount
    else:
        with records.RECORDS_LOCK:
            source = records._load_local()
            tick = records.local_record_tick(source)
            marked = 0
            for entry in source.get('events', {}).values():
                row = entry['data']
                if not entry.get('deleted') and not row.get('readAt') and _matches('events', row, filters):
                    marked += 1
                    row['readAt'] = now
                    entry['updatedAt'] = tick + marked
            if marked:
                records._write_local(source)
    return {'ok': True, 'marked': marked}
