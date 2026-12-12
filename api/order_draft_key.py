"""Account-scoped key for encrypting local order drafts.

The key is never persisted by the browser. Drafts remain available after a new
login to the same account, but cannot be opened by another account.
"""
import base64
import hashlib
import hmac

from api import storage
from api.service import ApiError, require_entity_access


def _draft_key_payload(account, purpose):
    owner = str(account.get('id') or '').strip()
    if not owner:
        raise ApiError('無法確認草稿所屬帳號。', 403)
    if storage.SESSION_SECRET_SOURCE == 'runtime-random':
        raise ApiError('伺服器尚未設定穩定的草稿保護金鑰。', 503)
    key = hmac.new(storage.SESSION_SECRET.encode('utf-8'),
                   purpose + b'\0' + owner.encode('utf-8'),
                   hashlib.sha256).digest()
    return {'ok': True, 'ownerId': owner,
            'key': base64.urlsafe_b64encode(key).decode('ascii').rstrip('=')}


def account_order_key(account):
    return _draft_key_payload(account, b'sanqing-order-draft-key-v1')


def order_draft_key_payload(token):
    return account_order_key(require_entity_access(token, 'orders'))


def line_push_key_payload(token):
    return _draft_key_payload(require_entity_access(token, 'events'), b'sanqing-line-push-key-v1')


def save_queue_key(account):
    return _draft_key_payload(account, b'sanqing-background-save-v1')
