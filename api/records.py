"""Normalized record storage used by paginated CRUD and incremental sync APIs."""
import json
import math
import time
from pathlib import Path
from threading import Lock

from api import backup_archive, line_order_choices, storage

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
}
RECORDS_PATH = storage.DATA_DIR / 'records.json'
RECORDS_LOCK = Lock()
RECORD_STORAGE_INIT_LOCK = Lock()
RECORD_STORAGE_READY = False


def all_records(entity, query=''):
    first = list_records(entity, 1, 500, query)
    rows = list(first.get('items') or [])
    for page in range(2, int(first.get('pages') or 1) + 1):
        rows.extend(list_records(entity, page, 500, query).get('items') or [])
    return rows


def _now():
    return int(time.time() * 1000)


def _record_id(entity, row, index=0):
    return str(row.get('id') or row.get('orderNumber') or f'{entity}-{index}')


def ensure_record_storage():
    global RECORD_STORAGE_READY
    storage.ensure_storage()
    if RECORD_STORAGE_READY:
        return
    with RECORD_STORAGE_INIT_LOCK:
        if RECORD_STORAGE_READY:
            return
        if storage.DATABASE_URL:
            with storage.get_db_connection() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext('sanqing.record-schema'))")
                    cur.execute('''CREATE TABLE IF NOT EXISTS app_records (
                        entity TEXT NOT NULL, record_id TEXT NOT NULL, data_json JSONB NOT NULL,
                        updated_at BIGINT NOT NULL, deleted BOOLEAN NOT NULL DEFAULT FALSE,
                        PRIMARY KEY (entity, record_id))''')
                    backup_archive.ensure_table(cur)
                    line_order_choices.ensure_table(cur)
                    cur.execute("""CREATE OR REPLACE FUNCTION app_order_created_time(raw text)
                        RETURNS timestamptz LANGUAGE plpgsql STABLE STRICT SET timezone='UTC' AS $$
                        BEGIN
                            IF raw !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}([ T].*)?$' THEN RETURN NULL; END IF;
                            RETURN raw::timestamptz;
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
                conn.commit()
            _migrate_postgres_once()
        else:
            _migrate_local_once()
        RECORD_STORAGE_READY = True


def _migrate_postgres_once():
    with storage.get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT COUNT(*) AS count FROM app_records')
            if int((cur.fetchone() or {}).get('count') or 0):
                return
        legacy = storage.read_state()
        with conn.transaction():
            with conn.cursor() as cur:
                tick = _now()
                for entity, field in ENTITY_FIELDS.items():
                    for index, row in enumerate(legacy.get(field) or []):
                        record_id = _record_id(entity, row, index)
                        cur.execute('''INSERT INTO app_records(entity, record_id, data_json, updated_at, deleted)
                            VALUES (%s, %s, %s, %s, FALSE) ON CONFLICT DO NOTHING''',
                            (entity, record_id, storage.Jsonb(row), tick))
        conn.commit()


def _load_local():
    if not RECORDS_PATH.exists():
        return {}
    try:
        value = json.loads(RECORDS_PATH.read_text(encoding='utf-8-sig'))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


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


def list_records(entity, page=1, page_size=100, query='', *, for_dispatch=False):
    ensure_record_storage()
    if entity not in ENTITY_FIELDS:
        raise ValueError('unsupported entity')
    page = max(1, int(page or 1)); page_size = max(1, min(500, int(page_size or 100)))
    query = str(query or '').strip().lower()
    search_fields = (('orderNumber', 'upstream', 'downstream', 'address', 'status') if for_dispatch
                     else ('material', 'name', 'category', 'note') if entity == 'inventory' else ())
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                params = [entity]
                where = 'entity = %s AND deleted = FALSE'
                if for_dispatch:
                    where += " AND COALESCE(NULLIF(btrim(data_json->>'status'), ''), '未完成') IN ('未完成', '已完成')"
                if query:
                    if search_fields:
                        where += ' AND EXISTS (SELECT 1 FROM unnest(%s::text[]) AS fields(field) WHERE strpos(lower(data_json->>field), %s) > 0)'
                        params.extend((list(search_fields), query))
                    else:
                        where += ' AND strpos(lower(data_json::text), %s) > 0'
                        params.append(query)
                cur.execute(f'SELECT COUNT(*) AS count FROM app_records WHERE {where}', params)
                total = int((cur.fetchone() or {}).get('count') or 0)
                cur.execute(f'''SELECT record_id, data_json, updated_at FROM app_records WHERE {where}
                    ORDER BY updated_at DESC, record_id LIMIT %s OFFSET %s''', [*params, page_size, (page - 1) * page_size])
                rows = cur.fetchall() or []
        items = [dict(row['data_json']) | {'id': row['record_id'], '_updatedAt': int(row['updated_at'])} for row in rows]
    else:
        with RECORDS_LOCK:
            source = _load_local().get(entity, {})
        def matches(row):
            if not query:
                return True
            data = row.get('data') or {}
            if search_fields:
                return any(query in str(data.get(key) or '').lower() for key in search_fields)
            return query in json.dumps(data, ensure_ascii=False).lower()
        rows = [(rid, value) for rid, value in source.items() if not value.get('deleted') and matches(value)]
        if for_dispatch:
            rows = [(rid, value) for rid, value in rows
                    if (str(value['data'].get('status') or '').strip() or '未完成') in {'未完成', '已完成'}]
        rows.sort(key=lambda item: (-int(item[1].get('updatedAt') or 0), item[0]))
        total = len(rows); rows = rows[(page - 1) * page_size:page * page_size]
        items = [dict(value.get('data') or {}) | {'id': rid, '_updatedAt': int(value.get('updatedAt') or 0)} for rid, value in rows]
    return {'ok': True, 'entity': entity, 'items': items, 'page': page, 'pageSize': page_size, 'total': total, 'pages': (total + page_size - 1) // page_size}


def count_records_by_entity(entities=None):
    ensure_record_storage()
    selected = [entity for entity in (entities or ENTITY_FIELDS.keys()) if entity in ENTITY_FIELDS]
    start = time.perf_counter()
    counts = {entity: 0 for entity in selected}
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT entity, COUNT(*) AS count FROM app_records WHERE deleted=FALSE AND entity = ANY(%s) GROUP BY entity',
                    (selected,),
                )
                for row in cur.fetchall() or []:
                    counts[str(row['entity'])] = int(row['count'] or 0)
    else:
        with RECORDS_LOCK:
            records = _load_local()
        for entity in selected:
            counts[entity] = sum(1 for value in records.get(entity, {}).values() if not value.get('deleted'))
    return counts, round((time.perf_counter() - start) * 1000, 1)


def first_pages_for_entities(entities, page_size=100):
    ensure_record_storage()
    selected = [entity for entity in entities if entity in ENTITY_FIELDS]
    page_size = max(1, min(500, int(page_size or 100)))
    pages = {}
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                for entity in selected:
                    cur.execute('SELECT COUNT(*) AS count FROM app_records WHERE entity=%s AND deleted=FALSE', (entity,))
                    total = int((cur.fetchone() or {}).get('count') or 0)
                    cur.execute(
                        '''SELECT record_id, data_json, updated_at FROM app_records
                           WHERE entity=%s AND deleted=FALSE ORDER BY updated_at DESC LIMIT %s''',
                        (entity, page_size),
                    )
                    rows = cur.fetchall() or []
                    items = [dict(row['data_json']) | {'id': row['record_id'], '_updatedAt': int(row['updated_at'])} for row in rows]
                    pages[entity] = {'ok': True, 'entity': entity, 'items': items, 'page': 1, 'pageSize': page_size, 'total': total, 'pages': (total + page_size - 1) // page_size}
        return pages
    with RECORDS_LOCK:
        records = _load_local()
    for entity in selected:
        rows = [(rid, value) for rid, value in records.get(entity, {}).items() if not value.get('deleted')]
        rows.sort(key=lambda item: int(item[1].get('updatedAt') or 0), reverse=True)
        total = len(rows)
        items = [dict(value.get('data') or {}) | {'id': rid, '_updatedAt': int(value.get('updatedAt') or 0)} for rid, value in rows[:page_size]]
        pages[entity] = {'ok': True, 'entity': entity, 'items': items, 'page': 1, 'pageSize': page_size, 'total': total, 'pages': (total + page_size - 1) // page_size}
    return pages


def dashboard_counts(entities, today):
    """Count the complete dataset independently of any list page or search."""
    ensure_record_storage()
    selected = [entity for entity in entities if entity in ENTITY_FIELDS]
    def number(field):
        value = f"data_json->>'{field}'"
        return f"(CASE WHEN {value} ~ '^[+-]?[0-9]+([.][0-9]+)?([eE][+-]?[0-9]+)?$' THEN ({value})::numeric ELSE 0 END)"
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(f'''SELECT entity, COUNT(*) AS total,
                    COUNT(*) FILTER (WHERE entity='orders' AND COALESCE(data_json->>'status','未完成') NOT IN ('已完成','已送出','已取消')) AS pending,
                    COUNT(*) FILTER (WHERE entity='orders' AND left(data_json->>'orderDate',10)=%s) AS today,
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
        result[entity] = {
            'total': len(rows),
            'pending': sum(row.get('status', '未完成') not in {'已完成','已送出','已取消'} for row in rows),
            'today': sum(str(row.get('orderDate') or '')[:10] == today for row in rows),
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
        with storage.get_db_connection() as conn, conn.cursor() as cur:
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


def load_line_customer_orders(customer, order_number=''):
    """Read the customer-visible fields for one company in a single query."""
    customer_key = str(customer or '').strip().casefold()
    if not customer_key:
        return []
    order_key = ''.join(str(order_number or '').split()).casefold()
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.cursor() as cur:
            sql = '''SELECT record_id AS id, data_json->>'billingCustomer' AS "billingCustomer",
                       data_json->>'orderNumber' AS "orderNumber", data_json->>'itemName' AS "itemName",
                       data_json->>'status' AS status, data_json->>'createdAt' AS "createdAt"
                FROM app_records WHERE entity='orders' AND NOT deleted
                  AND lower(btrim(data_json->>'billingCustomer', E' \\t\\n\\r')) = lower(%s)'''
            params = (str(customer).strip(),)
            if order_key:
                sql += " AND lower(regexp_replace(data_json->>'orderNumber', '[[:space:]]+', '', 'g')) = %s"
                params += (order_key,)
            cur.execute(sql, params)
            rows = cur.fetchall()
    else:
        with RECORDS_LOCK:
            orders = _load_local().get('orders', {})
        fields = ('billingCustomer', 'orderNumber', 'itemName', 'status', 'createdAt')
        rows = [{**{field: row['data'].get(field) for field in fields}, 'id': rid}
                for rid, row in orders.items() if not row.get('deleted')
                and str(row['data'].get('billingCustomer') or '').strip().casefold() == customer_key
                and (not order_key or ''.join(str(row['data'].get('orderNumber') or '').split()).casefold() == order_key)]
    # Match the application’s company rules even if the database rounds some
    # Unicode differences together. No other company’s row can leave this function.
    return [row for row in rows
            if str(row.get('billingCustomer') or '').strip().casefold() == customer_key
            and (not order_key or ''.join(str(row.get('orderNumber') or '').split()).casefold() == order_key)]


def line_order_page(customer, statuses, page, size):
    """Fetch one status page and its totals in a single database snapshot."""
    ensure_record_storage()
    with storage.get_db_connection() as conn, conn.cursor() as cur:
        cur.execute("""WITH eligible AS MATERIALIZED (
            SELECT record_id AS id, data_json->>'billingCustomer' AS "billingCustomer",
                   data_json->>'orderNumber' AS "orderNumber", data_json->>'itemName' AS "itemName",
                   data_json->>'status' AS status, app_order_created_time(data_json->>'createdAt') AS created
              FROM app_records WHERE entity='orders' AND NOT deleted
               AND lower(btrim(data_json->>'billingCustomer', E' \t\n\r')) = lower(%s)
               AND btrim(coalesce(data_json->>'status','')) = ANY(%s)
            ), totals AS (SELECT count(*) AS total, count(*) > count(created) AS legacy FROM eligible)
            SELECT page.*, totals.* FROM totals CROSS JOIN LATERAL (
                SELECT * FROM eligible ORDER BY created DESC NULLS LAST, "orderNumber" COLLATE "C" DESC, id
                LIMIT %s OFFSET (least(%s, greatest(0, (totals.total - 1) / %s)) * %s)
            ) AS page""", (customer.strip(), sorted(statuses), size, min(page - 1, 2147483647), size, size))
        rows = cur.fetchall()
    return rows, rows[0]['total'] if rows else 0, rows[0]['legacy'] if rows else False


def get_records_by_ids(entity, ids):
    if not ids:
        return []
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.cursor() as cur:
            cur.execute('SELECT record_id, data_json, updated_at FROM app_records WHERE entity=%s AND record_id=ANY(%s) AND NOT deleted', (entity, list(ids)))
            return [{**row['data_json'], 'id': row['record_id'], '_updatedAt': int(row['updated_at'])}
                    for row in cur.fetchall()]
    with RECORDS_LOCK:
        table = _load_local().get(entity, {})
    return [{**row['data'], 'id': rid, '_updatedAt': int(row['updatedAt'])}
            for rid in ids if (row := table.get(rid)) and not row.get('deleted')]


def get_record(entity, record_id):
    ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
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


def write_record_batch(writes, deletes=(), expected_versions=None, unique_orders=False, unique_inventory=False):
    """Commit related writes together, checking versions and order uniqueness."""
    ensure_record_storage()
    prepared = []
    for entity, record_id, data in writes:
        if entity not in ENTITY_FIELDS or not record_id or not isinstance(data, dict):
            raise ValueError('invalid record')
        prepared.append((entity, record_id, {**data, 'id': record_id}))
    customer_writes = {rid: data for entity, rid, data in prepared if entity == 'customers'}
    expected_versions = expected_versions or {}
    tick = _now()

    def validate(current):
        nonlocal tick
        for key, expected in expected_versions.items():
            row = current.get(key)
            actual = int(row['updatedAt']) if row and not row.get('deleted') else 0
            if actual != expected:
                raise RecordConflict('資料已由其他人更新；你的修改已保留，請核對最新資料後再儲存。')
            tick = max(tick, actual + 1)
        if unique_orders:
            for entity, record_id, data in prepared:
                if entity == 'orders' and (current.get((entity, record_id)) or {}).get('deleted'):
                    raise RecordConflict('這張工單已刪除，請保留草稿並核對工單。')
                number = str(data.get('orderNumber') or '').strip()
                if entity != 'orders' or not number:
                    continue
                if any(e == 'orders' and rid != record_id and not row.get('deleted')
                       and str(row['data'].get('orderNumber') or '').strip() == number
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
                    # Also serializes inserts: two new orders cannot claim the same number.
                    cur.execute('LOCK TABLE app_records IN SHARE ROW EXCLUSIVE MODE')
                    cur.execute('SELECT MAX(updated_at) AS latest FROM app_records')
                    tick = max(tick, int((cur.fetchone() or {}).get('latest') or 0) + 1)
                    current = {}
                    for entity, record_id in expected_versions:
                        cur.execute('SELECT data_json, updated_at, deleted FROM app_records WHERE entity=%s AND record_id=%s', (entity, record_id))
                        row = cur.fetchone()
                        if row:
                            current[(entity, record_id)] = {'data': row['data_json'], 'updatedAt': row['updated_at'], 'deleted': row['deleted']}
                    if customer_writes:
                        cur.execute("SELECT record_id, data_json FROM app_records WHERE entity='customers' AND NOT deleted")
                        for row in cur.fetchall():
                            current[('customers', row['record_id'])] = {**current.get(('customers', row['record_id']), {}), 'data': row['data_json']}
                    if unique_orders:
                        for entity, record_id, data in prepared:
                            if entity != 'orders' or not data.get('orderNumber'):
                                continue
                            cur.execute("SELECT record_id, data_json, updated_at FROM app_records WHERE entity='orders' AND deleted=FALSE AND btrim(data_json->>'orderNumber')=%s", (str(data['orderNumber']).strip(),))
                            for row in cur.fetchall():
                                current[('orders', row['record_id'])] = {'data': row['data_json'], 'updatedAt': row['updated_at'], 'deleted': False}
                    if unique_inventory:
                        materials = [str(data.get('material') or data.get('name') or '').strip() for entity, _, data in prepared if entity == 'inventory']
                        cur.execute("SELECT record_id, data_json, updated_at FROM app_records WHERE entity='inventory' AND deleted=FALSE AND COALESCE(NULLIF(btrim(data_json->>'material'), ''), btrim(data_json->>'name'))=ANY(%s)", (materials,))
                        for row in cur.fetchall():
                            current[('inventory', row['record_id'])] = {'data': row['data_json'], 'updatedAt': row['updated_at'], 'deleted': False}
                    validate(current)
                    for entity, record_id, data in prepared:
                        if (unique_inventory or customer_writes) and len(prepared) > 1:
                            tick += 1
                        cur.execute("""INSERT INTO app_records(entity,record_id,data_json,updated_at,deleted)
                            VALUES (%s,%s,%s,%s,FALSE) ON CONFLICT(entity,record_id) DO UPDATE
                            SET data_json=EXCLUDED.data_json,updated_at=EXCLUDED.updated_at,deleted=FALSE""",
                            (entity,record_id,storage.Jsonb(data),tick))
                    for entity, record_id in deletes:
                        cur.execute('UPDATE app_records SET deleted=TRUE,updated_at=%s WHERE entity=%s AND record_id=%s',(tick,entity,record_id))
    else:
        with RECORDS_LOCK:
            records = _load_local()
            tick = max([tick, *(int(row.get('updatedAt') or 0) + 1 for rows in records.values() for row in rows.values())])
            validate({(entity, rid): row for entity, rows in records.items() for rid, row in rows.items()})
            for entity, record_id, data in prepared:
                if (unique_inventory or customer_writes) and len(prepared) > 1:
                    tick += 1
                records.setdefault(entity,{})[record_id]={'data':data,'updatedAt':tick,'deleted':False}
            for entity, record_id in deletes:
                row=records.setdefault(entity,{}).setdefault(record_id,{'data':{}})
                row.update({'updatedAt':tick,'deleted':True})
            _write_local(records)
    return {'ok':True,'updatedAt':tick}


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
        value = right-1 if left is None else left+1 if right is None else left/2+right/2
        if math.isfinite(value) and (left is None or value>left) and (right is None or value<right):
            return [{**moved,'sortOrder':value}]
    # Normalize legacy/missing ranks or exhausted fractional gaps atomically.
    return [{**row,'sortOrder':i} for i,row in enumerate(ordered) if row.get('sortOrder')!=i or row['id']==record_id]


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
                    cur.execute('LOCK TABLE app_records IN SHARE ROW EXCLUSIVE MODE')
                    cur.execute('SELECT MAX(updated_at) AS latest FROM app_records')
                    tick=max(tick,int((cur.fetchone() or {}).get('latest') or 0)+1)
                    cur.execute("SELECT record_id,data_json FROM app_records WHERE entity='orders' AND deleted=FALSE ORDER BY updated_at DESC,record_id")
                    rows=[{**row['data_json'],'id':row['record_id']} for row in cur.fetchall()]
                    changed=_move_order_changes(rows,record_id,target_id,after)
                    for row in changed:
                        cur.execute("UPDATE app_records SET data_json=%s,updated_at=%s WHERE entity='orders' AND record_id=%s",(storage.Jsonb(row),tick,row['id']))
    else:
        with RECORDS_LOCK:
            records=_load_local()
            tick=max([tick,*(int(row.get('updatedAt') or 0)+1 for entity in records.values() for row in entity.values())])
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
                cur.execute('''INSERT INTO app_records(entity, record_id, data_json, updated_at, deleted)
                    VALUES (%s, %s, %s, %s, FALSE) ON CONFLICT(entity, record_id) DO UPDATE
                    SET data_json=EXCLUDED.data_json, updated_at=EXCLUDED.updated_at, deleted=FALSE''',
                    (entity, record_id, storage.Jsonb(payload), tick))
            conn.commit()
    else:
        with RECORDS_LOCK:
            records = _load_local(); records.setdefault(entity, {})[record_id] = {'data': payload, 'updatedAt': tick, 'deleted': False}; _write_local(records)
    return {'ok': True, 'id': record_id, 'updatedAt': tick}


def delete_record(entity, record_id):
    ensure_record_storage(); tick = _now(); record_id = str(record_id or '')
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute('UPDATE app_records SET deleted=TRUE, updated_at=%s WHERE entity=%s AND record_id=%s', (tick, entity, record_id))
            conn.commit()
    else:
        with RECORDS_LOCK:
            records = _load_local(); value = records.setdefault(entity, {}).setdefault(record_id, {'data': {}}); value.update({'deleted': True, 'updatedAt': tick}); _write_local(records)
    return {'ok': True, 'id': record_id, 'updatedAt': tick}


def clear_records(entities=None):
    ensure_record_storage()
    selected = [entity for entity in (entities or ENTITY_FIELDS.keys()) if entity in ENTITY_FIELDS]
    counts = {entity: 0 for entity in selected}
    tick = _now()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            with conn.cursor() as cur:
                for entity in selected:
                    cur.execute('SELECT record_id FROM app_records WHERE entity=%s AND deleted=FALSE ORDER BY updated_at ASC', (entity,))
                    ids = [str(row['record_id']) for row in (cur.fetchall() or [])]
                    counts[entity] = len(ids)
                    for record_id in ids:
                        tick += 1
                        cur.execute('UPDATE app_records SET deleted=TRUE, updated_at=%s WHERE entity=%s AND record_id=%s', (tick, entity, record_id))
            conn.commit()
    else:
        with RECORDS_LOCK:
            records = _load_local()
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


def validate_backup_records(records_by_entity):
    # These two categories were added after version 1 backups first shipped.
    required = set(ENTITY_FIELDS) - {'priceRules', 'lineDestinations'}
    if not isinstance(records_by_entity, dict) or not required.issubset(records_by_entity):
        raise ValueError('備份缺少資料分類，請使用完整匯出的備份檔。')
    if set(records_by_entity) - set(ENTITY_FIELDS):
        raise ValueError('此備份含有無法辨識的資料分類。')
    prepared = []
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
                if number in order_numbers:
                    raise ValueError(f'備份內工單編號「{number}」重複，第 {order_numbers[number]} 筆與第 {index + 1} 筆。')
                order_numbers[number] = index + 1
            payload = {key: value for key, value in row.items() if key != '_updatedAt'}
            # Validate serialization before touching either records or settings.
            json.dumps(payload, allow_nan=False)
            prepared.append((entity, record_id, {**payload, 'id': record_id}))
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
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cur.execute('SELECT state_json FROM app_state WHERE id=1')
            return _snapshot_postgres(cur, cur.fetchone()['state_json'])
    with RECORDS_LOCK, storage.LOCAL_FILE_LOCK:
        return _snapshot_local(_load_local(), storage.load_local_state_file())


def restore_records(records_by_entity, state_updates=None, request_id=None):
    ensure_record_storage()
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
                    cur.execute('LOCK TABLE app_records IN SHARE ROW EXCLUSIVE MODE')
                    cur.execute('SELECT MAX(updated_at) AS latest FROM app_records')
                    tick = max(tick, int((cur.fetchone() or {}).get('latest') or 0) + 1)
                    cur.execute('SELECT state_json, updated_at FROM app_state WHERE id=1 FOR UPDATE')
                    previous = cur.fetchone()
                    point_id = backup_archive.save(_snapshot_postgres(cur, previous['state_json']), cur, request_id)
                    cur.execute('SELECT entity, record_id FROM app_records WHERE entity = ANY(%s)', (selected,))
                    for row in cur.fetchall():
                        tick += 1
                        cur.execute('UPDATE app_records SET deleted=TRUE, updated_at=%s WHERE entity=%s AND record_id=%s', (tick, row['entity'], row['record_id']))
                    for entity, record_id, payload in prepared:
                        tick += 1
                        cur.execute('''INSERT INTO app_records(entity,record_id,data_json,updated_at,deleted)
                            VALUES (%s,%s,%s,%s,FALSE) ON CONFLICT(entity,record_id) DO UPDATE
                            SET data_json=EXCLUDED.data_json,updated_at=EXCLUDED.updated_at,deleted=FALSE''',
                            (entity, record_id, storage.Jsonb(payload), tick))
                        restored[entity] += 1
                    if state_updates is not None:
                        state_tick = max(tick, int(previous['updated_at']) + 1)
                        payload = {**previous['state_json'], **state_updates, 'syncTick': state_tick}
                        cur.execute('UPDATE app_state SET state_json=%s, updated_at=%s WHERE id=1', (storage.Jsonb(payload), state_tick))
    else:
        with RECORDS_LOCK, storage.LOCAL_FILE_LOCK:
            records = _load_local()
            tick = max([tick, *(int(row.get('updatedAt') or 0) + 1 for rows in records.values() for row in rows.values())])
            previous = storage.load_local_state_file()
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
        with storage.get_db_connection() as conn:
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
