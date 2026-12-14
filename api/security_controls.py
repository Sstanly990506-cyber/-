"""Persistent session revocations and bounded authentication attempts.

PostgreSQL coordinates production instances; SQLite coordinates local workers.
No credentials, raw session tokens, account names or peer addresses are stored.
"""
import hashlib
import hmac
import logging
import sqlite3
import time
from contextlib import contextmanager

from api import storage
from api.errors import ApiError

WINDOW_SECONDS = 300
ACCOUNT_LIMIT = 10
PEER_LIMIT = 60
LOGGER = logging.getLogger(__name__)


def _key(kind, value):
    return hmac.new(storage.SESSION_SECRET.encode('utf-8'),
                    (kind + ':' + str(value)).encode('utf-8'), hashlib.sha256).hexdigest()


@contextmanager
def _connection():
    if storage.DATABASE_URL:
        storage.ensure_storage()
        with storage.get_db_connection() as conn:
            yield conn, '%s'
    else:
        storage.DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(storage.DATA_DIR / 'security-state.sqlite3', timeout=10)
        try:
            with conn:
                conn.execute('''CREATE TABLE IF NOT EXISTS app_security_state
                    (kind TEXT NOT NULL, key TEXT NOT NULL, expires BIGINT NOT NULL,
                     hits BIGINT NOT NULL DEFAULT 0, PRIMARY KEY(kind, key))''')
                yield conn, '?'
        finally:
            conn.close()


def revoked(session_id):
    key = _key('session', session_id)
    now = int(time.time())
    with _connection() as (conn, p):
        row = conn.execute(f'SELECT 1 FROM app_security_state WHERE kind={p} AND key={p} AND expires>{p}',
                           ('revoked', key, now)).fetchone()
        return row is not None


def revoke(session_id, expires):
    now = int(time.time())
    if expires <= now:
        return
    key = _key('session', session_id)
    with _connection() as (conn, p):
        conn.execute(f'DELETE FROM app_security_state WHERE expires<={p}', (now,))
        conn.execute(f'''INSERT INTO app_security_state(kind,key,expires,hits)
            VALUES ({p},{p},{p},0) ON CONFLICT(kind,key) DO UPDATE
            SET expires=CASE WHEN app_security_state.expires>excluded.expires
            THEN app_security_state.expires ELSE excluded.expires END''',
                     ('revoked', key, expires))


def check_attempt(kind, identity, peer):
    now = int(time.time())
    # Store only keyed digests; use a bounded, shared fixed window.
    account_key = _key(kind + ':account', identity)
    peer_key = _key(kind + ':peer', peer or 'unknown')
    allowed = True
    with _connection() as (conn, p):
        conn.execute(f'DELETE FROM app_security_state WHERE expires<={p}', (now,))
        for key, limit in ((account_key, ACCOUNT_LIMIT), (peer_key, PEER_LIMIT)):
            row = conn.execute(f'''INSERT INTO app_security_state(kind,key,expires,hits)
                VALUES ({p},{p},{p},1) ON CONFLICT(kind,key) DO UPDATE
                SET hits=app_security_state.hits+1
                RETURNING hits''', ('attempt', key, now + WINDOW_SECONDS)).fetchone()
            hits = row['hits'] if isinstance(row, dict) else row[0]
            allowed = allowed and hits <= limit
    if not allowed:
        LOGGER.warning('authentication rate limit kind=%s account=%s peer=%s',
                       kind, account_key[:16], peer_key[:16])
        raise ApiError('嘗試次數過多，請稍後再試。', 429, retryAfter=WINDOW_SECONDS)


def guarded_user_action(operation, token, payload, peer=None):
    """Apply the same rate limit to every real HTTP authentication entry."""
    action = payload.get('action') if isinstance(payload, dict) else None
    action = str(action or '').strip().lower()
    if peer is None or action not in {'login', 'verify_finance_password', 'verify_admin_password'}:
        return operation(token, payload)
    if action == 'login':
        identity = storage.normalize_username(str(payload.get('username') or '')[:256])
    else:
        account = storage.verify_session_token(token)
        if not account:
            raise ApiError('login required', 401)
        identity = account.get('id') or account.get('username')
    check_attempt(action, identity, peer)
    try:
        return operation(token, payload)
    except ApiError as error:
        if error.status in (401, 403):
            LOGGER.warning('authentication rejected kind=%s account=%s peer=%s',
                           action, _key(action, identity)[:16], _key(action, peer)[:16])
        raise
