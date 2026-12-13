"""Short-lived lookup of the orders displayed in a specific LINE reply."""
import hashlib
import json
import time

from api import storage

TTL_SECONDS = 24 * 60 * 60


def ensure_table(cur):
    cur.execute('''CREATE TABLE IF NOT EXISTS app_line_order_choices (
        reply_key TEXT PRIMARY KEY, expires_at BIGINT NOT NULL, context JSONB NOT NULL
    )''')
    cur.execute('CREATE INDEX IF NOT EXISTS app_line_order_choices_expiry ON app_line_order_choices(expires_at)')


def _key(destination_id, destination_type, message_id):
    return hashlib.sha256('\0'.join((destination_type, destination_id, message_id)).encode()).hexdigest()


def _path():
    return storage.DATA_DIR / '.line-order-choices.json'


def _read_local(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def remember(destination_id, destination_type, message_id, customer, order_ids, *, customer_id='', position=None):
    key = _key(destination_id, destination_type, message_id)
    now = int(time.time())
    context = {'customer': customer, 'orderIds': order_ids}
    if position:
        context['position'] = position
    if customer_id:
        context['customerId'] = customer_id
    if storage.DATABASE_URL:
        from api.records import ensure_record_storage
        ensure_record_storage()
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute('DELETE FROM app_line_order_choices WHERE expires_at <= %s', (now,))
            cur.execute('''INSERT INTO app_line_order_choices VALUES (%s, %s, %s)
                ON CONFLICT (reply_key) DO NOTHING''', (key, now + TTL_SECONDS, storage.Jsonb(context)))
    else:
        with storage.LOCAL_FILE_LOCK:
            path = _path()
            path.parent.mkdir(parents=True, exist_ok=True)
            rows = {k: v for k, v in _read_local(path).items() if v['expiry'] > now}
            rows.setdefault(key, {'expiry': now + TTL_SECONDS, 'context': context})
            temp = path.with_suffix('.tmp')
            temp.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
            temp.replace(path)


def lookup(destination_id, destination_type, message_id):
    key = _key(destination_id, destination_type, message_id)
    now = int(time.time())
    if storage.DATABASE_URL:
        from api.records import ensure_record_storage
        ensure_record_storage()
        with storage.get_db_connection() as conn, conn.cursor() as cur:
            cur.execute('SELECT context FROM app_line_order_choices WHERE reply_key = %s AND expires_at > %s', (key, now))
            row = cur.fetchone()
            return row['context'] if row else None
    with storage.LOCAL_FILE_LOCK:
        row = _read_local(_path()).get(key)
        return row['context'] if row and row['expiry'] > now else None
