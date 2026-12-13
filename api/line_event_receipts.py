"""Short-lived webhook leases. Store no message, destination or reply token."""
import hashlib
import json
import time
import uuid
from contextlib import contextmanager

from api import storage


def _change(key, owner, action):
    now = int(time.time())
    expires = now + (120 if action == 'claim' else 86400)
    if storage.DATABASE_URL:
        from api.records import ensure_record_storage
        ensure_record_storage()
        with storage.get_db_connection() as conn, conn.cursor() as cur:
            if action == 'claim':
                cur.execute('DELETE FROM app_line_receipts WHERE expires_at<=%s', (now,))
                cur.execute('''INSERT INTO app_line_receipts(event_hash, owner, expires_at)
                    VALUES (%s,%s,%s) ON CONFLICT DO NOTHING''', (key, owner, expires))
            elif action == 'finish':
                cur.execute('UPDATE app_line_receipts SET expires_at=%s WHERE event_hash=%s AND owner=%s',
                            (expires, key, owner))
            else:
                cur.execute('DELETE FROM app_line_receipts WHERE event_hash=%s AND owner=%s', (key, owner))
            return cur.rowcount == 1
    path = storage.DATA_DIR / '.line-receipts.json'
    with storage.LOCAL_FILE_LOCK:
        rows = json.loads(path.read_text('utf8')) if path.exists() else {}
        rows = {k:v for k,v in rows.items() if v[1] > now}
        if action == 'claim':
            if key in rows:
                return False
        elif rows.get(key, [None])[0] != owner:
            return False
        if action == 'release':
            del rows[key]
        else:
            rows[key] = [owner, expires]
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(rows), encoding='utf8')
        temp.replace(path)
        return True


@contextmanager
def claim(event_id):
    if not isinstance(event_id, str) or not event_id:
        yield True
        return
    key = hashlib.sha256(event_id.encode()).hexdigest()
    owner = uuid.uuid4().hex
    if not _change(key, owner, 'claim'):
        yield False
        return
    try:
        yield True
    except Exception:
        _change(key, owner, 'release')
        raise
    else:
        _change(key, owner, 'finish')
