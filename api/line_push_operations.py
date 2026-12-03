"""Remember which destinations LINE accepted for a manual push."""
import hashlib
import json
import time

from api import storage


def ensure_table(cur):
    cur.execute('''CREATE TABLE IF NOT EXISTS app_line_push_operations (
        operation_key TEXT PRIMARY KEY, expires_at BIGINT NOT NULL, progress JSONB NOT NULL
    )''')
    cur.execute('CREATE INDEX IF NOT EXISTS app_line_push_expiry ON app_line_push_operations(expires_at)')


def begin(owner, request_id, message, targets):
    key = hashlib.sha256(f'{owner}\0{request_id}'.encode()).hexdigest()
    template = {'digest': hashlib.sha256(message.encode()).hexdigest(), 'targets': dict.fromkeys(targets, 'pending')}
    now = int(time.time())
    expiry = now + 24 * 3600
    if storage.DATABASE_URL:
        from api.records import ensure_record_storage
        ensure_record_storage()
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute('DELETE FROM app_line_push_operations WHERE expires_at <= %s', (now,))
            cur.execute('INSERT INTO app_line_push_operations VALUES (%s, %s, %s) ON CONFLICT DO NOTHING',
                        (key, expiry, storage.Jsonb(template)))
            cur.execute('SELECT progress FROM app_line_push_operations WHERE operation_key=%s', (key,))
            return key, cur.fetchone()['progress']
    with storage.LOCAL_FILE_LOCK:
        path = storage.DATA_DIR / '.line-push-operations.json'
        rows = {key: value for key, value in _read(path).items() if value['expires'] > now}
        stored = rows.setdefault(key, {'expires': expiry, 'progress': template})
        _write(path, rows)
        return key, stored['progress']


def record(key, target, status):
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute('''UPDATE app_line_push_operations
                SET progress=jsonb_set(progress, ARRAY['targets', %s], to_jsonb(%s::text), FALSE)
                WHERE operation_key=%s AND progress->'targets'->>%s <> 'accepted' ''', (target, status, key, target))
        return
    with storage.LOCAL_FILE_LOCK:
        path = storage.DATA_DIR / '.line-push-operations.json'
        rows = _read(path)
        targets = rows[key]['progress']['targets']
        if targets.get(target) != 'accepted':
            targets[target] = status
            _write(path, rows)


def _read(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def _write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(rows), encoding='utf-8')
    temp.replace(path)
