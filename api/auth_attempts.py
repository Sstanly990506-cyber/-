"""Short backoff per credential scope and network peer. Never trust forwarded headers."""
import hashlib
import hmac
import json
import logging
import time
import uuid

from api import storage
from api.errors import ApiError


def _reserve(key, now):
    # Reserve before verification so simultaneous requests share the same budget.
    if storage.DATABASE_URL:
        from api.records import ensure_record_storage
        ensure_record_storage()
        with storage.get_db_connection() as conn, conn.cursor() as cur:
            cur.execute('DELETE FROM app_auth_attempts WHERE expires_at<=%s', (now,))
            cur.execute('''INSERT INTO app_auth_attempts AS a (scope, attempts, retry_at, expires_at)
                VALUES (%s,1,0,%s)
                ON CONFLICT(scope) DO UPDATE SET attempts=a.attempts+1,
                  retry_at=%s + CASE WHEN a.attempts<4 THEN 0 ELSE 1 << LEAST(a.attempts-4,5) END,
                  expires_at=EXCLUDED.expires_at
                WHERE a.retry_at<=%s RETURNING attempts''', (key,now+300,now,now))
            return (cur.fetchone() or {}).get('attempts')
    with storage.LOCAL_FILE_LOCK:
        rows = _read(now)
        attempts, retry, _ = rows.get(key, (0,0,0))
        if retry > now:
            return None
        delay = 0 if attempts < 4 else 1 << min(attempts-4,5)
        rows[key] = [attempts+1,now+delay,now+300]
        _write(rows)
        return attempts+1


def _read(now):
    path = storage.DATA_DIR / '.auth-attempts.json'
    rows = json.loads(path.read_text('utf8')) if path.exists() else {}
    return {k:v for k,v in rows.items() if v[2] > now}


def _write(rows):
    path = storage.DATA_DIR / '.auth-attempts.json'
    path.parent.mkdir(parents=True,exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(rows),encoding='utf8')
    temp.replace(path)


def _clear(key, count):
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn:
            conn.execute('DELETE FROM app_auth_attempts WHERE scope=%s AND attempts=%s',(key,count))
    else:
        with storage.LOCAL_FILE_LOCK:
            rows = _read(int(time.time()))
            if rows.get(key,[None])[0] == count:
                del rows[key]
                _write(rows)


def verify(kind, identity, peer, callback):
    # Direct, in-process callers have no HTTP peer.
    if peer is None:
        return callback()
    scope = json.dumps([kind,identity,peer]).encode()
    key = hmac.new(storage.SESSION_SECRET.encode(),scope,hashlib.sha256).hexdigest()
    count = _reserve(key,int(time.time()))
    if count is None:
        logging.getLogger(__name__).warning('auth limited action=%s request=%s',kind,uuid.uuid4())
        raise ApiError('嘗試次數過多，請稍後再試。',429)
    result = callback()
    if result:
        _clear(key,count)
    elif count >= 5:
        logging.getLogger(__name__).warning('auth failed action=%s request=%s',kind,uuid.uuid4())
    return result
