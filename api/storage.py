import json
import os
import tempfile
import logging
import time
import uuid
import hashlib
import hmac
import secrets
import base64
from pathlib import Path
from threading import Lock, RLock
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

try:
    from psycopg import Error as PsycopgError
    from psycopg import connect
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
except ImportError:  # optional unless DATABASE_URL is configured
    PsycopgError = RuntimeError
    connect = None
    dict_row = None
    Jsonb = None

try:
    from psycopg_pool import ConnectionPool
except ImportError:  # Keep local JSON-only installations usable without PostgreSQL.
    ConnectionPool = None

DB_POOL_LOCK = Lock()
_db_pool = None
_db_pool_url = None
_db_pool_pid = None
_read_pool = None

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = (
    Path(tempfile.gettempdir()) / 'gloss-app-data'
    if os.environ.get('VERCEL')
    else (BASE_DIR.parent / '.gloss-app-data').resolve()
)
DATA_DIR = Path(os.environ.get('APP_DATA_DIR') or DEFAULT_DATA_DIR).expanduser().resolve()
LOCAL_STATE_PATH = DATA_DIR / 'app_state.json'
LOCAL_USERS_PATH = DATA_DIR / 'users.json'
LOCAL_SECRETS_PATH = DATA_DIR / 'secrets.json'
DATABASE_URL = os.environ.get('DATABASE_URL', '').strip()

DEFAULT_APP_STATE = {
    'glossOptions': ['PVA光', 'PVB光/油', '耐磨', '壓光', '其他'],
    'customers': [],
    'orders': [],
    'audits': [],
    'receivables': [],
    'payables': [],
    'priceRules': [],
    'systemEvents': [],
    'settings': None,
    'inventoryItems': [],
    'lineDestinations': [],
    'syncTick': 0,
}

BUILTIN_ACCOUNTS = [
    {'username': 'admin', 'password_env': 'INIT_ADMIN_PASSWORD', 'role': 'admin', 'display': '系統管理員'},
    {'username': 'ops', 'password_env': 'INIT_OPS_PASSWORD', 'role': 'ops', 'display': '作業主管'},
    {'username': 'finance', 'password_env': 'INIT_FINANCE_PASSWORD', 'role': 'finance', 'display': '財務主管'},
    {'username': 'audit', 'password_env': 'INIT_AUDIT_PASSWORD', 'role': 'audit', 'display': '稽核主管'},
]

MODULE_VIEW_IDS = (
    'ordersView',
    'customersView',
    'tripsView',
    'opsCenterView',
    'inventoryView',
    'notificationsView',
    'financeView',
    'auditView',
)
ROLE_DEFAULT_ALLOWED_VIEWS = {
    'admin': list(MODULE_VIEW_IDS),
    'ops': ['ordersView', 'customersView', 'tripsView', 'opsCenterView', 'inventoryView', 'notificationsView'],
    'finance': ['financeView', 'notificationsView'],
    'audit': ['auditView', 'notificationsView'],
    'driver': ['tripsView'],
    'viewer': ['notificationsView'],
}
VALID_ROLES = set(ROLE_DEFAULT_ALLOWED_VIEWS)

DB_INIT_LOCK = Lock()
DB_INITIALIZED = False
STORAGE_READY = False
STORAGE_INITIALIZING = False
STORAGE_INIT_LOCK = RLock()
LOCAL_FILE_LOCK = Lock()
USERS_FILE_LOCK = Lock()
RUNTIME_BOOTSTRAP_PASSWORDS = {}


def _production_mode() -> bool:
    markers = {name: os.environ.get(name, '').strip().lower()
               for name in ('APP_ENV', 'VERCEL_ENV', 'VERCEL_TARGET_ENV')}
    if any(value in {'production', 'prod'} for value in markers.values()):
        return True
    # Missing platform metadata must not turn a hosted deployment into local mode.
    return (os.environ.get('VERCEL', '').strip().lower() in {'1', 'true'}
            and markers['VERCEL_ENV'] not in {'development', 'preview'})


def _validate_production_config(configured: str | None) -> None:
    ensure_psycopg_available()
    from psycopg.conninfo import conninfo_to_dict

    # Parse with the same driver and options used at runtime. Do not open a connection.
    try:
        url = normalize_database_url(DATABASE_URL)
        params = conninfo_to_dict(url)
        if not any(params.get(k) for k in ('host', 'hostaddr', 'dbname')):
            raise ValueError
        for port in params.get('port', '').split(','):
            if port and not (port.isascii() and port.isdigit() and 1 <= int(port) <= 65535):
                raise ValueError
    except (ValueError, RuntimeError, PsycopgError):
        # Parser diagnostics can contain part of the connection string.
        raise RuntimeError('正式環境需要有效的 PostgreSQL DATABASE_URL。') from None

    key = (configured or '').strip()
    # Reject obvious repetition and direct reuse. Entropy depends on key generation.
    reused = (DATABASE_URL, url, params.get('password'), hashlib.sha256(DATABASE_URL.encode()).hexdigest())
    if len(key.encode('utf-8')) < 32 or key in reused or key in (key + key)[1:-1]:
        raise RuntimeError('正式環境需要獨立產生、至少 32 位元組的隨機 APP_SESSION_SECRET。')


def resolve_session_secret() -> tuple[str, str]:
    configured = os.environ.get('APP_SESSION_SECRET') or os.environ.get('SESSION_SECRET')
    if _production_mode():
        _validate_production_config(configured)
    if configured:
        return configured, 'environment'
    if DATABASE_URL:
        return hashlib.sha256(DATABASE_URL.encode('utf-8')).hexdigest(), 'database-derived'
    return secrets.token_urlsafe(32), 'runtime-random'


def get_storage_mode() -> str:
    return 'postgresql' if DATABASE_URL else 'local-json'


def normalize_database_url(url: str) -> str:
    if not url:
        raise RuntimeError('DATABASE_URL 未設定，無法連線到 PostgreSQL')
    parsed = urlparse(url)
    if parsed.scheme not in {'postgres', 'postgresql'}:
        raise RuntimeError('DATABASE_URL 必須是 PostgreSQL 連線字串')
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query.setdefault('sslmode', 'require')
    query.setdefault('connect_timeout', '8')
    return urlunparse(parsed._replace(query=urlencode(query)))


def ensure_psycopg_available():
    if connect is None or dict_row is None or Jsonb is None:
        raise RuntimeError('已設定 DATABASE_URL，但系統未安裝 psycopg；請先安裝 requirements.txt 內的套件。')


SESSION_SECRET, SESSION_SECRET_SOURCE = resolve_session_secret()
SESSION_TTL_SECONDS = int(os.environ.get('APP_SESSION_TTL_SECONDS') or 12 * 60 * 60)


def get_db_connection():
    global _db_pool, _db_pool_url, _db_pool_pid
    ensure_psycopg_available()
    url = normalize_database_url(DATABASE_URL)
    if ConnectionPool is None:
        return connect(url, row_factory=dict_row)
    # Reuse authenticated TLS connections in a warm server process. Pool context
    # managers commit/rollback before returning a connection, keeping requests
    # isolated. Check idle connections before use; never replay a failed write.
    with DB_POOL_LOCK:
        pid = os.getpid()
        if _db_pool is None or _db_pool_url != url or _db_pool_pid != pid:
            if _db_pool is not None and _db_pool_pid == pid:
                _db_pool.close()
            _db_pool = ConnectionPool(
                conninfo=url, kwargs={'row_factory': dict_row},
                min_size=0, max_size=4, timeout=10, open=True,
                max_idle=60, max_lifetime=300, reconnect_timeout=8,
                check=ConnectionPool.check_connection,
            )
            _db_pool_url, _db_pool_pid = url, pid
        pool = _db_pool
    return pool.connection()


def get_read_connection():
    """Keep long list reads from taking all the primary database write connections."""
    global _read_pool
    ensure_psycopg_available()
    url = normalize_database_url(DATABASE_URL)
    if ConnectionPool is None:
        connection = connect(url, row_factory=dict_row)
        connection.read_only = True
        return connection
    with DB_POOL_LOCK:
        pid = os.getpid()
        if _read_pool is None or _read_pool[1:] != (url, pid):
            if _read_pool and _read_pool[2] == pid:
                _read_pool[0].close()
            pool = ConnectionPool(
                conninfo=url, kwargs={'row_factory': dict_row},
                min_size=0, max_size=2, timeout=10, open=True,
                max_idle=60, max_lifetime=300, reconnect_timeout=8,
                check=ConnectionPool.check_connection, configure=_configure_read_connection,
            )
            _read_pool = (pool, url, pid)
        return _read_pool[0].connection()


def _configure_read_connection(connection):
    connection.read_only = True


def normalize_username(username: str) -> str:
    return str(username or '').strip().lower()


# Activate stronger writes only after every worker can read both formats.
PASSWORD_ROUNDS = 600000 if os.getenv('APP_PBKDF2_ROUNDS') == '600000' else 120000


def hash_password(password: str, salt_hex: str | None = None, *, rounds=None) -> str:
    rounds = rounds or PASSWORD_ROUNDS
    normalized = str(password or '')
    salt = bytes.fromhex(salt_hex) if salt_hex else os.urandom(16)
    digest = hashlib.pbkdf2_hmac('sha256', normalized.encode('utf-8'), salt, rounds)
    return f'pbkdf2_sha256${rounds}${salt.hex()}${digest.hex()}'


def verify_password(password: str, encoded: str) -> bool:
    value = str(encoded or '')
    if value.startswith('pbkdf2_sha256$'):
        try:
            _, rounds, salt_hex, expected = value.split('$', 3)
            if rounds not in ('120000', '600000') or not salt_hex or not expected.isascii():
                return False
            candidate = hash_password(password, salt_hex, rounds=int(rounds)).split('$', 3)[-1]
            return hmac.compare_digest(candidate, expected)
        except ValueError:
            return False
    return bool(value) and hmac.compare_digest(str(password or '').encode(), value.encode())


def normalize_allowed_views(value, role: str = 'viewer') -> list[str]:
    role_key = str(role or 'viewer').strip() or 'viewer'
    if isinstance(value, str):
        source = [part.strip() for part in value.split(',')]
    elif isinstance(value, (list, tuple, set)):
        source = list(value)
    else:
        source = ROLE_DEFAULT_ALLOWED_VIEWS.get(role_key, ROLE_DEFAULT_ALLOWED_VIEWS['viewer'])
    allowed = []
    seen = set()
    for view_id in source:
        key = str(view_id or '').strip()
        if key in MODULE_VIEW_IDS and key not in seen:
            allowed.append(key)
            seen.add(key)
    return allowed


def sanitize_account_public(user: dict) -> dict:
    role = user.get('role') or 'viewer'
    return {
        'id': user.get('id') or '',
        'username': user.get('username') or '',
        'display': user.get('display') or user.get('username') or '',
        'role': role,
        'allowedViews': normalize_allowed_views(user.get('allowedViews'), role),
        'createdAt': user.get('createdAt') or '',
    }

def account_for_permissions(user):
    return {**sanitize_account_public(user), 'accountVersion': _session_revision(user)}

class AccountConflict(ValueError):
    pass

def _user_from_db(row):
    return {'id':row['id'], 'username':row['username'], 'usernameKey':row['username_key'],
            'password':row['password_hash'], 'display':row['display_name'], 'role':row['role'],
            'allowedViews':row['allowed_views'], 'createdAt':row['created_at'], 'source':row['source'],
            'sessionVersion':row['session_version'] or ''}

def update_user_permissions(user_id, username, role, allowed_views, expected):
    ensure_storage()
    if not isinstance(expected, str) or len(expected) != 64 or not expected.isascii():
        raise AccountConflict('畫面版本已過期，請先刷新帳號後再儲存。')
    def change(user):
        if not hmac.compare_digest(expected, _session_revision(user)):
            raise AccountConflict('帳號權限已被更新，請先刷新帳號並核對後再儲存。')
        new_role = role or user['role']
        new_views = normalize_allowed_views(allowed_views, new_role)
        if new_role != user['role'] or new_views != user['allowedViews']:
            user['role'], user['allowedViews'] = new_role, new_views
            user['sessionVersion'] = str(uuid.uuid4())
        return user
    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute('SELECT id, username, username_key, password_hash, display_name, role, created_at, source, allowed_views, session_version FROM app_users WHERE (%s<>\'\' AND id=%s) OR (%s=\'\' AND username_key=%s) FOR UPDATE', (user_id, user_id, user_id, username))
                    row = cur.fetchone()
                    if not row: return None
                    user = change(_user_from_db(row))
                    cur.execute('UPDATE app_users SET role=%s, allowed_views=%s, session_version=%s WHERE id=%s', (user['role'], Jsonb(user['allowedViews']), user['sessionVersion'], user['id']))
        return account_for_permissions(user)
    with USERS_FILE_LOCK:
        users = load_users_local_file()
        user = next((u for u in users if (u['id']==user_id if user_id else bool(username) and u['usernameKey']==username)), None)
        if not user: return None
        change(user)
        write_users_local_file(users)
        return account_for_permissions(user)


def normalize_user_record(user: dict, source: str = 'legacy-import') -> dict | None:
    username = str((user or {}).get('username') or '').strip()
    password = str((user or {}).get('password') or '')
    if not username or not password:
        return None

    encoded = password if password.startswith('pbkdf2_sha256$') else hash_password(password)
    return {
        'id': str((user or {}).get('id') or uuid.uuid4()),
        'username': username,
        'usernameKey': normalize_username(username),
        'password': encoded,
        'display': str((user or {}).get('display') or username).strip() or username,
        'role': str((user or {}).get('role') or 'viewer').strip() or 'viewer',
        'allowedViews': normalize_allowed_views((user or {}).get('allowedViews'), (user or {}).get('role') or 'viewer'),
        'createdAt': str((user or {}).get('createdAt') or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())),
        'source': str((user or {}).get('source') or source),
        'sessionVersion': str((user or {}).get('sessionVersion') or ''),
    }


def ensure_postgres_storage():
    global DB_INITIALIZED
    ensure_psycopg_available()
    if DB_INITIALIZED:
        return
    with DB_INIT_LOCK:
        if DB_INITIALIZED:
            return
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                # These schema statements have no parameters and belong to the
                # same transaction. Sending them together avoids four extra
                # database round trips whenever a server process starts cold.
                cur.execute('''
                    CREATE TABLE IF NOT EXISTS app_state (
                        id SMALLINT PRIMARY KEY CHECK (id = 1),
                        state_json JSONB NOT NULL,
                        updated_at BIGINT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS app_users (
                        id TEXT PRIMARY KEY,
                        username TEXT NOT NULL UNIQUE,
                        username_key TEXT NOT NULL UNIQUE,
                        password_hash TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        role TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        source TEXT NOT NULL
                    );
                    ALTER TABLE app_users ADD COLUMN IF NOT EXISTS allowed_views JSONB;
                    ALTER TABLE app_users ADD COLUMN IF NOT EXISTS session_version TEXT NOT NULL DEFAULT '';
                    CREATE TABLE IF NOT EXISTS app_secrets (
                        secret_key TEXT PRIMARY KEY,
                        secret_hash TEXT NOT NULL,
                        updated_at BIGINT NOT NULL
                    );
                ''')
                cur.execute(
                    '''
                    INSERT INTO app_state (id, state_json, updated_at)
                    VALUES (1, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    ''',
                    (Jsonb(DEFAULT_APP_STATE), 0),
                )
            conn.commit()
        DB_INITIALIZED = True


def build_default_local_state():
    payload = dict(DEFAULT_APP_STATE)
    payload['serverUpdatedAt'] = 0
    return payload


def write_local_state_file(payload):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = LOCAL_STATE_PATH.with_suffix('.tmp')
    temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    temp_path.replace(LOCAL_STATE_PATH)


def load_local_state_file():
    if not LOCAL_STATE_PATH.exists():
        payload = build_default_local_state()
        write_local_state_file(payload)
        return payload

    try:
        payload = json.loads(LOCAL_STATE_PATH.read_text(encoding='utf-8-sig'))
    except (OSError, json.JSONDecodeError):
        broken_path = LOCAL_STATE_PATH.with_name(f"app_state.broken-{int(time.time())}.json")
        try:
            LOCAL_STATE_PATH.replace(broken_path)
        except OSError:
            pass
        payload = build_default_local_state()
        write_local_state_file(payload)
        return payload

    if not isinstance(payload, dict):
        payload = build_default_local_state()
        write_local_state_file(payload)
        return payload

    normalized = dict(DEFAULT_APP_STATE)
    normalized.update(payload)
    normalized['serverUpdatedAt'] = int(payload.get('serverUpdatedAt') or payload.get('syncTick') or 0)
    normalized.pop('users', None)
    return normalized


def ensure_local_storage():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not LOCAL_STATE_PATH.exists():
        write_local_state_file(build_default_local_state())


def load_users_local_file():
    if not LOCAL_USERS_PATH.exists():
        return []
    try:
        payload = json.loads(LOCAL_USERS_PATH.read_text(encoding='utf-8-sig'))
    except (OSError, json.JSONDecodeError):
        broken_path = LOCAL_USERS_PATH.with_name(f"users.broken-{int(time.time())}.json")
        try:
            LOCAL_USERS_PATH.replace(broken_path)
        except OSError:
            pass
        return []
    if not isinstance(payload, list):
        return []
    users = []
    for item in payload:
        normalized = normalize_user_record(item)
        if normalized:
            users.append(normalized)
    return users


def write_users_local_file(users):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp_path = LOCAL_USERS_PATH.with_suffix('.tmp')
    temp_path.write_text(json.dumps(users, ensure_ascii=False, indent=2), encoding='utf-8')
    temp_path.replace(LOCAL_USERS_PATH)


def read_users():
    ensure_storage()
    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    '''
                    SELECT id, username, username_key, password_hash, display_name, role, created_at, source, allowed_views, session_version
                    FROM app_users
                    ORDER BY created_at DESC
                    '''
                )
                rows = cur.fetchall() or []
        return [
            {
                'id': row.get('id'),
                'username': row.get('username'),
                'usernameKey': row.get('username_key'),
                'password': row.get('password_hash'),
                'display': row.get('display_name'),
                'role': row.get('role'),
                'allowedViews': row.get('allowed_views'),
                'sessionVersion': row.get('session_version') or '',
                'createdAt': row.get('created_at'),
                'source': row.get('source'),
            }
            for row in rows
        ]

    with USERS_FILE_LOCK:
        return load_users_local_file()


def write_users(users):
    ensure_storage()
    existing={user['id']:user for user in read_users()}
    for user in users:
        previous=existing.get(user['id'])
        credential_fields=('username','password','role','allowedViews')
        changed=not previous or any(previous.get(field) != user.get(field) for field in credential_fields)
        user['sessionVersion']=str(uuid.uuid4()) if changed else previous.get('sessionVersion') or ''
    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute('DELETE FROM app_users')
                    for user in users:
                        cur.execute(
                            '''
                            INSERT INTO app_users (id, username, username_key, password_hash, display_name, role, created_at, source, allowed_views, session_version)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ''',
                            (
                                user['id'],
                                user['username'],
                                user['usernameKey'],
                                user['password'],
                                user['display'],
                                user['role'],
                                user['createdAt'],
                                user['source'],
                                Jsonb(normalize_allowed_views(user.get('allowedViews'), user.get('role'))),
                                user['sessionVersion'],
                            ),
                        )
            conn.commit()
        return

    with USERS_FILE_LOCK:
        write_users_local_file(users)



def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


def _b64url_decode(value: str) -> bytes:
    padding = '=' * (-len(value) % 4)
    return base64.urlsafe_b64decode((value + padding).encode('ascii'))


def _finance_revision():
    value = read_secret_hash('finance_module_password') or os.environ.get('FINANCE_MODULE_PASSWORD') or os.environ.get('INIT_FINANCE_PASSWORD') or ''
    return hmac.new(SESSION_SECRET.encode('utf-8'), str(value).encode('utf-8'), hashlib.sha256).hexdigest()


def _session_revision(user):
    fields = {key: user.get(key) for key in ('id', 'username', 'password', 'role', 'allowedViews')}
    fields['sessionVersion'] = user.get('sessionVersion') or ''
    encoded = json.dumps(fields, sort_keys=True, ensure_ascii=False).encode('utf-8')
    return hmac.new(SESSION_SECRET.encode('utf-8'), encoded, hashlib.sha256).hexdigest()


def _session_user(username):
    if DATABASE_URL:
        ensure_storage()
        with get_db_connection() as conn, conn.cursor() as cur:
            cur.execute('SELECT * FROM app_users WHERE username_key=%s', (normalize_username(username),))
            row = cur.fetchone()
            return _user_from_db(row) if row else None
    return next((user for user in read_users() if normalize_username(user.get('username')) == normalize_username(username)), None)


def create_session_token(account: dict, *, finance_unlocked=False) -> str:
    user = _session_user(account.get('username'))
    if not user:
        raise ValueError('account no longer exists')
    return _create_session_token_for_user(user, finance_unlocked=finance_unlocked)


def _create_session_token_for_user(user: dict, *, finance_unlocked=False) -> str:
    """Issue a token using an internally obtained, authenticated user snapshot."""
    now = int(time.time())
    payload = {
        'sub': user.get('username') or '',
        'revision': _session_revision(user),
        'financeUntil': now + 15 * 60 if finance_unlocked else 0,
        'financeRevision': _finance_revision() if finance_unlocked else '',
        'display': user.get('display') or user.get('username') or '',
        'role': user.get('role') or 'viewer',
        'allowedViews': normalize_allowed_views(user.get('allowedViews'), user.get('role') or 'viewer'),
        'iat': now,
        'exp': now + SESSION_TTL_SECONDS,
    }
    body = _b64url_encode(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    signature = hmac.new(SESSION_SECRET.encode('utf-8'), body.encode('ascii'), hashlib.sha256).digest()
    return f'{body}.{_b64url_encode(signature)}'


def verify_session_token(token: str) -> dict | None:
    value = str(token or '').strip()
    if not value or '.' not in value:
        return None
    body, signature = value.rsplit('.', 1)
    expected = _b64url_encode(hmac.new(SESSION_SECRET.encode('utf-8'), body.encode('ascii'), hashlib.sha256).digest())
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_b64url_decode(body).decode('utf-8'))
    except Exception:
        return None
    try:
        if int(payload.get('exp') or 0) <= int(time.time()):
            return None
    except (ValueError, TypeError):
        return None
    username = normalize_username(payload.get('sub') or '')
    if not username:
        return None
    user = _session_user(username)
    if not user or not hmac.compare_digest(str(payload.get('revision') or ''), _session_revision(user)):
        return None
    finance_until = payload.get('financeUntil') or 0
    if finance_until and payload.get('financeRevision') != _finance_revision():
        finance_until = 0
    return {
        'id': user.get('id') or '',
        'financeUntil': finance_until,
        'username': username,
        'display': str(payload.get('display') or username),
        'role': str(payload.get('role') or 'viewer'),
        'allowedViews': normalize_allowed_views(payload.get('allowedViews'), payload.get('role') or 'viewer'),
        'createdAt': '',
    }


def can_access_field(role: str, field: str) -> bool:
    role = role or 'viewer'
    base_fields = {'glossOptions', 'customers', 'orders', 'systemEvents', 'inventoryItems', 'syncTick', 'serverUpdatedAt'}
    if role == 'admin':
        return True
    if field in base_fields:
        return True
    if role == 'finance' and field in {'receivables', 'payables'}:
        return True
    if role == 'ops' and field == 'priceRules':
        return True
    if role == 'audit' and field == 'audits':
        return True
    return False


def filter_state_for_role(state: dict, role: str) -> dict:
    payload = dict(DEFAULT_APP_STATE)
    for field in DEFAULT_APP_STATE:
        if field == 'settings':
            payload[field] = state.get(field) if role == 'admin' else None
        elif can_access_field(role, field):
            payload[field] = state.get(field, payload[field])
        else:
            payload[field] = [] if isinstance(payload[field], list) else payload[field]
    payload['syncTick'] = state.get('syncTick') or state.get('serverUpdatedAt') or 0
    payload['serverUpdatedAt'] = state.get('serverUpdatedAt') or payload['syncTick']
    return payload


def merge_state_for_role(current: dict, incoming: dict, role: str) -> dict:
    merged = dict(current)
    for field in DEFAULT_APP_STATE:
        if field in {'syncTick'}:
            continue
        if field == 'settings':
            if role == 'admin' and field in incoming:
                merged[field] = incoming[field]
            continue
        if field in incoming and can_access_field(role, field):
            merged[field] = incoming[field]
    if 'syncTick' in incoming:
        merged['syncTick'] = incoming['syncTick']
    return merged



def get_environment_status() -> dict:
    return {
        'hasDatabaseUrl': bool(DATABASE_URL),
        'dataDir': str(DATA_DIR),
        'isVercel': bool(os.environ.get('VERCEL')),
        'hasStableSessionSecret': SESSION_SECRET_SOURCE != 'runtime-random',
        'sessionSecretSource': SESSION_SECRET_SOURCE,
        'hasFinanceModulePassword': bool(os.environ.get('FINANCE_MODULE_PASSWORD') or os.environ.get('INIT_FINANCE_PASSWORD')),
        'hasInitialAdminPassword': bool(os.environ.get('INIT_ADMIN_PASSWORD')),
        'hasInitialOpsPassword': bool(os.environ.get('INIT_OPS_PASSWORD')),
        'hasInitialFinancePassword': bool(os.environ.get('INIT_FINANCE_PASSWORD')),
        'hasInitialAuditPassword': bool(os.environ.get('INIT_AUDIT_PASSWORD')),
    }


def read_secret_hash(secret_key: str) -> str:
    ensure_storage()
    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT secret_hash FROM app_secrets WHERE secret_key = %s', (secret_key,))
                row = cur.fetchone() or {}
        return str(row.get('secret_hash') or '')
    with USERS_FILE_LOCK:
        if not LOCAL_SECRETS_PATH.exists():
            return ''
        try:
            payload = json.loads(LOCAL_SECRETS_PATH.read_text(encoding='utf-8-sig'))
        except (OSError, json.JSONDecodeError):
            return ''
        return str((payload if isinstance(payload, dict) else {}).get(secret_key) or '')


def write_secret_hash(secret_key: str, secret_hash: str):
    ensure_storage()
    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    '''INSERT INTO app_secrets(secret_key, secret_hash, updated_at) VALUES (%s, %s, %s)
                       ON CONFLICT(secret_key) DO UPDATE SET secret_hash=EXCLUDED.secret_hash, updated_at=EXCLUDED.updated_at''',
                    (secret_key, secret_hash, int(time.time() * 1000)),
                )
            conn.commit()
        return
    with USERS_FILE_LOCK:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            payload = json.loads(LOCAL_SECRETS_PATH.read_text(encoding='utf-8-sig')) if LOCAL_SECRETS_PATH.exists() else {}
        except (OSError, json.JSONDecodeError):
            payload = {}
        payload = payload if isinstance(payload, dict) else {}
        payload[secret_key] = secret_hash
        temp_path = LOCAL_SECRETS_PATH.with_suffix('.tmp')
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        temp_path.replace(LOCAL_SECRETS_PATH)


def verify_finance_module_password(password: str) -> bool:
    stored = read_secret_hash('finance_module_password')
    if stored:
        return verify_password(password, stored)
    configured = os.environ.get('FINANCE_MODULE_PASSWORD') or os.environ.get('INIT_FINANCE_PASSWORD') or ''
    return bool(configured) and hmac.compare_digest(str(password or ''), configured)


def change_finance_module_password(password: str):
    value = str(password or '')
    if len(value) < 8:
        raise ValueError('finance password must be at least 8 characters')
    write_secret_hash('finance_module_password', hash_password(value))
    if not verify_finance_module_password(value):
        raise RuntimeError('finance password was not saved')

def get_bootstrap_password(account: dict) -> str:
    env_key = str(account.get('password_env') or '').strip()
    if env_key:
        configured = os.environ.get(env_key, '').strip()
        if configured:
            return configured
    username = str(account.get('username') or 'user')
    cached = RUNTIME_BOOTSTRAP_PASSWORDS.get(username)
    if cached:
        return cached
    generated = secrets.token_urlsafe(12)
    RUNTIME_BOOTSTRAP_PASSWORDS[username] = generated
    print('[WARN] 初始化帳號尚未配置登入方式；臨時密碼不會輸出至紀錄。')
    return generated

def ensure_builtin_users():
    existing = read_users()
    existing_keys = {u['usernameKey'] for u in existing}
    for builtin in BUILTIN_ACCOUNTS:
        key = normalize_username(builtin['username'])
        if key in existing_keys:
            continue
        candidate = normalize_user_record({
            'id': str(uuid.uuid4()),
            'username': builtin['username'],
            'password': get_bootstrap_password(builtin),
            'display': builtin['display'],
            'role': builtin['role'],
            'createdAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'source': 'builtin',
        }, source='builtin')
        insert_user(candidate, ignore_existing=True)
        existing_keys.add(key)


def migrate_legacy_users_once():
    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute('SELECT state_json FROM app_state WHERE id = 1 FOR UPDATE')
                    row = cur.fetchone() or {}
                    state_json = row.get('state_json') or {}
                    state_json = state_json if isinstance(state_json, dict) else json.loads(state_json)
                    legacy_users = state_json.get('users') if isinstance(state_json.get('users'), list) else []
                    if legacy_users:
                        for legacy in legacy_users:
                            normalized = normalize_user_record(legacy)
                            if not normalized:
                                continue
                            cur.execute(
                                '''
                                INSERT INTO app_users (id, username, username_key, password_hash, display_name, role, created_at, source, allowed_views)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                                ON CONFLICT (username_key) DO NOTHING
                                ''',
                                (
                                    normalized['id'],
                                    normalized['username'],
                                    normalized['usernameKey'],
                                    normalized['password'],
                                    normalized['display'],
                                    normalized['role'],
                                    normalized['createdAt'],
                                    'legacy-import',
                                    Jsonb(normalized['allowedViews']),
                                ),
                            )
                    if 'users' in state_json:
                        state_json.pop('users', None)
                        cur.execute('UPDATE app_state SET state_json = %s WHERE id = 1', (Jsonb(state_json),))
            conn.commit()
        return

    with LOCAL_FILE_LOCK:
        if LOCAL_STATE_PATH.exists():
            try:
                raw_state = json.loads(LOCAL_STATE_PATH.read_text(encoding='utf-8-sig'))
            except (OSError, json.JSONDecodeError):
                raw_state = {}
        else:
            raw_state = {}

        local_state = load_local_state_file()
        legacy_users = raw_state.get('users') if isinstance(raw_state, dict) and isinstance(raw_state.get('users'), list) else []
        if legacy_users:
            with USERS_FILE_LOCK:
                users = load_users_local_file()
                user_keys = {u['usernameKey'] for u in users}
                for legacy in legacy_users:
                    normalized = normalize_user_record(legacy)
                    if not normalized or normalized['usernameKey'] in user_keys:
                        continue
                    normalized['source'] = 'legacy-import'
                    users.append(normalized)
                    user_keys.add(normalized['usernameKey'])
                write_users_local_file(users)
        if isinstance(raw_state, dict) and 'users' in raw_state:
            local_state.pop('users', None)
            write_local_state_file(local_state)


def insert_user(user, ignore_existing=False):
    ensure_storage()
    user['sessionVersion'] = str(uuid.uuid4())
    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute('''INSERT INTO app_users (id,username,username_key,password_hash,display_name,role,created_at,source,allowed_views,session_version)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (username_key) DO NOTHING RETURNING id''',
                        (user['id'],user['username'],user['usernameKey'],user['password'],user['display'],user['role'],user['createdAt'],user['source'],Jsonb(user['allowedViews']),user['sessionVersion']))
                    inserted = cur.fetchone() is not None
    else:
        with USERS_FILE_LOCK:
            users = load_users_local_file()
            inserted = not any(u['usernameKey'] == user['usernameKey'] for u in users)
            if inserted:
                users.append(user)
                write_users_local_file(users)
    if not inserted and not ignore_existing:
        raise ValueError('username already exists')
    return inserted

def register_user(username: str, password: str, display: str, role: str = 'viewer', source: str = 'register', allowed_views=None):
    normalized = normalize_user_record(
        {
            'id': str(uuid.uuid4()),
            'username': username,
            'password': password,
            'display': display,
            'role': role,
            'allowedViews': allowed_views,
            'createdAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'source': source,
        },
        source=source,
    )
    if not normalized:
        raise ValueError('invalid user payload')

    insert_user(normalized)
    return account_for_permissions(normalized)


def _authenticate_user_record(username: str, password: str, *, include_state=False):
    key = normalize_username(username)
    if not key:
        return None
    if DATABASE_URL:
        ensure_storage()
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                if include_state:
                    # Read credentials and login configuration in one database
                    # round trip, from the same PostgreSQL snapshot. The state
                    # is never exposed until after password verification.
                    cur.execute('''SELECT u.id, u.username, u.username_key, u.password_hash,
                        u.display_name, u.role, u.created_at, u.source, u.allowed_views,
                        u.session_version, s.state_json AS login_state_json,
                        s.updated_at AS login_state_updated_at
                        FROM app_users AS u LEFT JOIN app_state AS s ON s.id = 1
                        WHERE u.username_key = %s LIMIT 1''', (key,))
                else:
                    cur.execute('''SELECT id, username, username_key, password_hash, display_name,
                        role, created_at, source, allowed_views, session_version
                        FROM app_users WHERE username_key = %s LIMIT 1''', (key,))
                row = cur.fetchone()
        if not row or not verify_password(password, row.get('password_hash') or ''):
            return None
        prior = row['password_hash']
        if not prior.startswith('pbkdf2_sha256$') or (PASSWORD_ROUNDS == 600000 and prior.startswith('pbkdf2_sha256$120000$')):
            replacement = hash_password(password)
            # Never replace credentials changed during verification.
            with get_db_connection() as conn, conn.cursor() as cur:
                cur.execute('UPDATE app_users SET password_hash=%s WHERE id=%s AND password_hash=%s',
                            (replacement, row['id'], prior))
                if cur.rowcount != 1:
                    return None
            row = {**row, 'password_hash': replacement}
        user = _user_from_db(row)
        if not include_state:
            return user
        raw_state = row.get('login_state_json')
        if raw_state is None:
            raise RuntimeError('設定資料不存在')
        state = dict(raw_state) if isinstance(raw_state, dict) else json.loads(raw_state)
        state.pop('users', None)
        state['serverUpdatedAt'] = int(row.get('login_state_updated_at') or 0)
        return user, state
    users = read_users()
    for user in users:
        if user['usernameKey'] != key:
            continue
        if verify_password(password, user['password']):
            return (user, read_state()) if include_state else user
        return None
    return None


def authenticate_user(username: str, password: str):
    user = _authenticate_user_record(username, password)
    return sanitize_account_public(user) if user else None


def authenticate_user_with_session(username: str, password: str, *, include_state=False):
    result = _authenticate_user_record(username, password, include_state=include_state)
    if not result:
        return None
    user, state = result if include_state else (result, None)
    # If credentials change after verification, this snapshot produces an old
    # revision; verification of subsequent requests will reject the token.
    authenticated = (sanitize_account_public(user), _create_session_token_for_user(user))
    return (*authenticated, state) if include_state else authenticated


def _existing_installation_ready():
    """Read-only shortcut for a current installation. Older schemas fall back to setup."""
    global DB_INITIALIZED
    start = time.perf_counter()
    try:
        with get_db_connection() as conn, conn.cursor() as cur:
            checked_out = time.perf_counter()
            cur.execute("""SELECT
                coalesce(state_json->'users', '[]'::jsonb) = '[]'::jsonb AS migrated,
                to_regclass('app_secrets') IS NOT NULL AS secrets,
                (SELECT count(*) FROM (SELECT username_key, session_version, allowed_views
                   FROM app_users WHERE username_key = ANY(%s)) AS builtin) AS accounts
                FROM app_state WHERE id=1""",
                ([normalize_username(user['username']) for user in BUILTIN_ACCOUNTS],))
            row = cur.fetchone()
    except PsycopgError as error:
        if error.sqlstate in ('42P01', '42703'):
            return False
        raise
    logging.getLogger(__name__).info('startup connection_ms=%.1f readiness_ms=%.1f',
        (checked_out-start)*1000, (time.perf_counter()-checked_out)*1000)
    if not row or not row['migrated'] or not row['secrets'] or row['accounts'] != len(BUILTIN_ACCOUNTS):
        return False
    DB_INITIALIZED = True
    return True


def ensure_storage():
    global STORAGE_READY, STORAGE_INITIALIZING
    if STORAGE_READY:
        return
    # Initialization calls storage helpers recursively in the same thread.
    # Other requests must wait until initialization has finished, rather
    # than treating an in-progress startup as ready.
    with STORAGE_INIT_LOCK:
        if STORAGE_READY or STORAGE_INITIALIZING:
            return
        STORAGE_INITIALIZING = True
        started = time.perf_counter()
        try:
            if DATABASE_URL:
                if _existing_installation_ready():
                    STORAGE_READY = True
                    return
                ensure_postgres_storage()
            else:
                ensure_local_storage()
            migrate_legacy_users_once()
            ensure_builtin_users()
            STORAGE_READY = True
        finally:
            STORAGE_INITIALIZING = False
            logging.getLogger(__name__).info('startup storage_ms=%.1f', (time.perf_counter()-started)*1000)


def read_state():
    ensure_storage()
    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT state_json, updated_at FROM app_state WHERE id = 1')
                row = cur.fetchone()
        state = row['state_json'] if isinstance(row['state_json'], dict) else json.loads(row['state_json'])
        state.pop('users', None)
        state['serverUpdatedAt'] = int(row['updated_at'] or 0)
        return state

    with LOCAL_FILE_LOCK:
        return load_local_state_file()


def write_state(new_state):
    ensure_storage()
    expected = int(new_state.get('syncTick') or 0)
    payload = dict(new_state)
    payload.pop('users', None)

    if DATABASE_URL:
        with get_db_connection() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute('SELECT updated_at FROM app_state WHERE id = 1 FOR UPDATE')
                    row = cur.fetchone()
                    current_tick = int((row or {}).get('updated_at') or 0)
                    if expected != current_tick:
                        return False, current_tick
                    tick = max(int(time.time() * 1000), current_tick + 1)
                    payload['syncTick'] = tick
                    cur.execute(
                        'UPDATE app_state SET state_json = %s, updated_at = %s WHERE id = 1',
                        (Jsonb(payload), tick),
                    )
            conn.commit()
        return True, tick

    with LOCAL_FILE_LOCK:
        current = load_local_state_file()
        current_tick = int(current.get('serverUpdatedAt') or current.get('syncTick') or 0)
        if expected != current_tick:
            return False, current_tick
        tick = max(int(time.time() * 1000), current_tick + 1)
        payload['syncTick'] = tick
        next_payload = dict(DEFAULT_APP_STATE)
        next_payload.update(payload)
        next_payload.pop('users', None)
        next_payload['serverUpdatedAt'] = tick
        write_local_state_file(next_payload)
    return True, tick


__all__ = [
    'BASE_DIR',
    'DATA_DIR',
    'DATABASE_URL',
    'DEFAULT_APP_STATE',
    'LOCAL_STATE_PATH',
    'LOCAL_USERS_PATH',
    'MODULE_VIEW_IDS',
    'PsycopgError',
    'ROLE_DEFAULT_ALLOWED_VIEWS',
    'VALID_ROLES',
    'authenticate_user',
    'ensure_storage',
    'get_storage_mode',
    'read_state',
    'read_users',
    'register_user',
    'sanitize_account_public',
    'write_state',
    'create_session_token',
    'verify_session_token',
    'filter_state_for_role',
    'get_environment_status',
    'merge_state_for_role',
    'normalize_allowed_views',
    'verify_finance_module_password',
    'change_finance_module_password',
]
