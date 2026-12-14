"""Role capabilities and one-use administrator approval policy.

All HTTP dispatchers use this policy; business services still check their own
resource permissions. A grant cannot be used on another session or operation.
"""
import secrets
import time

from api import storage, security_controls
from api.errors import ApiError

ROLE_WRITES = {
    'ops': frozenset({'orders', 'customers', 'inventory', 'priceRules', 'events', 'aiCorrections'}),
    'finance': frozenset({'receivables', 'payables', 'events'}),
    'audit': frozenset({'events'}),
    'driver': frozenset(),
    'viewer': frozenset(),
}
# Administrator writes still cannot alter the authoritative audit feed via CRUD.
ADMIN_WRITES = frozenset({'orders','customers','inventory','priceRules','events',
                          'aiCorrections','receivables','payables'})
USER_SCOPES = {
    'create_account': 'accounts.create',
    'update_account_permissions': 'accounts.permissions',
    'change_finance_password': 'finance.password',
}
POST_SCOPES = {
    '/api/admin/clear-test-data': 'backup.clear',
    '/api/admin/restore': 'backup.restore',
    '/api/admin/revert-version': 'orders.revert',
    '/api/admin/recover-order': 'orders.recover',
    '/api/admin/customer-links': 'customers.links',
    '/api/admin/import-customers': 'customers.import',
    '/api/line/destinations/configure': 'line.configure',
    '/api/logs/audits/import': 'audit.import',
}
SCOPES = frozenset(USER_SCOPES.values()) | frozenset(POST_SCOPES.values()) | {
    'settings.access', 'backup.export', 'backup.restore-point',
}
APPROVAL_TTL = 120


def may_write(role, entity):
    return entity in (ADMIN_WRITES if role == 'admin' else ROLE_WRITES.get(role, ()))


def post_scope(path, payload):
    if path in ('/api/users', '/users') and isinstance(payload, dict):
        action = str(payload.get('action') or '').strip().lower()
        if action == 'update_settings' and isinstance(payload.get('settings'), dict) and 'openAccess' in payload['settings']:
            return 'settings.access'
        return USER_SCOPES.get(action)
    return POST_SCOPES.get(path)


def get_scope(path, query):
    if path == '/api/admin/backup':
        return 'backup.export'
    if path == '/api/admin/restore-points' and query.get('id'):
        return 'backup.restore-point'
    return None


def _admin(token):
    account = storage.verify_session_token(token)
    if not account:
        raise ApiError('login required', 401)
    if account.get('role') != 'admin':
        raise ApiError('admin role required', 403)
    return account


def _grant_key(account, scope, approval):
    return security_controls._key('approval', account['_sessionId'] + ':' + scope + ':' + approval)


def issue_approval(token, payload):
    account = _admin(token)
    scope = payload.get('scope')
    password = payload.get('password')
    if not isinstance(scope, str) or scope not in SCOPES:
        raise ApiError('無效的二次驗證操作。', 400)
    if not isinstance(password, str) or not 1 <= len(password) <= 1024:
        raise ApiError('請輸入管理員帳號密碼。', 400)
    verified = storage.authenticate_user(account['username'], password)
    if not verified or verified.get('id') != account['id'] or verified.get('role') != 'admin':
        raise ApiError('管理員密碼錯誤。', 401)
    # A concurrent permission/password change must invalidate this session.
    account = _admin(token)
    approval = secrets.token_urlsafe(32)
    now = int(time.time())
    expires = min(now + APPROVAL_TTL, account['_sessionExpires'])
    if expires <= now:
        raise ApiError('login required', 401)
    with security_controls._connection() as (conn, p):
        conn.execute(f'INSERT INTO app_security_state(kind,key,expires,hits) VALUES ({p},{p},{p},0)',
                     ('approval', _grant_key(account, scope, approval), expires))
    return {'ok': True, 'approval': approval, 'scope': scope, 'expiresIn': expires - now}


def require_approval(token, scope, approval):
    account = _admin(token)
    if isinstance(approval, str) and 1 <= len(approval) <= 128:
        key = _grant_key(account, scope, approval)
        with security_controls._connection() as (conn, p):
            result = conn.execute(f'''DELETE FROM app_security_state
                WHERE kind={p} AND key={p} AND expires>{p} RETURNING key''',
                                  ('approval', key, int(time.time()))).fetchone()
            if result is not None:
                return account
    raise ApiError('此操作需要管理員密碼再次驗證。', 403, adminApprovalRequired=True, approvalScope=scope)


def protected_operation(operation, args, token, scope, approval):
    account = require_approval(token, scope, approval)
    from api import security_audit
    import logging
    security_audit.bind(account)
    security_audit.admin_event(account,scope,'attempt')
    try:
        result=operation(*args)
    except Exception:
        try: security_audit.admin_event(account,scope,'failed')
        except Exception: logging.getLogger(__name__).error('Could not append failed admin operation outcome')
        raise
    try: security_audit.admin_event(account,scope,'success')
    except Exception: logging.getLogger(__name__).error('Could not append committed admin operation outcome')
    return result
