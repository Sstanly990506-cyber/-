"""Normalized record storage used by paginated CRUD and incremental sync APIs."""
import json
from contextlib import nullcontext
import logging
import math
import os
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from threading import Lock

from api import backup_archive, line_order_choices, line_push_operations, storage
from api.business_dates import business_day
from api.finance_amounts import nonnegative_number

ENTITY_FIELDS = {
    'customers': 'customers',
    'orders': 'orders',
    'audits': 'audits',
    'receivables': 'receivables',
    'payables': 'payables',
    'priceRules': 'priceRules',
    'inventory': 'inventoryItems',
    'events': 'systemEvents',
    'aiCorrections': 'aiCorrections',
    'lineDestinations': 'lineDestinations',
    'lineTaskHistory': 'lineTaskHistory',
    'financeMovements': 'financeMovements',
}
RECORDS_PATH = storage.DATA_DIR / 'records.json'
RECORDS_LOCK = Lock()
RECORD_STORAGE_INIT_LOCK = Lock()
RECORD_STORAGE_READY = False
logger = logging.getLogger(__name__)


def all_records(entity, query=''):
    rows = {}
    after = None
    while True:
        page = list_records(entity, 1, 500, query, after=after)
        for row in page['items']:
            rows[row['id']] = row
        after = page.get('nextCursor')
        if not after:
            return list(rows.values())


def snapshot_entity(entity):
    return snapshot_entities((entity,))[entity]


def customer_price_rules(customer):
    """Preserve newest-first precedence for exact normalized customer matches."""
    key = customer.strip().lower()
    if not key:
        return []
    if not storage.DATABASE_URL:
        return [row for row in snapshot_entity('priceRules')
                if str(row.get('customer') or '').strip().lower() == key]
    ensure_record_storage()
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT record_id, data_json, updated_at FROM app_records
                       WHERE entity='priceRules' AND NOT deleted
                       AND lower(btrim(data_json->>'customer', %s))=%s
                       ORDER BY updated_at DESC, record_id""", (' \r\n\t\u3000\xa0', key))
        return [{**row['data_json'], 'id':row['record_id'], '_updatedAt':row['updated_at']}
                for row in cur.fetchall()]


def finance_entry_records(number):
    ensure_record_storage()
    if not number:
        return [], []
    normalized = number.lower()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cur.execute("""SELECT record_id, data_json FROM app_records WHERE entity='orders' AND NOT deleted
                AND strpos(lower(btrim(data_json->>'orderNumber')), %s) > 0
                ORDER BY (lower(btrim(data_json->>'orderNumber')) = %s) DESC, updated_at DESC, record_id LIMIT 12""",
                        (normalized, normalized))
            orders = [{**row['data_json'], 'id': row['record_id']} for row in cur.fetchall()]
            exact_ids = [row['id'] for row in orders if str(row.get('orderNumber') or '').strip().lower() == normalized]
            cur.execute("""SELECT record_id, data_json, updated_at FROM app_records WHERE entity='receivables' AND NOT deleted
                AND (data_json->>'orderId'=ANY(%s) OR (COALESCE(data_json->>'orderId', '')=''
                     AND lower(btrim(data_json->>'orderNumber'))=%s))
                ORDER BY (data_json->>'orderId'=ANY(%s)) DESC NULLS LAST, updated_at DESC, record_id LIMIT 2""",
                        (exact_ids, normalized, exact_ids))
            receivables = [{**row['data_json'], 'id': row['record_id'], '_updatedAt': row['updated_at']} for row in cur.fetchall()]
        return orders, receivables

    rows = snapshot_entities(('orders', 'receivables'))
    def order_code(row):
        return str(row.get('orderNumber') or '').strip().lower()
    orders = [row for row in rows['orders'] if normalized in order_code(row)]
    orders.sort(key=lambda row: order_code(row) != normalized)
    orders = orders[:12]
    exact_ids = {row['id'] for row in orders if order_code(row) == normalized}
    receivables = [row for row in rows['receivables'] if row.get('orderId') in exact_ids
                   or (not row.get('orderId') and order_code(row) == normalized)]
    receivables.sort(key=lambda row: row.get('orderId') not in exact_ids)
    return orders, receivables[:2]


def finance_invoice_records(after=None, full=False):
    ensure_record_storage()
    limit = 50
    statuses = ('已完成', '已送出')
    order_fields = ('orderNumber', 'status', 'billingCustomerId', 'billingCustomer', 'upstream', 'downstream', 'orderDate', 'totalPrice')
    customer_fields = ('name', 'taxId', 'address')

    def buyers(orders):
        ids = {str(row['billingCustomerId']) for row in orders if row.get('billingCustomerId')}
        names = {str(row.get('billingCustomer') or row.get('upstream') or '').strip() for row in orders}
        return list(ids), list(names - {''})

    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            query = "SELECT record_id, data_json, updated_at FROM app_records WHERE entity='orders' AND NOT deleted AND data_json->>'status'=ANY(%s)"
            params = [list(statuses)]
            if after:
                query += ' AND (updated_at < %s OR (updated_at = %s AND record_id > %s))'
                params.extend((after[0], *after))
            query += ' ORDER BY updated_at DESC, record_id'
            if not full:
                query += ' LIMIT %s'
                params.append(limit + 1)
            cur.execute(query, params)
            orders = [{**row['data_json'], 'id': row['record_id'], '_updatedAt': row['updated_at']} for row in cur.fetchall()]
            ids, names = buyers(orders)
            cur.execute("""SELECT record_id, data_json FROM app_records WHERE entity='customers' AND NOT deleted
                            AND (record_id=ANY(%s) OR btrim(data_json->>'name')=ANY(%s))""", (ids, names))
            customers = [{**row['data_json'], 'id': row['record_id']} for row in cur.fetchall()]
    else:
        rows = snapshot_entities(('orders', 'customers'))
        orders = [row for row in rows['orders'] if row.get('status') in statuses
                  and (not after or (-row['_updatedAt'], row['id']) > (-after[0], after[1]))]
        if not full:
            orders = orders[:limit + 1]
        ids, names = buyers(orders)
        customers = [row for row in rows['customers'] if row['id'] in ids or str(row.get('name') or '').strip() in names]
    cursor = None
    if not full and len(orders) > limit:
        orders = orders[:limit]
        cursor = [orders[-1]['_updatedAt'], orders[-1]['id']]
    return {
        'ok': True, 'nextCursor': cursor,
        'orders': [{'id': row['id'], **{key: row.get(key) for key in order_fields}} for row in orders],
        'customers': [{'id': row['id'], **{key: row.get(key) for key in customer_fields}} for row in customers],
    }


def finance_overview_rows(start, end, *, reports=False, include_linked=False):
    ensure_record_storage()
    fields = {
        'orders': ('status', 'orderDate', 'orderNumber', 'totalPrice'),
        'receivables': ('date', 'orderNumber', 'orderId', 'amount', 'received'),
        'payables': ('date', 'amount', 'paid'),
    }
    if reports:
        fields['orders'] += ('billingCustomerId', 'billingCustomer', 'upstream', 'downstream', 'actualCost', 'itemName')
        fields['receivables'] += ('customer', 'customerId')
        fields['payables'] += ('vendor', 'item')
    if not storage.DATABASE_URL:
        with RECORDS_LOCK:
            source = _load_local()
        linked_ids, linked_numbers = set(), set()
        if include_linked:
            for entity, field in [('orders', 'orderDate'), ('receivables', 'date')]:
                for rid, record in source.get(entity, {}).items():
                    data = record['data']
                    day = business_day(data.get(field))
                    if not record.get('deleted') and (day is None or start <= day <= end):
                        linked_ids.add(rid if entity == 'orders' else data.get('orderId'))
                        linked_numbers.add(str(data.get('orderNumber') or '').strip().lower())
            linked_ids.discard(None)
            linked_ids.discard('')
            linked_numbers.discard('')
            order_numbers = {rid: str(row['data'].get('orderNumber') or '').strip().lower()
                             for rid, row in source.get('orders', {}).items() if not row.get('deleted')}
            linked_numbers.update(order_numbers[rid] for rid in linked_ids if order_numbers.get(rid))
            linked_ids.update(rid for rid, number in order_numbers.items() if number in linked_numbers)
        result = {}
        for entity, keys in fields.items():
            rows = sorted(source.get(entity, {}).items(), key=lambda item: (-int(item[1].get('updatedAt') or 0), item[0]))
            result[entity] = []
            for rid, value in rows:
                data = value['data']
                if value.get('deleted') or (not reports and not include_linked and entity == 'orders' and data.get('status') not in ('已完成', '已送出')):
                    continue
                day = business_day(data.get('orderDate' if entity == 'orders' else 'date'))
                if entity != 'payables' and day and not start <= day <= end:
                    order_id = rid if entity == 'orders' else data.get('orderId')
                    if order_id not in linked_ids and str(data.get('orderNumber') or '').strip().lower() not in linked_numbers:
                        continue
                result[entity].append({**{key: data.get(key) for key in keys}, 'id': rid, '_updatedAt': int(value.get('updatedAt') or 0)})
        return result

    projections = []
    for keys in fields.values():
        pairs = ', '.join(f"'{key}', data_json->'{key}'" for key in keys)
        projections.append(f'jsonb_build_object({pairs})')
    orders, receivables, payables = projections
    links_cte = ''
    links_filter = ''
    params = [list(fields), reports or include_linked]
    if include_linked:
        links_cte = ''', monthly_links AS MATERIALIZED (
            SELECT CASE entity WHEN 'orders' THEN record_id ELSE data_json->>'orderId' END AS oid,
                   nullif(lower(btrim(data_json->>'orderNumber')), '') AS number
            FROM candidates LEFT JOIN business_days USING (raw_day)
            WHERE entity IN ('orders','receivables') AND COALESCE(day BETWEEN %s::date AND %s::date, TRUE)
        ), linked_numbers AS MATERIALIZED (
            SELECT number FROM monthly_links WHERE number IS NOT NULL
            UNION SELECT nullif(lower(btrim(data_json->>'orderNumber')), '') FROM candidates
                  WHERE entity='orders' AND record_id IN (SELECT oid FROM monthly_links)
        ), linked_ids AS MATERIALIZED (
            SELECT oid FROM monthly_links WHERE oid IS NOT NULL
            UNION SELECT record_id FROM candidates WHERE entity='orders'
                  AND lower(btrim(data_json->>'orderNumber')) IN (SELECT number FROM linked_numbers)
        )'''
        links_filter = ''' OR (CASE entity WHEN 'orders' THEN record_id ELSE nullif(data_json->>'orderId','') END)
                              IN (SELECT oid FROM linked_ids)
                           OR lower(btrim(data_json->>'orderNumber')) IN (SELECT number FROM linked_numbers)'''
        params.extend((start, end))
    params.extend((start, end))
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        cur.execute(f"""
            WITH candidates AS MATERIALIZED (
                SELECT entity, record_id, data_json, updated_at,
                    data_json->>(CASE WHEN entity='orders' THEN 'orderDate' ELSE 'date' END) AS raw_day
                FROM app_records
                WHERE entity=ANY(%s) AND NOT deleted
                    AND (%s OR entity<>'orders' OR data_json->>'status' IN ('已完成', '已送出'))
            ), business_days AS MATERIALIZED (
                SELECT raw_day, app_business_day(raw_day) AS day
                FROM (SELECT DISTINCT raw_day FROM candidates WHERE entity<>'payables' AND raw_day IS NOT NULL) AS dates
            )
            {links_cte}
            SELECT entity, record_id, updated_at, CASE entity
                WHEN 'orders' THEN {orders} WHEN 'receivables' THEN {receivables} ELSE {payables} END AS values
            FROM candidates LEFT JOIN business_days USING (raw_day)
            WHERE entity='payables' OR COALESCE(day BETWEEN %s::date AND %s::date, TRUE) {links_filter}
            ORDER BY updated_at DESC, record_id
        """, params)
        result = {entity: [] for entity in fields}
        for row in cur.fetchall():
            result[row['entity']].append({**row['values'], 'id': row['record_id'], '_updatedAt': row['updated_at']})
    return result


def snapshot_entities(entities, *, with_cursor=False):
    ensure_record_storage()
    result = {entity: [] for entity in entities}
    if not storage.DATABASE_URL:
        with RECORDS_LOCK:
            source = _load_local()
        for entity in result:
            rows = [(rid, row) for rid, row in source.get(entity, {}).items() if not row.get('deleted')]
            rows.sort(key=lambda item: (-int(item[1].get('updatedAt') or 0), item[0]))
            result[entity] = [{**row['data'], 'id': rid, '_updatedAt': int(row.get('updatedAt') or 0)} for rid, row in rows]
        cursor = max((int(row.get('updatedAt') or 0) for rows in source.values() for row in rows.values()), default=0)
        return (result, cursor) if with_cursor else result
    with storage.get_read_connection() as conn, conn.transaction(), conn.cursor() as cur:
        cursor = None
        if with_cursor:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            cur.execute('SELECT COALESCE(MAX(updated_at), 0) AS tick FROM app_records')
            cursor = cur.fetchone()['tick']
        cur.execute('''SELECT entity, record_id, data_json, updated_at FROM app_records
                       WHERE entity=ANY(%s) AND NOT deleted ORDER BY entity, updated_at DESC, record_id''',
                    (list(result),))
        for row in cur.fetchall():
            result[row['entity']].append({**row['data_json'], 'id': row['record_id'], '_updatedAt': row['updated_at']})
    return (result, cursor) if with_cursor else result


def _now():
    return int(time.time() * 1000)


def _record_id(entity, row, index=0):
    return str(row.get('id') or row.get('orderNumber') or f'{entity}-{index}')


def ensure_record_storage():
    global RECORD_STORAGE_READY
    if RECORD_STORAGE_READY:
        return
    with RECORD_STORAGE_INIT_LOCK:
        if RECORD_STORAGE_READY:
            return
        if storage.DATABASE_URL:
            try:
                with storage.get_read_connection() as conn, conn.cursor() as cur:
                    cur.execute('SELECT COALESCE(MAX(version), 0) AS version FROM app_record_schema_versions')
                    version = cur.fetchone()['version']
            except storage.PsycopgError as exc:
                if getattr(exc, 'sqlstate', None) != '42P01':  # Fresh database, no version table yet.
                    raise
                version = 0
            if version < RECORD_SCHEMA_VERSION:
                if os.environ.get('APP_REQUIRE_RECORD_SCHEMA') == '1':
                    raise RuntimeError('營運資料庫版本未更新，請先執行 python -m api.migrate。')
                storage.ensure_storage()
                migrate_record_schema()
        else:
            storage.ensure_storage()
            _migrate_local_once()
        RECORD_STORAGE_READY = True


RECORD_SCHEMA_VERSION = 11


def _record_schema_version(cur):
    cur.execute("SELECT to_regclass('app_record_schema_versions') AS present")
    if not cur.fetchone()['present']:
        return 0
    cur.execute('SELECT COALESCE(MAX(version), 0) AS version FROM app_record_schema_versions')
    return cur.fetchone()['version']


def migrate_record_schema():
    with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
        version = _record_schema_version(cur)
        if version >= RECORD_SCHEMA_VERSION:
            return
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('sanqing.record-schema'))")
        version = _record_schema_version(cur)
        if version >= RECORD_SCHEMA_VERSION:
            return
        cur.execute("""CREATE TABLE IF NOT EXISTS app_recognition_jobs (
            job_hash TEXT PRIMARY KEY, owner_id TEXT NOT NULL, expires_at BIGINT NOT NULL)""")
        cur.execute('''CREATE TABLE IF NOT EXISTS app_line_receipts (
            event_hash TEXT PRIMARY KEY, owner TEXT NOT NULL, expires_at BIGINT NOT NULL)''')
        cur.execute('CREATE INDEX IF NOT EXISTS app_line_receipts_expiry ON app_line_receipts(expires_at)')
        cur.execute('''CREATE TABLE IF NOT EXISTS app_auth_attempts (
            scope TEXT PRIMARY KEY, attempts INTEGER NOT NULL, retry_at BIGINT NOT NULL, expires_at BIGINT NOT NULL)''')
        cur.execute('CREATE INDEX IF NOT EXISTS app_auth_attempts_expiry ON app_auth_attempts(expires_at)')
        if version in (8, 9, 10):
            cur.execute('INSERT INTO app_record_schema_versions (version) VALUES (%s)', (RECORD_SCHEMA_VERSION,))
            return
        cur.execute('''CREATE TABLE IF NOT EXISTS app_order_history (
            order_id TEXT NOT NULL, version BIGINT NOT NULL, snapshot JSONB NOT NULL, archived BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY(order_id,version))''')
        if version in (6, 7):
            line_push_operations.ensure_table(cur)
            cur.execute('INSERT INTO app_record_schema_versions (version) VALUES (%s)', (RECORD_SCHEMA_VERSION,))
            return
        cur.execute('''CREATE TABLE IF NOT EXISTS app_records (
            entity TEXT NOT NULL, record_id TEXT NOT NULL, data_json JSONB NOT NULL,
            updated_at BIGINT NOT NULL, deleted BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (entity, record_id))''')
        backup_archive.ensure_table(cur)
        line_order_choices.ensure_table(cur)
        line_push_operations.ensure_table(cur)
        cur.execute("""CREATE OR REPLACE FUNCTION app_order_created_time(raw text)
            RETURNS timestamptz LANGUAGE plpgsql STABLE STRICT SET timezone='UTC' AS $$
            BEGIN
                IF raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}([ T].*)?$' THEN RETURN NULL; END IF;
                RETURN raw::timestamptz;
            EXCEPTION WHEN data_exception THEN RETURN NULL;
            END $$""")
        cur.execute(r"""CREATE OR REPLACE FUNCTION app_business_day(raw text)
            RETURNS date LANGUAGE plpgsql STABLE STRICT SET timezone='UTC' AS $$
            DECLARE parts text[];
            BEGIN
                raw := btrim(raw);
                IF raw ~* '(Z|[+-][0-9]{2}:?[0-9]{2})$' THEN
                    RETURN (raw::timestamptz AT TIME ZONE 'Asia/Taipei')::date;
                END IF;
                parts := regexp_match(raw, '^([0-9]{4})[-/]([0-9]{1,2})[-/]([0-9]{1,2})([ T]|$)');
                IF parts IS NULL THEN RETURN NULL; END IF;
                RETURN make_date(parts[1]::int, parts[2]::int, parts[3]::int);
            EXCEPTION WHEN data_exception THEN RETURN NULL;
            END $$""")
        cur.execute('CREATE INDEX IF NOT EXISTS app_records_entity_updated_idx ON app_records(entity, updated_at)')
        cur.execute('CREATE INDEX IF NOT EXISTS app_records_entity_deleted_idx ON app_records(entity, deleted)')
        cur.execute('''CREATE INDEX IF NOT EXISTS app_records_line_destination_idx
            ON app_records ((COALESCE(NULLIF(data_json->>'destinationId', ''), record_id)))
            WHERE entity='lineDestinations' AND NOT deleted''')
        cur.execute('''CREATE INDEX IF NOT EXISTS app_records_line_customer_idx
            ON app_records ((lower(btrim(data_json->>'billingCustomer', E' \\t\\n\\r'))))
            WHERE entity='orders' AND NOT deleted''')
        cur.execute('''CREATE INDEX IF NOT EXISTS app_records_customer_name_idx
            ON app_records ((lower(btrim(data_json->>'name'))))
            WHERE entity='customers' AND NOT deleted''')
        cur.execute('CREATE INDEX IF NOT EXISTS app_records_sync_tick_idx ON app_records(updated_at)')
        cur.execute("""CREATE INDEX IF NOT EXISTS app_records_billing_customer_id_idx
            ON app_records ((data_json->>'billingCustomerId'))
            WHERE entity='orders' AND NOT deleted""")
        cur.execute("""CREATE INDEX IF NOT EXISTS app_records_line_task_history_idx
            ON app_records ((data_json->>'taskId'), updated_at DESC)
            WHERE entity='lineTaskHistory' AND NOT deleted""")
        cur.execute("""CREATE INDEX IF NOT EXISTS app_records_auto_receivable_order_idx
            ON app_records ((data_json->>'orderId'))
            WHERE entity='receivables' AND NOT deleted AND data_json->>'source'='auto-order'""")
        cur.execute("""CREATE INDEX IF NOT EXISTS app_records_legacy_receivable_number_idx
            ON app_records ((btrim(data_json->>'orderNumber')))
            WHERE entity='receivables' AND NOT deleted AND data_json->>'source'='auto-order'
              AND COALESCE(data_json->>'orderId', '')=''""")
        cur.execute("""CREATE INDEX IF NOT EXISTS app_records_visible_order_number_idx
            ON app_records ((btrim(data_json->>'orderNumber')))
            WHERE entity='orders' AND NOT deleted""")
        _migrate_postgres_once(cur)
        cur.execute('CREATE TABLE IF NOT EXISTS app_record_schema_versions (version INTEGER PRIMARY KEY)')
        cur.execute('INSERT INTO app_record_schema_versions (version) VALUES (%s)', (RECORD_SCHEMA_VERSION,))


def _migrate_postgres_once(cur):
    cur.execute('SELECT EXISTS (SELECT 1 FROM app_records) AS present')
    if cur.fetchone()['present']:
        return
    cur.execute('SELECT state_json FROM app_state WHERE id=1')
    state = cur.fetchone()
    legacy = (state or {}).get('state_json') or {}
    tick = _now()
    rows = [(entity, _record_id(entity, row, index), storage.Jsonb(row), tick)
            for entity, field in ENTITY_FIELDS.items()
            for index, row in enumerate(legacy.get(field) or [])]
    if rows:
        cur.executemany('''INSERT INTO app_records (entity, record_id, data_json, updated_at, deleted)
            VALUES (%s, %s, %s, %s, FALSE) ON CONFLICT DO NOTHING''', rows)


def _load_local():
    if not RECORDS_PATH.exists():
        return {}
    try:
        value = json.loads(RECORDS_PATH.read_text(encoding='utf-8-sig'))
        if not isinstance(value, dict):
            raise ValueError('資料格式錯誤')
        return value
    except (OSError, UnicodeError, ValueError) as err:
        raise RuntimeError('本機資料檔無法讀取，已停止操作以保留原始檔案。') from err


def _write_local(value):
    storage.DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = RECORDS_PATH.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    temp.replace(RECORDS_PATH)


def _migrate_local_once():
    with RECORDS_LOCK:
        if RECORDS_PATH.exists():
            return
        legacy = storage.read_state()
        tick = _now()
        records = {}
        for entity, field in ENTITY_FIELDS.items():
            records[entity] = {}
            for index, row in enumerate(legacy.get(field) or []):
                record_id = _record_id(entity, row, index)
                records[entity][record_id] = {'data': row, 'updatedAt': tick, 'deleted': False}
        _write_local(records)


def _numeric_field(field):
    value = f"data_json->>'{field}'"
    return f"(CASE WHEN length({value}) <= 48 AND {value} ~ '^[+-]?[0-9]+([.][0-9]+)?([eE][+-]?[0-9]{{1,2}})?$' THEN ({value})::numeric ELSE 0 END)"


def _finite_number(value):
    try:
        result = float(value or 0)
    except (ValueError, TypeError, OverflowError):
        return 0
    return result if math.isfinite(result) else 0


def _inventory_cursor(after, sort):
    try:
        raw, record_id = after
        if not record_id or len(str(raw)) > 2048:
            raise ValueError
        cursor_sort, value = json.loads(raw)
        if cursor_sort != sort or not isinstance(value, str):
            raise ValueError
        if sort != 'material-asc':
            value = Decimal(value)
            if not value.is_finite() or abs(value.adjusted()) > 180:
                raise ValueError
        return value, record_id
    except (ValueError, TypeError, InvalidOperation):
        raise ValueError('分頁位置無效。') from None


def list_records(entity, page=1, page_size=100, query='', *, for_dispatch=False, order_status='',
                 task_status='', inventory_sort='', after=None, task_id='', inventory_snapshot=False, customer_role='', exact_name=False, billing_id='',
                 audit_record_id='', audit_entity='', movement_record_id='', movement_entity=''):
    ensure_record_storage()
    if entity not in ENTITY_FIELDS or (inventory_snapshot and entity != 'inventory') or ((audit_record_id or audit_entity) and entity != 'audits') or ((movement_record_id or movement_entity) and entity != 'financeMovements'):
        raise ValueError('unsupported entity')
    page = max(1, int(page or 1)); page_size = max(1, min(500, int(page_size or 100)))
    # The offset is a PostgreSQL bigint and must be representable in both modes.
    if (page - 1) * page_size > 2**63 - 1:
        raise ValueError('頁碼超出範圍。')
    query = str(query or '').strip().lower()
    if exact_name:
        if entity != 'customers' or not query or customer_role:
            raise ValueError('請提供完整公司名稱。')
        query = ''.join(query.split())
    if customer_role:
        if entity != 'customers' or customer_role not in ('上游', '下游'):
            raise ValueError('請選擇上游或下游客戶。')
        query = ''.join(query.split())
    stock = _numeric_field('stock')
    safety = _numeric_field('safetyStock')
    inventory_sort = inventory_sort if entity == 'inventory' else ''
    rank_sql = {
        'material-asc': "COALESCE(NULLIF(data_json->>'material',''), data_json->>'name', '')",
        'stock-asc': stock,
        'stock-desc': f'-{stock}',
        'safety-asc': f'({stock} - {safety})',
        'low-stock': f'({stock} - {safety})',
    }.get(inventory_sort)
    if after is not None and rank_sql:
        after = _inventory_cursor(after, inventory_sort)
    elif after is not None:
        tick, record_id = after
        after = int(tick), record_id
        if not 0 <= after[0] <= 9223372036854775807 or not record_id:
            raise ValueError('分頁位置無效。')
    search_fields = {
        'orders': ('orderNumber', 'itemName', 'orderDate', 'billingCustomer', 'upstream',
                   'downstream', 'address', 'status', 'updatedAt'),
        'inventory': ('material', 'name', 'category', 'note'),
        'customers': ('name', 'aliases', 'role', 'taxId', 'phone', 'fax', 'address', 'contact'),
        'audits': ('action', 'entity', 'recordId', 'orderNumber', 'field', 'before', 'after', 'user', 'changedAt', 'detail'),
        'events': ('kind', 'type', 'title', 'message', 'orderNumber', 'customerName', 'user', 'taskStatus', 'level', 'status', 'at'),
        'receivables': ('customer', 'orderNumber', 'date', 'dueDate', 'note'),
        'payables': ('vendor', 'item', 'date', 'dueDate', 'note'),
        'priceRules': ('customer', 'glossType', 'pricingMode', 'machineType', 'note'),
        'aiCorrections': ('orderNumber', 'field', 'note', 'status', 'createdAt'),
        'lineDestinations': ('label', 'customerName', 'type', 'accessMode'),
        'lineTaskHistory': ('taskId', 'action', 'handledBy', 'createdAt'),
        'financeMovements': ('recordId','recordEntity','action','party','orderNumber','recordedAt'),
    }[entity]
    if for_dispatch:
        search_fields = ('orderNumber', 'upstream', 'downstream', 'address', 'status')
    terms = query.split() if entity == 'orders' else [query]
    if len(terms) > 10:
        raise ValueError('搜尋最多使用十個關鍵字。')
    status_field = "COALESCE(NULLIF(btrim(data_json->>'status'), ''), '未完成')"
    if entity != 'orders':
        order_status = ''
    summary = None
    last_rank = None
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn:
            with conn.cursor() as cur:
                params = [entity]
                where = 'entity = %s AND deleted = FALSE'
                if movement_record_id:
                    where += " AND data_json->>'recordId'=%s"
                    params.append(movement_record_id)
                if movement_entity:
                    where += " AND data_json->>'recordEntity'=%s"
                    params.append(movement_entity)
                if audit_record_id:
                    where += " AND data_json->>'recordId'=%s"
                    params.append(audit_record_id)
                if audit_entity:
                    where += " AND data_json->>'entity'=%s"
                    params.append(audit_entity)
                if billing_id:
                    where += " AND data_json->>'billingCustomerId'=%s"
                    params.append(billing_id)
                if for_dispatch:
                    where += " AND COALESCE(NULLIF(btrim(data_json->>'status'), ''), '未完成') IN ('未完成', '已完成')"
                if order_status:
                    where += f' AND {status_field} = %s'
                    params.append(order_status)
                if entity == 'events' and task_status:
                    where += " AND data_json->>'kind'='line_task' AND data_json->>'taskStatus'=%s"
                    params.append(task_status)
                if entity == 'lineTaskHistory' and task_id:
                    where += " AND data_json->>'taskId'=%s"
                    params.append(task_id)
                if inventory_sort == 'low-stock':
                    where += f' AND {stock} <= {safety}'
                if exact_name:
                    where += " AND lower(regexp_replace(data_json->>'name', '[[:space:]]+', '', 'g')) = %s"
                    params.append(query)
                elif customer_role:
                    where += """ AND COALESCE(data_json->'active', 'true'::jsonb) <> 'false'::jsonb
                        AND COALESCE(data_json->>'role','') IN (%s,'兩者','客人','')
                        AND regexp_replace(COALESCE(data_json->>'name',''), '[[:space:]]+', '', 'g') <> ''"""
                    params.append(customer_role)
                    if query:
                        where += " AND (strpos(lower(regexp_replace(data_json->>'name', '[[:space:]]+', '', 'g')), %s) > 0 OR strpos(lower(regexp_replace(data_json->>'aliases', '[[:space:]]+', '', 'g')), %s) > 0)"
                        params.extend([query, query])
                elif query:
                    for term in terms:
                        where += ' AND EXISTS (SELECT 1 FROM unnest(%s::text[]) AS fields(field) WHERE strpos(lower(data_json->>field), %s) > 0)'
                        params.extend((list(search_fields), term))
                ordering = rank_sql or 'updated_at DESC'
                if inventory_snapshot:
                    cur.execute(f'''SELECT record_id, data_json, updated_at FROM app_records WHERE {where}
                                    ORDER BY {ordering}, record_id''', params)
                    return {'ok': True, 'items': [dict(row['data_json']) | {'id': row['record_id'],
                             '_updatedAt': int(row['updated_at'])} for row in cur.fetchall()]}
                if inventory_sort:
                    cur.execute(f"""SELECT COALESCE(NULLIF(data_json->>'unit', ''), 'kg') AS unit,
                        count(*) AS count, count(*) FILTER (WHERE {stock} <= {safety}) AS low,
                        sum({stock}) AS stock
                        FROM app_records WHERE {where} GROUP BY 1 ORDER BY 1""", params)
                    units = cur.fetchall()
                    total = sum(row['count'] for row in units)
                    summary = {'low': sum(row['low'] for row in units),
                               'units': [[row['unit'], float(row['stock'])] for row in units]}
                else:
                    cur.execute(f'SELECT COUNT(*) AS count FROM app_records WHERE {where}', params)
                    total = int((cur.fetchone() or {}).get('count') or 0)
                if after is not None and rank_sql:
                    where += f' AND ({rank_sql}, record_id) > (%s, %s)'
                    params.extend(after)
                elif after is not None:
                    where += ' AND (updated_at < %s OR (updated_at = %s AND record_id > %s))'
                    params.extend((after[0], *after))
                offset = (page - 1) * page_size if after is None else 0
                cursor_column = f', {rank_sql} AS cursor_rank' if rank_sql else ''
                cur.execute(f'''SELECT record_id, data_json, updated_at {cursor_column} FROM app_records WHERE {where}
                    ORDER BY {ordering}, record_id LIMIT %s OFFSET %s''', [*params, page_size + 1, offset])
                rows = cur.fetchall() or []
                if rank_sql and len(rows) > page_size:
                    last_rank = rows[page_size - 1]['cursor_rank']
        items = [dict(row['data_json']) | {'id': row['record_id'], '_updatedAt': int(row['updated_at'])} for row in rows]
    else:
        with RECORDS_LOCK:
            source = _load_local().get(entity, {})
        def matches(row):
            data = row.get('data') or {}
            if movement_record_id and data.get('recordId') != movement_record_id:
                return False
            if movement_entity and data.get('recordEntity') != movement_entity:
                return False
            if audit_record_id and data.get('recordId') != audit_record_id:
                return False
            if audit_entity and data.get('entity') != audit_entity:
                return False
            if billing_id and data.get('billingCustomerId') != billing_id:
                return False
            if inventory_sort == 'low-stock' and _finite_number(data.get('stock')) > _finite_number(data.get('safetyStock')):
                return False
            if entity == 'events' and task_status and (data.get('kind') != 'line_task' or data.get('taskStatus') != task_status):
                return False
            if entity == 'lineTaskHistory' and task_id and data.get('taskId') != task_id:
                return False
            if order_status and (str(data.get('status') or '').strip() or '未完成') != order_status:
                return False
            if exact_name:
                return ''.join(str(data.get('name') or '').lower().split()) == query
            if customer_role:
                name = ''.join(str(data.get('name') or '').lower().split())
                return (data.get('active') is not False and bool(name)
                        and (query in name or query in ''.join(str(data.get('aliases') or '').lower().split()))
                        and (data.get('role') or '') in (customer_role, '兩者', '客人', ''))
            if not query:
                return True
            return all(any(term in str(data.get(key) or '').lower() for key in search_fields) for term in terms)
        rows = [(rid, value) for rid, value in source.items() if not value.get('deleted') and matches(value)]
        if for_dispatch:
            rows = [(rid, value) for rid, value in rows
                    if (str(value['data'].get('status') or '').strip() or '未完成') in {'未完成', '已完成'}]
        rows.sort(key=lambda item: (-int(item[1].get('updatedAt') or 0), item[0]))
        if inventory_sort:
            totals = {}
            low = 0
            def order_key(item):
                rid, value = item
                data = value.get('data') or {}
                count, safety_count = _finite_number(data.get('stock')), _finite_number(data.get('safetyStock'))
                if inventory_sort == 'material-asc':
                    return (str(data.get('material') or data.get('name') or ''), rid)
                if inventory_sort in ('stock-asc', 'stock-desc', 'safety-asc', 'low-stock'):
                    rank = {'stock-asc': count, 'stock-desc': -count, 'safety-asc': count - safety_count, 'low-stock': count - safety_count}
                    return (rank[inventory_sort], rid)
                return (-int(value.get('updatedAt') or 0), rid)
            for _, value in rows:
                data = value.get('data') or {}
                unit = str(data.get('unit') or 'kg')
                count = _finite_number(data.get('stock'))
                totals[unit] = totals.get(unit, 0) + count
                low += count <= _finite_number(data.get('safetyStock'))
            summary = {'low': low, 'units': sorted(totals.items())}
            rows.sort(key=order_key)
        total = len(rows)
        if after is not None and rank_sql:
            boundary = after if inventory_sort == 'material-asc' else (float(after[0]), after[1])
            rows = [item for item in rows if order_key(item) > boundary]
        elif after is not None:
            rows = [item for item in rows if (-int(item[1].get('updatedAt') or 0), item[0]) > (-after[0], after[1])]
        offset = (page - 1) * page_size if after is None else 0
        if not inventory_snapshot:
            rows = rows[offset:offset + page_size + 1]
        if rank_sql and len(rows) > page_size:
            last_rank = order_key(rows[page_size - 1])[0]
        items = [dict(value.get('data') or {}) | {'id': rid, '_updatedAt': int(value.get('updatedAt') or 0)} for rid, value in rows]
        if inventory_snapshot:
            return {'ok': True, 'items': items}
    next_cursor = None
    if len(items) > page_size:
        boundary = items[page_size - 1]
        value = json.dumps((inventory_sort, str(last_rank)), ensure_ascii=False) if rank_sql else boundary['_updatedAt']
        next_cursor = [value, boundary['id']]
    return {'ok': True, 'entity': entity, 'items': items[:page_size], 'page': page, 'pageSize': page_size,
            'total': total, 'pages': (total + page_size - 1) // page_size,
            'nextCursor': next_cursor,
            **({'summary': summary} if summary is not None else {})}


def count_records_by_entity(entities=None):
    ensure_record_storage()
    selected = [entity for entity in (entities or ENTITY_FIELDS.keys()) if entity in ENTITY_FIELDS]
    started = time.perf_counter()
    counts = {}
    timings = {}
    source_timings = {}
    if storage.DATABASE_URL:
        counts = dict.fromkeys(selected, 0)
        with storage.get_read_connection() as conn:
            source_timings['connectionMs'] = round((time.perf_counter() - started) * 1000, 3)
            with conn.cursor() as cur:
                begin = time.perf_counter()
                cur.execute('''SELECT entity, COUNT(*) AS count FROM app_records
                    WHERE entity=ANY(%s) AND NOT deleted GROUP BY entity''', (selected,))
                counts.update((row['entity'], int(row['count'])) for row in cur.fetchall())
                source_timings['groupedQueryMs'] = round((time.perf_counter() - begin) * 1000, 3)
    else:
        with RECORDS_LOCK:
            records = _load_local()
        source_timings['loadMs'] = round((time.perf_counter() - started) * 1000, 3)
        for entity in selected:
            begin = time.perf_counter()
            counts[entity] = sum(1 for row in records.get(entity, {}).values() if not row.get('deleted'))
            timings[entity] = round((time.perf_counter() - begin) * 1000, 3)
    return counts, round((time.perf_counter() - started) * 1000, 3), timings, source_timings


def first_pages_for_entities(entities, page_size=100):
    ensure_record_storage()
    selected = [entity for entity in entities if entity in ENTITY_FIELDS]
    page_size = max(1, min(500, int(page_size or 100)))
    grouped = {entity: [] for entity in selected}
    totals = {}
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            cur.execute('''WITH totals AS (
                    SELECT entity, count(*) AS total FROM app_records
                    WHERE entity=ANY(%s) AND NOT deleted GROUP BY entity
                )
                SELECT totals.entity, totals.total, page.*
                FROM totals CROSS JOIN LATERAL (
                    SELECT record_id, data_json, updated_at FROM app_records
                    WHERE entity=totals.entity AND NOT deleted
                    ORDER BY updated_at DESC, record_id LIMIT %s
                ) AS page
                ORDER BY totals.entity, page.updated_at DESC, page.record_id''', (selected, page_size))
            for row in cur.fetchall():
                entity = row['entity']
                totals[entity] = row['total']
                grouped[entity].append({**row['data_json'], 'id': row['record_id'], '_updatedAt': row['updated_at']})
    else:
        with RECORDS_LOCK:
            source = _load_local()
        for entity in selected:
            rows = [(rid, value) for rid, value in source.get(entity, {}).items() if not value.get('deleted')]
            rows.sort(key=lambda item: (-int(item[1].get('updatedAt') or 0), item[0]))
            totals[entity] = len(rows)
            grouped[entity] = [{**value['data'], 'id': rid, '_updatedAt': int(value.get('updatedAt') or 0)}
                               for rid, value in rows[:page_size]]
    pages = {}
    for entity in selected:
        items = grouped[entity]
        total = totals.get(entity, 0)
        cursor = [items[-1]['_updatedAt'], items[-1]['id']] if total > page_size else None
        pages[entity] = {'ok': True, 'entity': entity, 'items': items, 'page': 1, 'pageSize': page_size,
                         'total': total, 'pages': (total + page_size - 1) // page_size, 'nextCursor': cursor}
    return pages


def dashboard_counts(entities, today):
    """Count the complete dataset independently of any list page or search."""
    ensure_record_storage()
    selected = [entity for entity in entities if entity in ENTITY_FIELDS]
    def number(field):
        value = f"data_json->>'{field}'"
        return f"(CASE WHEN {value} ~ '^[+-]?[0-9]+([.][0-9]+)?([eE][+-]?[0-9]+)?$' THEN ({value})::numeric ELSE 0 END)"
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(f'''SELECT entity, COUNT(*) AS total,
                    COUNT(*) FILTER (WHERE entity='orders' AND COALESCE(data_json->>'status','未完成') NOT IN ('已完成','已送出','已取消')) AS pending,
                    COUNT(*) FILTER (WHERE entity='orders' AND COALESCE(btrim(data_json->>'orderNumber'),'')='') AS missing,
                    COUNT(*) FILTER (WHERE entity='orders' AND btrim(data_json->>'orderNumber')<>'')
                      - COUNT(DISTINCT NULLIF(lower(btrim(data_json->>'orderNumber')), ''))
                        FILTER (WHERE entity='orders') AS duplicates,
                    COUNT(*) FILTER (WHERE entity='orders' AND app_business_day(data_json->>'orderDate')=%s::date) AS today,
                    COUNT(*) FILTER (WHERE entity='inventory' AND {number('stock')} <= {number('safetyStock')}) AS low,
                    COUNT(*) FILTER (WHERE entity='receivables' AND {number('amount')} > {number('received')}) AS unpaid_receivable,
                    COUNT(*) FILTER (WHERE entity='payables' AND {number('amount')} > {number('paid')}) AS unpaid_payable
                    FROM app_records WHERE deleted=FALSE AND entity = ANY(%s) GROUP BY entity''', (today, selected))
                return {row['entity']: {key: int(value) for key, value in row.items() if key != 'entity'} for row in cur.fetchall()}
    with RECORDS_LOCK:
        source = _load_local()
    result = {}
    def numeric(value):
        try:return float(value or 0)
        except (TypeError, ValueError):return 0
    for entity in selected:
        rows = [row['data'] for row in source.get(entity, {}).values() if not row.get('deleted')]
        numbers = [str(row.get('orderNumber') or '').strip().lower() for row in rows] if entity == 'orders' else []
        present = [n for n in numbers if n]
        result[entity] = {
            'missing': len(numbers) - len(present),
            'duplicates': len(present) - len(set(present)),
            'total': len(rows),
            'pending': sum(row.get('status', '未完成') not in {'已完成','已送出','已取消'} for row in rows),
            'today': sum(str(business_day(row.get('orderDate'))) == today for row in rows),
            'low': sum(numeric(row.get('stock')) <= numeric(row.get('safetyStock')) for row in rows),
            'unpaid_receivable': sum(numeric(row.get('amount')) > numeric(row.get('received')) for row in rows),
            'unpaid_payable': sum(numeric(row.get('amount')) > numeric(row.get('paid')) for row in rows),
        }
    return result


def load_line_destination(destination_id):
    if not destination_id:
        return None
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            cur.execute('''SELECT record_id, data_json, updated_at FROM app_records
                WHERE entity='lineDestinations' AND NOT deleted
                  AND COALESCE(NULLIF(data_json->>'destinationId', ''), record_id) = %s
                ORDER BY (data_json->'active' IS DISTINCT FROM 'false'::jsonb) DESC,
                         updated_at DESC, record_id LIMIT 1''', (destination_id,))
            row = cur.fetchone()
            return {**row['data_json'], 'id': row['record_id'], '_updatedAt': int(row['updated_at'])} if row else None
    with RECORDS_LOCK:
        rows = _load_local().get('lineDestinations', {})
    matches = [(rid, row) for rid, row in rows.items() if not row.get('deleted')
               and (row['data'].get('destinationId') or rid) == destination_id]
    if not matches:
        return None
    rid, row = min(matches, key=lambda pair: (pair[1]['data'].get('active') is False, -int(pair[1]['updatedAt']), pair[0]))
    return {**row['data'], 'id': rid, '_updatedAt': int(row['updatedAt'])}


def load_line_reply_context(destination_id, order_code=''):
    """Read the chat scope and an authorized standalone order lookup together."""
    if not destination_id:
        return None, None, []
    started = time.perf_counter()
    ensure_record_storage()
    ready = time.perf_counter()
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        acquired = time.perf_counter()
        cur.execute("""WITH destination AS (
            SELECT record_id, data_json, updated_at
            FROM app_records WHERE entity='lineDestinations' AND NOT deleted
              AND COALESCE(NULLIF(data_json->>'destinationId', ''), record_id) = %s
            ORDER BY (data_json->'active' IS DISTINCT FROM 'false'::jsonb) DESC,
                     updated_at DESC, record_id LIMIT 1
        )
        SELECT destination.*, customer.data_json AS customer,
            ARRAY(SELECT orders.data_json FROM app_records AS orders
                WHERE code.value <> '' AND orders.entity='orders' AND NOT orders.deleted
                  AND destination.data_json->'active' IS DISTINCT FROM 'false'::jsonb
                  AND lower(btrim(destination.data_json->>'accessMode')) = 'internal'
                  AND strpos(lower(btrim(orders.data_json->>'orderNumber')), code.value) > 0
                ORDER BY (lower(btrim(orders.data_json->>'orderNumber')) = code.value) DESC,
                         orders.updated_at DESC, orders.record_id LIMIT 5) AS order_matches
        FROM destination CROSS JOIN (SELECT lower(%s) AS value) AS code
        LEFT JOIN app_records AS customer ON customer.entity='customers' AND NOT customer.deleted
            AND customer.record_id = btrim(destination.data_json->>'customerId')
        """, (destination_id, order_code))
        row = cur.fetchone()
        queried = time.perf_counter()
    logger.info('LINE storage schema_ms=%.1f checkout_ms=%.1f query_ms=%.1f release_ms=%.1f',
                (ready - started) * 1000, (acquired - ready) * 1000,
                (queried - acquired) * 1000, (time.perf_counter() - queried) * 1000)
    if not row:
        return None, None, []
    destination = {**row['data_json'], 'id': row['record_id'], '_updatedAt': int(row['updated_at'])}
    return destination, row['customer'], row['order_matches']


def load_line_internal_order_codes(code):
    ensure_record_storage()
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT record_id, data_json FROM app_records
            WHERE entity='orders' AND NOT deleted
              AND strpos(lower(btrim(data_json->>'orderNumber')), lower(%s)) > 0
            ORDER BY (lower(btrim(data_json->>'orderNumber')) = lower(%s)) DESC,
                     updated_at DESC, record_id LIMIT 5""", (code, code))
        return [{**row['data_json'], 'id': row['record_id']} for row in cur.fetchall()]


def line_customer_matches(row, customer, customer_id=''):
    if customer_id:
        return row.get('billingCustomerId') == customer_id and bool(str(row.get('billingCustomer') or '').strip())
    return (not row.get('billingCustomerId')
            and str(row.get('billingCustomer') or '').strip().casefold() == str(customer or '').strip().casefold())


def _line_customer_filter(customer, customer_id):
    if customer_id:
        return "data_json->>'billingCustomerId' = %s AND btrim(data_json->>'billingCustomer') <> ''", customer_id
    return ("COALESCE(data_json->>'billingCustomerId', '')='' AND "
            "lower(btrim(data_json->>'billingCustomer', E' \\t\\n\\r')) = lower(%s)"), customer.strip()


def load_line_customer_orders(customer, order_number='', *, item_key='', numeric_key='', customer_id=''):
    """Read the customer-visible fields for one company in a single query."""
    customer_key = str(customer or '').strip().casefold()
    if not customer_key:
        return []
    order_key = ''.join(str(order_number or '').split()).casefold()
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            scope, value = _line_customer_filter(customer, customer_id)
            sql = f'''SELECT record_id AS id, data_json->>'billingCustomer' AS "billingCustomer",
                       data_json->>'billingCustomerId' AS "billingCustomerId",
                       data_json->>'orderNumber' AS "orderNumber", data_json->>'itemName' AS "itemName",
                       data_json->>'status' AS status, data_json->>'createdAt' AS "createdAt"
                FROM app_records WHERE entity='orders' AND NOT deleted
                  AND {scope}'''
            params = (value,)
            if order_key:
                sql += " AND lower(regexp_replace(data_json->>'orderNumber', '[[:space:]]+', '', 'g')) = %s"
                params += (order_key,)
            if item_key:
                sql += " AND strpos(lower(regexp_replace(normalize(coalesce(data_json->>'itemName', ''), NFKC), '[[:space:]]+', '', 'g')), %s) > 0"
                params += (item_key,)
            if numeric_key:
                sql += """ AND (
                    lower(regexp_replace(normalize(coalesce(data_json->>'orderNumber', ''), NFKC), '[[:space:]]+', '', 'g')) = %s
                    OR lower(regexp_replace(normalize(coalesce(data_json->>'itemName', ''), NFKC), '[[:space:]]+', '', 'g')) = %s)"""
                params += (numeric_key, numeric_key)
            cur.execute(sql, params)
            rows = cur.fetchall()
    else:
        with RECORDS_LOCK:
            orders = _load_local().get('orders', {})
        fields = ('billingCustomer', 'billingCustomerId', 'orderNumber', 'itemName', 'status', 'createdAt')
        rows = [{**{field: row['data'].get(field) for field in fields}, 'id': rid}
                for rid, row in orders.items() if not row.get('deleted')
                and line_customer_matches(row['data'], customer, customer_id)
                and (not order_key or ''.join(str(row['data'].get('orderNumber') or '').split()).casefold() == order_key)]
    # Match the application’s company rules even if the database rounds some
    # Unicode differences together. No other company’s row can leave this function.
    return [row for row in rows
            if line_customer_matches(row, customer, customer_id)
            and (not order_key or ''.join(str(row.get('orderNumber') or '').split()).casefold() == order_key)]


def line_customer_search(customer, *, customer_id, item_key='', numeric_key='', statuses=None, page=1):
    """Return up to nine matches for one page within a customer-ID-bound scope.

    The ninth row lets the caller tell the customer that additional matches
    exist without transferring every matching order to the application server.
    Legacy name-only bindings continue to use the existing matching path.
    """
    if not storage.DATABASE_URL or not str(customer or '').strip() or not customer_id:
        raise ValueError('LINE search requires a database and a bound customer ID')
    if bool(item_key) == bool(numeric_key):
        raise ValueError('LINE search requires one item or numeric keyword')
    if not isinstance(page, int) or isinstance(page, bool) or not 1 <= page <= 100000:
        raise ValueError('LINE search page is invalid')
    ensure_record_storage()
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        scope, value = _line_customer_filter(customer, customer_id)
        name = "lower(regexp_replace(normalize(coalesce(data_json->>'itemName', ''), NFKC), '[[:space:]]+', '', 'g'))"
        number = "lower(regexp_replace(normalize(coalesce(data_json->>'orderNumber', ''), NFKC), '[[:space:]]+', '', 'g'))"
        if item_key:
            keyword_clause = f'strpos({name}, %s) > 0'
            params = [value, item_key]
        else:
            keyword_clause = f'({number} = %s OR {name} = %s)'
            params = [value, numeric_key, numeric_key]
        status_clause = ''
        if statuses is not None:
            status_clause = " AND btrim(coalesce(data_json->>'status', '')) = ANY(%s)"
            params.append(sorted(statuses))
        cur.execute(f'''SELECT record_id AS id, data_json->>'billingCustomer' AS "billingCustomer",
                   data_json->>'billingCustomerId' AS "billingCustomerId",
                   data_json->>'orderNumber' AS "orderNumber", data_json->>'itemName' AS "itemName",
                   data_json->>'status' AS status, data_json->>'createdAt' AS "createdAt"
            FROM app_records WHERE entity='orders' AND NOT deleted
              AND {scope} AND {keyword_clause} {status_clause}
            ORDER BY app_order_created_time(data_json->>'createdAt') DESC NULLS LAST,
                     data_json->>'orderNumber' COLLATE "C" DESC, record_id
            LIMIT 9 OFFSET %s''', [*params, (page - 1) * 8])
        rows = cur.fetchall()
    return [row for row in rows if line_customer_matches(row, customer, customer_id)]


def line_order_page(customer, statuses, page, size, *, customer_id=''):
    """Fetch one status page and its totals in a single database snapshot."""
    ensure_record_storage()
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        scope, value = _line_customer_filter(customer, customer_id)
        cur.execute(f"""WITH eligible AS MATERIALIZED (
            SELECT record_id AS id, data_json->>'billingCustomer' AS "billingCustomer",
                   data_json->>'billingCustomerId' AS "billingCustomerId",
                   data_json->>'orderNumber' AS "orderNumber", data_json->>'itemName' AS "itemName",
                   data_json->>'status' AS status, app_order_created_time(data_json->>'createdAt') AS created
              FROM app_records WHERE entity='orders' AND NOT deleted
               AND {scope}
               AND btrim(coalesce(data_json->>'status','')) = ANY(%s)
            ), totals AS (SELECT count(*) AS total, count(*) > count(created) AS legacy FROM eligible)
            SELECT page.*, totals.* FROM totals CROSS JOIN LATERAL (
                SELECT * FROM eligible ORDER BY created DESC NULLS LAST, "orderNumber" COLLATE "C" DESC, id
                LIMIT %s OFFSET (least(%s, greatest(0, (totals.total - 1) / %s)) * %s)
            ) AS page""", (value, sorted(statuses), size, min(page - 1, 2147483647), size, size))
        rows = cur.fetchall()
    return rows, rows[0]['total'] if rows else 0, rows[0]['legacy'] if rows else False


def customer_candidates_by_name(names, *, include_inactive=False):
    names = {str(name).strip().lower() for name in names if name}
    if not names:
        return {}
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            cur.execute("""SELECT lower(btrim(data_json->>'name')) AS name, record_id AS id,
                    data_json->'active' IS DISTINCT FROM 'false'::jsonb AS active, updated_at AS version
                FROM app_records WHERE entity='customers' AND NOT deleted
                  AND (%s OR data_json->'active' IS DISTINCT FROM 'false'::jsonb)
                  AND lower(btrim(data_json->>'name')) = ANY(%s)""", (include_inactive, sorted(names)))
            candidates = cur.fetchall()
    else:
        with RECORDS_LOCK:
            rows = _load_local().get('customers', {})
        candidates = [{'name': str(row['data'].get('name') or '').strip().lower(), 'id': rid,
                       'active': row['data'].get('active') is not False, 'version': row['updatedAt']}
                      for rid, row in rows.items() if not row.get('deleted') and (include_inactive or row['data'].get('active') is not False)]
    matched = {}
    for row in candidates:
        if row['name'] in names:
            matched.setdefault(row['name'], []).append(row)
    return matched


def customer_ids_by_name(names, *, include_inactive=False):
    matched = customer_candidates_by_name(names, include_inactive=include_inactive)
    return {name: rows[0]['id'] for name, rows in matched.items() if len(rows) == 1}


def _statement_orders(customer, month, statuses, customer_id, *, cur=None, local=None):
    if cur is not None:
        cur.execute("""
            SELECT record_id, data_json FROM app_records
            WHERE entity = 'orders' AND NOT deleted
              AND ((%s <> '' AND data_json->>'billingCustomerId' = %s)
                OR (coalesce(data_json->>'billingCustomerId', '') = '' AND
                    lower(btrim(coalesce(nullif(data_json->>'billingCustomer', ''), data_json->>'upstream'))) = lower(%s)))
              AND to_char(app_business_day(data_json->>'orderDate'), 'YYYY-MM') = %s
              AND data_json->>'status' = ANY(%s)
        """, (customer_id, customer_id, customer, month, statuses))
        return [{**row['data_json'], 'id': row['record_id']} for row in cur.fetchall()]
    return [{**row['data'], 'id': rid} for rid, row in local.get('orders', {}).items()
            if not row.get('deleted')
            and (row['data']['billingCustomerId'] == customer_id if row['data'].get('billingCustomerId') else
                 str(row['data'].get('billingCustomer') or row['data'].get('upstream') or '').strip().lower() == customer.lower())
            and str(business_day(row['data'].get('orderDate')))[:7] == month
            and row['data'].get('status') in statuses]


def list_statement_orders(customer, month, statuses, customer_id=''):
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            return _statement_orders(customer, month, statuses, customer_id, cur=cur)
    with RECORDS_LOCK:
        local = _load_local()
    return _statement_orders(customer, month, statuses, customer_id, local=local)


def statement_records(customer_id, month, statuses):
    """Read the customer, potential namesakes and invoice lines at the same instant."""
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cur.execute("""SELECT c.record_id, c.data_json FROM app_records c JOIN app_records selected
                ON lower(btrim(c.data_json->>'name'))=lower(btrim(selected.data_json->>'name'))
                WHERE selected.entity='customers' AND selected.record_id=%s AND NOT selected.deleted
                  AND c.entity='customers' AND NOT c.deleted
                ORDER BY (c.record_id = selected.record_id) DESC LIMIT 2""", (customer_id,))
            matches = [{**r['data_json'], 'id': r['record_id']} for r in cur.fetchall()]
            if len(matches) != 1:
                return matches, []
            return matches, _statement_orders(matches[0]['name'].strip(), month, statuses, customer_id, cur=cur)
    with RECORDS_LOCK:
        local = _load_local()
    table = local.get('customers', {})
    selected = table.get(customer_id)
    if not selected or selected.get('deleted'):
        return [], []
    name = str(selected['data'].get('name') or '').strip()
    matches = [{**row['data'], 'id': rid} for rid, row in table.items()
               if not row.get('deleted') and str(row['data'].get('name') or '').strip().lower() == name.lower()]
    return matches, _statement_orders(name, month, statuses, customer_id, local=local) if len(matches) == 1 else []


def get_records_by_ids(entity, ids):
    if not ids:
        return []
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            cur.execute('SELECT record_id, data_json, updated_at FROM app_records WHERE entity=%s AND record_id=ANY(%s) AND NOT deleted', (entity, list(ids)))
            return [{**row['data_json'], 'id': row['record_id'], '_updatedAt': int(row['updated_at'])}
                    for row in cur.fetchall()]
    with RECORDS_LOCK:
        table = _load_local().get(entity, {})
    return [{**row['data'], 'id': rid, '_updatedAt': int(row['updatedAt'])}
            for rid in ids if (row := table.get(rid)) and not row.get('deleted')]


def related_receivables(order_ids, order_numbers):
    ensure_record_storage()
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT record_id, data_json, updated_at FROM app_records
            WHERE entity='receivables' AND NOT deleted
              AND (data_json->>'orderId'=ANY(%s)
                OR (COALESCE(data_json->>'orderId', '')='' AND lower(btrim(data_json->>'orderNumber'))=ANY(%s)))
            ORDER BY updated_at DESC, record_id""", (list(order_ids), sorted({n.strip().lower() for n in order_numbers if n.strip()})))
        return [{**row['data_json'], 'id': row['record_id'], '_updatedAt': row['updated_at']} for row in cur.fetchall()]


def orders_by_number(order_numbers):
    ensure_record_storage()
    with storage.get_read_connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT record_id, data_json->>'orderNumber' AS number
            FROM app_records WHERE entity='orders' AND NOT deleted
                AND lower(btrim(data_json->>'orderNumber'))=ANY(%s)""", (sorted({n.strip().lower() for n in order_numbers if n.strip()}),))
        return [{'id': row['record_id'], 'orderNumber': row['number']} for row in cur.fetchall()]


def get_record(entity, record_id):
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT data_json, updated_at FROM app_records WHERE entity=%s AND record_id=%s AND deleted=FALSE', (entity, record_id))
                row = cur.fetchone()
                return {**row['data_json'], 'id': record_id, '_updatedAt': row['updated_at']} if row else None
    with RECORDS_LOCK:
        row = _load_local().get(entity, {}).get(record_id)
        return {**row['data'], 'id': record_id, '_updatedAt': row['updatedAt']} if row and not row.get('deleted') else None


class RecordConflict(ValueError):
    """The caller's snapshot is no longer current."""


class DuplicateOrderNumber(RecordConflict):
    """A different order already uses this visible order number."""


def lock_record_entities(cur, entities, read_only=()):
    # Coordinate with older instances during a rollout while allowing new
    # writers for unrelated entities to prepare changes concurrently.
    cur.execute('LOCK TABLE app_records IN ROW EXCLUSIVE MODE')
    for entity in sorted(set(entities)):
        if entity in read_only:
            cur.execute("SELECT pg_advisory_xact_lock_shared(hashtext('sanqing.record.entity'), hashtext(%s))", (entity,))
        else:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('sanqing.record.entity'), hashtext(%s))", (entity,))


def allocate_record_tick(cur):
    # The cursor lock lasts through commit, so a later committed version
    # cannot cause the sync feed to skip an earlier, uncommitted write.
    # Pipeline distinct statements so MAX sees the preceding lock holder's commit.
    with cur.connection.pipeline():
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('sanqing.record.cursor'))")
        cur.execute('SELECT COALESCE(MAX(updated_at), 0) AS latest FROM app_records')
    return max(_now(), cur.fetchone()['latest'] + 1)


def local_record_tick(records):
    return max([_now(), *(int(row.get('updatedAt') or 0) + 1
                          for rows in records.values() for row in rows.values())])


def deleted_orders(record_id=None, before=None):
    """Return only recoverable, recent order tombstones in stable pages."""
    ensure_record_storage()
    cutoff = _now() - 30 * 86400000
    if storage.DATABASE_URL:
        sql = """SELECT record_id, data_json, updated_at FROM app_records
                 WHERE entity='orders' AND deleted AND data_json->>'_recycledAt'=updated_at::text AND updated_at >= %s"""
        params = [cutoff]
        if record_id:
            sql += ' AND record_id=%s'
            params.append(record_id)
        if before:
            sql += ' AND (updated_at,record_id)<(%s,%s)'
            params.extend(before)
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            cur.execute(sql + ' ORDER BY updated_at DESC, record_id DESC LIMIT 51', params)
            return [dict(row['data_json'], id=row['record_id'], deletedAt=row['updated_at']) for row in cur.fetchall()]
    with RECORDS_LOCK:
        rows = [dict(row['data'], id=rid, deletedAt=row['updatedAt'])
                for rid, row in _load_local().get('orders', {}).items()
                if row.get('deleted') and row['data'].get('_recycledAt') == row['updatedAt'] and row['updatedAt'] >= cutoff and (not record_id or rid == record_id)
                and (not before or (row['updatedAt'],rid) < before)]
    return sorted(rows, key=lambda row:(row['deletedAt'],row['id']), reverse=True)[:51]


def write_record_batch(writes, deletes=(), expected_versions=None, unique_orders=False,
                       unique_inventory=False, auto_order_prefix=None, unique_receivable_links=False,
                       deleting_order_link=None, restore_order=None, strict_receivable_links=False):
    """Commit related writes together, checking versions and order uniqueness."""
    ensure_record_storage()
    prepared = []
    for entity, record_id, data in writes:
        if entity not in ENTITY_FIELDS or not record_id or not isinstance(data, dict):
            raise ValueError('invalid record')
        prepared.append((entity, record_id, {**data, 'id': record_id}))
    deletes = tuple(deletes)
    customer_writes = {rid: data for entity, rid, data in prepared if entity == 'customers'}
    receipt_writes = {rid: row for entity, rid, row in prepared
                      if entity == 'receivables' and unique_receivable_links}
    def receipt_link(row):
        return (row.get('orderId') or '', str(row.get('orderNumber') or '').strip().lower())
    expected_versions = expected_versions or {}
    tick = _now()
    assigned_number = None

    def assign_number(numbers):
        nonlocal assigned_number
        occupied = {str(number or '').strip().lower() for number in numbers}
        prefix = auto_order_prefix.lower()
        previous = (number.removeprefix(prefix).lstrip('0') for number in occupied
                    if number.startswith(prefix))
        greatest = max((int(suffix) for suffix in previous
                        if suffix.isascii() and suffix.isdigit() and len(suffix) <= 12), default=0)
        suffix = greatest + 1
        while f'{prefix}{suffix:03d}' in occupied:
            suffix += 1
        assigned_number = f'{auto_order_prefix}{suffix:03d}'
        for entity, _, row in prepared:
            if entity in ('orders', 'receivables'):
                row['orderNumber'] = assigned_number

    def validate(current):
        nonlocal tick
        if restore_order:
            rid, deleted_at = restore_order
            old = current.get(('orders', rid)) or {}
            if not old.get('deleted') or old.get('updatedAt') != deleted_at or deleted_at < _now() - 30 * 86400000:
                raise RecordConflict('已刪除工單已變更或逾期，請重新查詢。')
        # A delayed replay may arrive after a successful insert AND a deletion.
        # Never let a version-zero replay resurrect that ID.
        for entity, rid, data in prepared:
            if data.get('_saveOperation') and current.get((entity, rid), {}).get('deleted'):
                raise RecordConflict('資料已刪除，請先核對清單。')
        for key, expected in expected_versions.items():
            row = current.get(key)
            actual = int(row['updatedAt']) if row and not row.get('deleted') else 0
            if actual != expected:
                raise RecordConflict('資料已由其他人更新；你的修改已保留，請核對最新資料後再儲存。')
            tick = max(tick, actual + 1)
        if deleting_order_link:
            oid, number = deleting_order_link
            for (entity, rid), entry in current.items():
                if entity != 'receivables' or entry.get('deleted') or (entity, rid) in expected_versions:
                    continue
                linked_oid, linked_number = receipt_link(entry['data'])
                if linked_oid == oid or (not linked_oid and number and number == linked_number):
                    raise RecordConflict('工單已有新的應收紀錄，請先核對帳款再刪除。')
        active_receipts = {rid: row['data'] for (entity, rid), row in current.items()
                           if entity == 'receivables' and not row.get('deleted')} if receipt_writes else {}
        for rid, receipt in receipt_writes.items():
            old = current.get(('receivables', rid)) or {}
            old_data = old.get('data', {}) if not old.get('deleted') else {}
            oid, number = receipt_link(receipt)
            old_oid, old_number = receipt_link(old_data)
            if not strict_receivable_links and old_data and ((oid and oid == old_oid) or (oid, number) == (old_oid, old_number)):
                continue
            resolving = bool(oid and not old_oid and old_number and old_number == number)
            if strict_receivable_links and not oid and number and sum(
                    1 for (kind,_),entry in current.items() if kind=='orders' and not entry.get('deleted')
                    and str(entry['data'].get('orderNumber') or '').strip().lower()==number)>1:
                raise RecordConflict('有多張同工號工單，請先核對款項關聯。')
            for other_id, other in active_receipts.items():
                if other_id == rid:
                    continue
                other_oid, other_number = receipt_link(other)
                if ((oid and oid == other_oid) or (number and number == other_number
                        and (not oid or (not other_oid and not resolving)))):
                    raise RecordConflict('這張工單已有應收紀錄，請重新核對款項。')
            active_receipts[rid] = receipt
        if unique_orders:
            batch_numbers = {}
            for entity, record_id, data in prepared:
                if entity == 'orders' and (current.get((entity, record_id)) or {}).get('deleted') and not (restore_order and restore_order[0] == record_id):
                    raise RecordConflict('這張工單已刪除，請保留草稿並核對工單。')
                number = str(data.get('orderNumber') or '').strip()
                if entity != 'orders' or not number:
                    continue
                existing = current.get((entity, record_id))
                if existing and str(existing['data'].get('orderNumber') or '').strip() == number:
                    # An unrelated edit to a legacy namesake creates no new collision.
                    continue
                key = number.lower()
                if batch_numbers.setdefault(key, record_id) != record_id or any(
                       e == 'orders' and rid != record_id and not row.get('deleted')
                       and str(row['data'].get('orderNumber') or '').strip().lower() == key
                       for (e, rid), row in current.items()):
                    raise DuplicateOrderNumber(f'工單編號已存在：{number}，請使用其他編號。')

        if customer_writes:
            names = {}
            taxes = {}
            for (entity, rid), entry in current.items():
                if entity == 'customers' and not entry.get('deleted') and rid not in customer_writes:
                    row = entry['data']
                    names[str(row.get('name') or '').strip().casefold()] = rid
                    taxes[str(row.get('taxId') or '').strip()] = rid
            for rid, row in customer_writes.items():
                name = str(row.get('name') or '').strip().casefold()
                tax = str(row.get('taxId') or '').strip()
                if (name and name in names) or (tax and tax in taxes):
                    raise RecordConflict('客戶名稱或統編已存在，請先核對客戶主檔。')
                names[name] = taxes[tax] = rid

        if unique_inventory:
            for entity, record_id, data in prepared:
                if entity != 'inventory':
                    continue
                material = str(data.get('material') or data.get('name') or '').strip()
                if any(key[0] == 'inventory' and key[1] != record_id and not row.get('deleted')
                       and str(row['data'].get('material') or row['data'].get('name') or '').strip() == material
                       for key, row in current.items()):
                    raise RecordConflict(f'庫存品項「{material}」已存在或有重複，請先核對清單。')

    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    entities = {entity for entity, _, _ in prepared}
                    entities.update(entity for entity, _ in deletes)
                    if deleting_order_link:
                        entities.add('receivables')
                    # Guards without writes need a stable version, but can share
                    # their lock with other readers until this transaction ends.
                    guarded = {entity for entity, _ in expected_versions} - entities
                    if strict_receivable_links and receipt_writes:
                        guarded.update({'orders'} - entities)
                    # Queue locks and version checks in order on one connection. Separate
                    # statements preserve the post-lock READ COMMITTED snapshot.
                    current = {}
                    with conn.pipeline() if unique_orders or customer_writes or unique_inventory else nullcontext():
                        lock_record_entities(cur, entities | guarded, guarded)
                        if expected_versions:
                            kinds, ids = zip(*expected_versions)
                            cur.execute("""SELECT r.entity, r.record_id, r.data_json, r.updated_at, r.deleted
                                FROM app_records r JOIN unnest(%s::text[], %s::text[]) AS wanted(entity, record_id)
                                USING (entity, record_id)""", (list(kinds), list(ids)))
                    if expected_versions:
                        for row in cur.fetchall():
                            current[(row['entity'], row['record_id'])] = {
                                'data': row['data_json'], 'updatedAt': row['updated_at'], 'deleted': row['deleted']}
                    if auto_order_prefix:
                        cur.execute("SELECT data_json->>'orderNumber' AS number FROM app_records WHERE entity='orders' AND lower(btrim(data_json->>'orderNumber')) LIKE %s",
                                    (auto_order_prefix.lower() + '%',))
                        assign_number(row['number'] for row in cur.fetchall())
                    if customer_writes:
                        cur.execute("SELECT record_id, jsonb_build_object('name',data_json->>'name','taxId',data_json->>'taxId') AS data_json FROM app_records WHERE entity='customers' AND NOT deleted")
                        for row in cur.fetchall():
                            current[('customers', row['record_id'])] = {**current.get(('customers', row['record_id']), {}), 'data': row['data_json']}
                    if unique_orders:
                        for entity, record_id, data in prepared:
                            if entity != 'orders' or not data.get('orderNumber'):
                                continue
                            cur.execute("SELECT record_id, data_json, updated_at FROM app_records WHERE entity='orders' AND NOT deleted AND lower(btrim(data_json->>'orderNumber'))=%s", (str(data['orderNumber']).strip().lower(),))
                            for row in cur.fetchall():
                                current[('orders', row['record_id'])] = {'data': row['data_json'], 'updatedAt': row['updated_at'], 'deleted': False}
                    if receipt_writes or deleting_order_link:
                        links = [receipt_link(row) for row in receipt_writes.values()]
                        if deleting_order_link:
                            links.append(deleting_order_link)
                        cur.execute("""SELECT record_id, data_json, updated_at FROM app_records
                            WHERE entity='receivables' AND NOT deleted AND (data_json->>'orderId'=ANY(%s)
                            OR lower(btrim(data_json->>'orderNumber'))=ANY(%s))""",
                                    ([oid for oid, _ in links if oid], [number for _, number in links if number]))
                        for row in cur.fetchall():
                            current[('receivables', row['record_id'])] = {
                                'data': row['data_json'], 'updatedAt': row['updated_at'], 'deleted': False}
                    if strict_receivable_links and receipt_writes:
                        numbers = [number for oid,number in map(receipt_link,receipt_writes.values()) if number and not oid]
                        if numbers:
                            cur.execute("SELECT record_id,data_json,updated_at FROM app_records WHERE entity='orders' AND NOT deleted AND lower(btrim(data_json->>'orderNumber'))=ANY(%s)", (numbers,))
                            for row in cur.fetchall():
                                current[('orders',row['record_id'])] = {'data':row['data_json'],'updatedAt':row['updated_at'],'deleted':False}
                    if unique_inventory:
                        materials = [str(data.get('material') or data.get('name') or '').strip() for entity, _, data in prepared if entity == 'inventory']
                        cur.execute("SELECT record_id, data_json, updated_at FROM app_records WHERE entity='inventory' AND deleted=FALSE AND COALESCE(NULLIF(btrim(data_json->>'material'), ''), btrim(data_json->>'name'))=ANY(%s)", (materials,))
                        for row in cur.fetchall():
                            current[('inventory', row['record_id'])] = {'data': row['data_json'], 'updatedAt': row['updated_at'], 'deleted': False}
                    validate(current)
                    tick = allocate_record_tick(cur)
                    edited = [rid for entity, rid, _ in prepared if entity == 'orders'
                              and expected_versions.get((entity, rid)) != 0]
                    if edited:
                        cur.execute("""INSERT INTO app_order_history(order_id,version,snapshot)
                            SELECT record_id, updated_at, data_json FROM app_records
                            WHERE entity='orders' AND NOT deleted AND record_id=ANY(%s)
                            ON CONFLICT DO NOTHING""", (edited,))
                    versions = []
                    for entity, record_id, data in prepared:
                        if (unique_inventory or customer_writes) and len(prepared) > 1:
                            tick += 1
                        versions.append((entity, record_id, storage.Jsonb(data), tick))
                    if versions or deletes:
                        from api.realtime import notify
                        notify(cur)
                    if versions:
                        cur.executemany("""INSERT INTO app_records(entity,record_id,data_json,updated_at,deleted)
                            VALUES (%s,%s,%s,%s,FALSE) ON CONFLICT(entity,record_id) DO UPDATE
                            SET data_json=EXCLUDED.data_json,updated_at=EXCLUDED.updated_at,deleted=FALSE""", versions)
                    if deletes:
                        cur.executemany("""UPDATE app_records SET deleted=TRUE,updated_at=%s,
                            data_json=CASE WHEN entity='orders' AND NOT deleted
                                THEN jsonb_set(data_json,'{_recycledAt}',to_jsonb(%s::bigint))
                                ELSE data_json END WHERE entity=%s AND record_id=%s""",
                                        ((tick, tick, entity, record_id) for entity, record_id in deletes))
    else:
        with RECORDS_LOCK:
            records = _load_local()
            tick = local_record_tick(records)
            if auto_order_prefix:
                assign_number(entry['data'].get('orderNumber') for entry in records.get('orders', {}).values())
            validate({(entity, rid): row for entity, rows in records.items() for rid, row in rows.items()})
            for entity, record_id, data in prepared:
                if (unique_inventory or customer_writes) and len(prepared) > 1:
                    tick += 1
                old = records.setdefault(entity, {}).get(record_id, {})
                saved = {'data':data,'updatedAt':tick,'deleted':False}
                if entity == 'orders':
                    history = saved['history'] = old.get('history', [])
                    if old and not old.get('deleted'):
                        history.append([old['updatedAt'], old['data']])
                records[entity][record_id] = saved
            for entity, record_id in deletes:
                row=records.setdefault(entity,{}).setdefault(record_id,{'data':{}})
                if entity == 'orders' and not row.get('deleted'):
                    row['data']['_recycledAt'] = tick
                row.update({'updatedAt':tick,'deleted':True})
            _write_local(records)
            from api.realtime import notify
            notify()
    return {'ok': True, 'updatedAt': tick, **({'orderNumber': assigned_number} if assigned_number else {})}


def _move_order_changes(rows, record_id, target_id, after):
    by_id = {row['id']:row for row in rows}
    if record_id == target_id or record_id not in by_id or target_id not in by_id:
        raise RecordConflict('要移動或對照的工單已不存在，請更新列表後再試。')
    def rank(row, fallback):
        value = row.get('sortOrder')
        return value if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else fallback
    ordered = [row for _,row in sorted(enumerate(rows),key=lambda pair:(rank(pair[1],pair[0]),pair[0]))]
    moved = by_id[record_id]
    ordered.remove(moved)
    index = next(i for i,row in enumerate(ordered) if row['id']==target_id) + int(after)
    ordered.insert(index,moved)
    ranks = [row.get('sortOrder') for row in rows]
    valid = all(isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) for value in ranks)
    if valid and len(set(ranks)) == len(ranks):
        left = ordered[index-1]['sortOrder'] if index else None
        right = ordered[index+1]['sortOrder'] if index+1<len(ordered) else None
        value = _rank_between(left, right)
        if value is not None:
            return [{**moved,'sortOrder':value}]
    # Normalize legacy/missing ranks or exhausted fractional gaps atomically.
    return [{**row,'sortOrder':i} for i,row in enumerate(ordered) if row.get('sortOrder')!=i or row['id']==record_id]


def _rank_between(left, right):
    value = right - 1 if left is None else left + 1 if right is None else left / 2 + right / 2
    if math.isfinite(value) and (left is None or value > left) and (right is None or value < right):
        return value


def _move_order_postgres(cur, record_id, target_id, after):
    if record_id == target_id:
        raise RecordConflict('要移動或對照的工單已不存在，請更新列表後再試。')
    orders = "entity='orders' AND NOT deleted"
    cur.execute(f"SELECT record_id, data_json FROM app_records WHERE {orders} AND record_id=ANY(%s)",
                ([record_id, target_id],))
    pair = {row['record_id']: {**row['data_json'], 'id': row['record_id']} for row in cur.fetchall()}
    if record_id not in pair or target_id not in pair:
        raise RecordConflict('要移動或對照的工單已不存在，請更新列表後再試。')
    # Compare only ranks in the normal path. Legacy values and ties use the
    # existing deterministic full reorder to repair the list.
    rank = "(CASE WHEN jsonb_typeof(data_json->'sortOrder') = 'number' THEN (data_json->>'sortOrder')::numeric END)"
    cur.execute(f"SELECT count(*) = count(DISTINCT {rank}) AS ranked FROM app_records WHERE {orders}")
    if cur.fetchone()['ranked']:
        target_rank = pair[target_id]['sortOrder']
        operator, aggregate = ('>', 'min') if after else ('<', 'max')
        cur.execute(f"SELECT {aggregate}({rank}) AS neighbor FROM app_records "
                    f"WHERE {orders} AND record_id<>%s AND {rank} {operator} %s",
                    (record_id, target_rank))
        neighbor = cur.fetchone()['neighbor']
        neighbor = float(neighbor) if neighbor is not None else None
        bounds = (target_rank, neighbor) if after else (neighbor, target_rank)
        if all(value is None or math.isfinite(value) for value in bounds):
            value = _rank_between(*bounds)
            if value is not None:
                return [{**pair[record_id], 'sortOrder': value}]
    cur.execute(f"SELECT record_id, data_json FROM app_records WHERE {orders} ORDER BY updated_at DESC, record_id")
    rows = [{**row['data_json'], 'id': row['record_id']} for row in cur.fetchall()]
    return _move_order_changes(rows, record_id, target_id, after)


def move_order_record(record_id, target_id, after=False):
    """Apply a relative move to the latest list under the same lock as edits.

    No stale client copy of a business field is ever written by this operation.
    """
    ensure_record_storage()
    tick = _now()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    lock_record_entities(cur, ('orders',))
                    changed = _move_order_postgres(cur, record_id, target_id, after)
                    tick = allocate_record_tick(cur)
                    for row in changed:
                        cur.execute("UPDATE app_records SET data_json=%s,updated_at=%s WHERE entity='orders' AND record_id=%s",(storage.Jsonb(row),tick,row['id']))
    else:
        with RECORDS_LOCK:
            records=_load_local()
            tick = local_record_tick(records)
            rows=[{**row['data'],'id':rid} for rid,row in sorted(records.get('orders',{}).items(),key=lambda pair:(-int(pair[1].get('updatedAt') or 0),pair[0])) if not row.get('deleted')]
            changed=_move_order_changes(rows,record_id,target_id,after)
            for row in changed:records['orders'][row['id']]={'data':row,'updatedAt':tick,'deleted':False}
            _write_local(records)
    return {'ok':True,'orders':[{**row,'_updatedAt':tick} for row in changed]}


def upsert_record(entity, record_id, data):
    ensure_record_storage()
    if entity not in ENTITY_FIELDS or not isinstance(data, dict):
        raise ValueError('invalid record')
    record_id = str(record_id or data.get('id') or '').strip()
    if not record_id:
        raise ValueError('missing record id')
    tick = _now(); payload = dict(data); payload['id'] = record_id
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                lock_record_entities(cur, (entity,))
                tick = allocate_record_tick(cur)
                cur.execute('''INSERT INTO app_records(entity, record_id, data_json, updated_at, deleted)
                    VALUES (%s, %s, %s, %s, FALSE) ON CONFLICT(entity, record_id) DO UPDATE
                    SET data_json=EXCLUDED.data_json, updated_at=EXCLUDED.updated_at, deleted=FALSE''',
                    (entity, record_id, storage.Jsonb(payload), tick))
            conn.commit()
    else:
        with RECORDS_LOCK:
            records = _load_local()
            tick = local_record_tick(records)
            records.setdefault(entity, {})[record_id] = {'data': payload, 'updatedAt': tick, 'deleted': False}
            _write_local(records)
    return {'ok': True, 'id': record_id, 'updatedAt': tick}


def delete_record(entity, record_id):
    ensure_record_storage(); tick = _now(); record_id = str(record_id or '')
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                lock_record_entities(cur, (entity,))
                tick = allocate_record_tick(cur)
                cur.execute('UPDATE app_records SET deleted=TRUE, updated_at=%s WHERE entity=%s AND record_id=%s', (tick, entity, record_id))
            conn.commit()
    else:
        with RECORDS_LOCK:
            records = _load_local()
            tick = local_record_tick(records)
            value = records.setdefault(entity, {}).setdefault(record_id, {'data': {}})
            value.update({'deleted': True, 'updatedAt': tick})
            _write_local(records)
    return {'ok': True, 'id': record_id, 'updatedAt': tick}


def clear_records(entities=None):
    ensure_record_storage()
    selected = [entity for entity in (entities or ENTITY_FIELDS.keys()) if entity in ENTITY_FIELDS]
    counts = {entity: 0 for entity in selected}
    tick = _now()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                lock_record_entities(cur, selected)
                tick = allocate_record_tick(cur)
                for entity in selected:
                    cur.execute('UPDATE app_records SET deleted=TRUE, updated_at=%s WHERE entity=%s AND NOT deleted', (tick, entity))
                    counts[entity] = cur.rowcount
            conn.commit()
    else:
        with RECORDS_LOCK:
            records = _load_local()
            tick = local_record_tick(records)
            for entity in selected:
                values = records.setdefault(entity, {})
                for value in values.values():
                    if value.get('deleted'):
                        continue
                    tick += 1
                    counts[entity] += 1
                    value.update({'deleted': True, 'updatedAt': tick})
            _write_local(records)
    return {'ok': True, 'cleared': counts, 'updatedAt': tick}


def export_records(entities=None):
    ensure_record_storage()
    selected = [entity for entity in (entities or ENTITY_FIELDS.keys()) if entity in ENTITY_FIELDS]
    data = {}
    for entity in selected:
        first = list_records(entity, 1, 500)
        rows = list(first['items'])
        for page in range(2, first['pages'] + 1):
            rows.extend(list_records(entity, page, 500)['items'])
        data[entity] = [{key: value for key, value in row.items() if key != '_updatedAt'} for row in rows]
    return data


class BackupFieldError(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__('；'.join(f"{issue['entity']} 的 {issue['field']} 有 {issue['count']} 筆無效（例如第 {issue['rows'][0]} 筆）：{issue['message']}"
                                 for issue in issues))


def validate_backup_fields(entity, row):
    numeric_fields = {
        'orders': ('totalPrice', 'actualCost', 'unitPrice', 'sizeLength', 'sizeWidth', 'sheetCount'),
        'receivables': ('amount', 'received'),
        'payables': ('amount', 'paid'),
        'inventory': ('stock', 'safetyStock'),
        'priceRules': ('unitPrice', 'minimumCharge', 'sizeLength', 'sizeWidth'),
    }
    errors = []
    for field in numeric_fields.get(entity, ()):
        value = row.get(field)
        if value is None or value == '':
            continue
        if not nonnegative_number(value):
            errors.append((field, f'{field} 須為有效的非負數字'))
    if entity == 'orders' and row.get('status') not in (
        None, '', '未完成', '進行中', '完成', '已完成', '送出', '已出貨', '已送出', '取消', '已取消',
    ):
        errors.append(('status', '工單狀態無法辨識'))
    return errors


def validate_backup_records(records_by_entity, *, adjustments=None):
    # Older version 1 backups may predate these categories.
    required = set(ENTITY_FIELDS) - {'priceRules', 'lineDestinations', 'lineTaskHistory', 'financeMovements'}
    if not isinstance(records_by_entity, dict) or not required.issubset(records_by_entity):
        raise ValueError('備份缺少資料分類，請使用完整匯出的備份檔。')
    if set(records_by_entity) - set(ENTITY_FIELDS):
        raise ValueError('此備份含有無法辨識的資料分類。')
    prepared = []
    invalid = {}
    status_aliases = {'完成': '已完成', '送出': '已送出', '已出貨': '已送出', '取消': '已取消'}
    for entity, rows in records_by_entity.items():
        if not isinstance(rows, list):
            raise ValueError(f'備份的 {entity} 格式錯誤，未還原任何資料。')
        seen = set()
        order_numbers = {}
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(f'備份的 {entity} 第 {index + 1} 筆格式錯誤。')
            record_id = str(row.get('id') or '').strip()
            if not record_id or record_id in seen:
                raise ValueError(f'備份的 {entity} 包含空白或重複的資料 ID。')
            seen.add(record_id)
            number = str(row.get('orderNumber') or '').strip()
            if entity == 'orders' and number:
                number_key = number.lower()
                if number_key in order_numbers:
                    raise ValueError(f'備份內工單編號「{number}」重複，第 {order_numbers[number_key]} 筆與第 {index + 1} 筆。')
                order_numbers[number_key] = index + 1
            payload = {key: value for key, value in row.items() if key != '_updatedAt'}
            errors = validate_backup_fields(entity, payload)
            for field, message in errors:
                issue = invalid.setdefault((entity, field), {'entity': entity, 'field': field, 'message': message, 'count': 0, 'rows': []})
                issue['count'] += 1
                if len(issue['rows']) < 3:
                    issue['rows'].append(index + 1)
            if not errors and entity == 'orders' and payload.get('status') in status_aliases:
                status = payload['status']
                payload['status'] = status_aliases[status]
                if adjustments is not None:
                    adjustments[status] = adjustments.get(status, 0) + 1
            # Validate serialization before touching either records or settings.
            if not errors:
                json.dumps(payload, allow_nan=False)
            prepared.append((entity, record_id, {**payload, 'id': record_id}))
    if invalid:
        raise BackupFieldError(list(invalid.values()))
    return prepared


def _snapshot_postgres(cur, state):
    rows = {name: [] for name in ENTITY_FIELDS}
    cur.execute('SELECT entity,record_id,data_json FROM app_records WHERE deleted=FALSE ORDER BY entity,record_id')
    for row in cur.fetchall():
        if row['entity'] in rows:
            rows[row['entity']].append({**row['data_json'], 'id': row['record_id']})
    return backup_archive.make_backup(state, rows, _now())


def _snapshot_local(records, state):
    rows = {name: [{**value['data'], 'id': record_id} for record_id, value in records.get(name, {}).items()
                   if not value.get('deleted')] for name in ENTITY_FIELDS}
    return backup_archive.make_backup(state, rows, _now())


def export_backup():
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cur.execute('SELECT state_json FROM app_state WHERE id=1')
            return _snapshot_postgres(cur, cur.fetchone()['state_json'])
    with RECORDS_LOCK, storage.LOCAL_FILE_LOCK:
        return _snapshot_local(_load_local(), storage.load_local_state_file())


def _local_restore_version(records, state):
    latest = max((row.get('updatedAt', 0) for rows in records.values() for row in rows.values()), default=0)
    return f"{latest}-{state.get('syncTick', 0)}"


def _db_restore_version(cur):
    cur.execute("""SELECT (SELECT COALESCE(MAX(updated_at),0) FROM app_records) AS latest,
                          updated_at FROM app_state WHERE id=1""")
    row = cur.fetchone()
    return f"{row['latest']}-{row['updated_at']}"


def restore_version():
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.cursor() as cur:
            return _db_restore_version(cur)
    with RECORDS_LOCK, storage.LOCAL_FILE_LOCK:
        return _local_restore_version(_load_local(), storage.load_local_state_file())


def restore_records(records_by_entity, state_updates=None, request_id=None, expected_version=None):
    ensure_record_storage()
    if isinstance(records_by_entity, dict) and 'events' in records_by_entity and 'lineTaskHistory' not in records_by_entity:
        records_by_entity = {**records_by_entity, 'lineTaskHistory': []}
    if isinstance(records_by_entity, dict) and 'financeMovements' not in records_by_entity:
        records_by_entity = {**records_by_entity, 'financeMovements': []}
    prepared = validate_backup_records(records_by_entity)
    if state_updates is not None:
        json.dumps(state_updates, allow_nan=False)
    selected = list(records_by_entity)
    restored = {entity: 0 for entity in selected}
    tick = _now()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    # A restore's recovery point includes every entity.
                    lock_record_entities(cur, ENTITY_FIELDS)
                    cur.execute('SELECT state_json, updated_at FROM app_state WHERE id=1 FOR UPDATE')
                    previous = cur.fetchone()
                    if 'orders' in selected:
                        cur.execute('UPDATE app_order_history SET archived=TRUE WHERE NOT archived')
                    point_id = backup_archive.save(_snapshot_postgres(cur, previous['state_json']), cur, request_id)
                    if expected_version is not None and expected_version != _db_restore_version(cur):
                        raise ValueError('資料已變動，請重新預覽。')
                    cur.execute('SELECT entity, record_id FROM app_records WHERE entity = ANY(%s)', (selected,))
                    old_rows = cur.fetchall()
                    tick = allocate_record_tick(cur)
                    if old_rows:
                        cur.executemany('UPDATE app_records SET deleted=TRUE, updated_at=%s WHERE entity=%s AND record_id=%s',
                                        ((tick + index, row['entity'], row['record_id']) for index, row in enumerate(old_rows, 1)))
                        tick += len(old_rows)
                    if prepared:
                        cur.executemany('''INSERT INTO app_records(entity,record_id,data_json,updated_at,deleted)
                            VALUES (%s,%s,%s,%s,FALSE) ON CONFLICT(entity,record_id) DO UPDATE
                            SET data_json=EXCLUDED.data_json,updated_at=EXCLUDED.updated_at,deleted=FALSE''',
                            ((entity, rid, storage.Jsonb(payload), tick + index)
                             for index, (entity, rid, payload) in enumerate(prepared, 1)))
                        tick += len(prepared)
                    for entity, _, _ in prepared:
                        restored[entity] += 1
                    if state_updates is not None:
                        state_tick = max(tick, int(previous['updated_at']) + 1)
                        payload = {**previous['state_json'], **state_updates, 'syncTick': state_tick}
                        cur.execute('UPDATE app_state SET state_json=%s, updated_at=%s WHERE id=1', (storage.Jsonb(payload), state_tick))
    else:
        with RECORDS_LOCK, storage.LOCAL_FILE_LOCK:
            records = _load_local()
            tick = local_record_tick(records)
            previous = storage.load_local_state_file()
            version = _local_restore_version(records, previous)
            backup = _snapshot_local(records, previous)
            for entity in selected:
                for row in records.setdefault(entity, {}).values():
                    tick += 1
                    row.update({'deleted': True, 'updatedAt': tick})
            for entity, record_id, payload in prepared:
                tick += 1
                records[entity][record_id] = {'data': payload, 'deleted': False, 'updatedAt': tick}
                restored[entity] += 1
            paths = [backup_archive.archive_path(), RECORDS_PATH] + ([storage.LOCAL_STATE_PATH] if state_updates is not None else [])
            originals = {path: path.read_bytes() if path.exists() else None for path in paths}
            try:
                point_id = backup_archive.save(backup, request_id=request_id)
                if expected_version is not None and expected_version != version:
                    raise ValueError('資料已變動，請重新預覽。')
                if state_updates is not None:
                    state_tick = max(tick, int(previous.get('syncTick') or 0) + 1)
                    storage.write_local_state_file({**previous, **state_updates, 'syncTick': state_tick, 'serverUpdatedAt': state_tick})
                _write_local(records)
            except Exception:
                for path, content in originals.items():
                    if content is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_bytes(content)
                raise
    return {'ok': True, 'restored': restored, 'updatedAt': tick, 'restorePointId': point_id}


def changes_since(since, limit=1000):
    ensure_record_storage(); since = max(0, int(since or 0)); limit = max(1, min(5000, int(limit or 1000)))
    changes = []
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn:
            with conn.cursor() as cur:
                cur.execute('''SELECT entity, record_id, data_json, updated_at, deleted FROM app_records
                    WHERE updated_at > %s ORDER BY updated_at ASC FETCH FIRST %s ROWS WITH TIES''', (since, limit))
                rows = cur.fetchall() or []
        changes = [{'entity': row['entity'], 'id': row['record_id'], 'data': row['data_json'], 'updatedAt': int(row['updated_at']), 'deleted': bool(row['deleted'])} for row in rows]
    else:
        with RECORDS_LOCK:
            records = _load_local()
        for entity, values in records.items():
            for rid, value in values.items():
                if int(value.get('updatedAt') or 0) > since:
                    changes.append({'entity': entity, 'id': rid, 'data': value.get('data') or {}, 'updatedAt': int(value.get('updatedAt') or 0), 'deleted': bool(value.get('deleted'))})
        changes.sort(key=lambda row: row['updatedAt'])
        if len(changes) > limit:
            last = changes[limit - 1]['updatedAt']
            changes = [row for row in changes if row['updatedAt'] <= last]
    cursor = max([since, *[row['updatedAt'] for row in changes]])
    return {'ok': True, 'changes': changes, 'cursor': cursor, 'hasMore': len(changes) >= limit}


def report_summary():
    ensure_record_storage()
    orders = list_records('orders', 1, 500)['items']
    receivables = list_records('receivables', 1, 500)['items']
    payables = list_records('payables', 1, 500)['items']
    inventory = list_records('inventory', 1, 500)['items']
    return {'ok': True, 'summary': {
        'ordersLoaded': len(orders),
        'pendingOrders': sum(1 for row in orders if row.get('status') not in {'已完成','已送出','已取消'}),
        'receivableOutstanding': sum(max(0, float(row.get('amount') or 0) - float(row.get('received') or 0)) for row in receivables),
        'payableOutstanding': sum(max(0, float(row.get('amount') or 0) - float(row.get('paid') or 0)) for row in payables),
        'lowInventory': sum(1 for row in inventory if float(row.get('stock') or 0) <= float(row.get('safetyStock') or 0)),
    }}


def order_history(rid):
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            cur.execute('SELECT version,snapshot FROM app_order_history WHERE order_id=%s AND NOT archived ORDER BY version DESC LIMIT 30', (rid,))
            return [(r['version'], r['snapshot']) for r in cur.fetchall()]
    with RECORDS_LOCK:
        return _load_local().get('orders', {}).get(rid, {}).get('history', [])[-30:][::-1]


def suggest_companies(query):
    """Rank suggestions only. Never use approximate matches for customer IDs."""
    ensure_record_storage()
    key = ''.join(str(query or '').lower().split())
    if not key or len(key) > 100:
        return []
    fuzzy = 2 <= len(key) <= 12 and key.isalpha()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            cur.execute(r"""
                WITH candidates AS MATERIALIZED (
                    SELECT record_id, data_json,
                      lower(regexp_replace(data_json->>'name','[[:space:]]+','','g')) AS n,
                      lower(regexp_replace(data_json->>'aliases','[[:space:]]+','','g')) AS a,
                      regexp_replace(data_json->>'phone','[^0-9]','','g') AS tel
                    FROM app_records WHERE entity='customers' AND NOT deleted
                ), ranked AS (
                    SELECT *, CASE WHEN n=%(key)s THEN 0 WHEN a=%(key)s THEN 1
                      WHEN strpos(n,%(key)s)>0 OR strpos(a,%(key)s)>0 OR strpos(tel,%(key)s)>0
                        OR strpos(lower(data_json->>'address'),%(key)s)>0
                        OR strpos(data_json->>'taxId',%(key)s)>0 THEN 2
                      WHEN %(fuzzy)s AND length(n)>=length(%(key)s) AND
                        (SELECT count(*) FROM generate_series(1,length(%(key)s)) i
                         WHERE substr(n,i,1)<>substr(%(key)s,i,1))=1 THEN 3 END AS score
                    FROM candidates WHERE n<>''
                ) SELECT data_json, score FROM ranked WHERE score IS NOT NULL
                  ORDER BY score, length(n), record_id LIMIT 5
                """,dict(key=key,fuzzy=fuzzy))
            rows = [(r['score'],r['data_json']) for r in cur.fetchall()]
    else:
        rows = []
        for row in snapshot_entity('customers'):
            name, alias = (''.join(str(row.get(k) or '').lower().split()) for k in ('name','aliases'))
            if not name:
                continue
            phone = ''.join(c for c in str(row.get('phone') or '') if c.isdigit())
            if name == key:
                rank = 0
            elif alias == key:
                rank = 1
            elif any(key in v for v in (name,alias,phone,str(row.get('address') or '').lower(),str(row.get('taxId') or ''))):
                rank = 2
            elif fuzzy and len(name)>=len(key) and sum(a!=b for a,b in zip(key,name))==1:
                rank = 3
            else:
                continue
            rows.append((rank,row))
        rows.sort(key=lambda x:(x[0],len(x[1]['name']),x[1]['id']))
    return [dict(name=row.get('name'),address=row.get('address'),similar=rank==3) for rank,row in rows[:5]]


def matching_pending_order(spec):
    """Return one number only. A hint never reserves an order or changes the price."""
    ensure_record_storage()
    text_fields = ('billingCustomer','orderDate','glossType','sizeUnit')
    number_fields = ('sheetCount','sizeLength','sizeWidth')
    text = [spec.get(k) for k in text_fields]
    if not all(isinstance(v,str) and v.strip() for v in text):
        return None
    raw = [spec.get(k) for k in number_fields]
    if not all(nonnegative_number(v) and float(v)>0 for v in raw):
        return None
    numbers = [Decimal(str(v)) for v in raw]
    if storage.DATABASE_URL:
        checks = [f"data_json->>'{k}'=%s" for k in text_fields]
        for k in number_fields:
            value = f"data_json->>'{k}'"
            checks.append(f"CASE WHEN {value} ~ '^[0-9]{{1,24}}([.][0-9]{{1,16}})?$' THEN ({value})::numeric END=%s")
        with storage.get_read_connection() as conn, conn.cursor() as cur:
            cur.execute("""SELECT data_json->>'orderNumber' AS number FROM app_records
                WHERE entity='orders' AND NOT deleted AND data_json->>'status'='未完成' AND """
                + ' AND '.join(checks) + ' ORDER BY updated_at DESC, record_id LIMIT 1', text+numbers)
            return (cur.fetchone() or {}).get('number')
    for row in snapshot_entity('orders'):
        if row.get('status') != '未完成' or [row.get(k) for k in text_fields] != text:
            continue
        if all(nonnegative_number(row.get(k)) and Decimal(str(row[k])) == n for k,n in zip(number_fields,numbers)):
            return row.get('orderNumber')
    return None
