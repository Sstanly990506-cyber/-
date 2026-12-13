"""Business operations behind the administrator-only backup routes."""
import hashlib
import hmac
import time
import json
import uuid

from api import backup_archive, records, storage
from api.errors import ApiError
from api.records import BackupFieldError, clear_records, ensure_record_storage, export_backup, restore_records, validate_backup_records


def clear_test_data(payload):
    if not isinstance(payload, dict) or payload.get('confirm') not in ('清空全部營運資料', '清空測試資料'):
        raise ApiError('confirmation required', 400)
    result = clear_records()
    result['message'] = '營運資料已清空。帳號、財務密碼與系統設定已保留。'
    return result


def export_payload():
    return {'ok': True, 'backup': export_backup()}


def _backup_contents(payload):
    backup = payload.get('backup') if isinstance(payload, dict) else None
    if not isinstance(backup, dict) or not isinstance(backup.get('records'), dict):
        raise ApiError('找不到備份資料，請選擇系統匯出的 JSON 檔。', 400)
    if backup.get('app', 'sanqing-operations') != 'sanqing-operations' or backup.get('version', 1) != 1:
        raise ApiError('此檔案的應用程式或備份版本不受支援。', 400)
    updates = {}
    for field, kind in [('settings', dict), ('glossOptions', list)]:
        if field in backup:
            if not isinstance(backup[field], kind):
                raise ApiError('備份內的系統設定或上光選項格式錯誤。', 400)
            updates[field] = backup[field]
    return backup, updates


def _signature(backup, actor, prefix):
    body = json.dumps(['restore-v1', actor, prefix, backup], sort_keys=True, allow_nan=False,
                      ensure_ascii=False, separators=(',', ':')).encode()
    return hmac.new(storage.SESSION_SECRET.encode(), body, hashlib.sha256).hexdigest()


def preview_restore(payload, actor):
    backup, updates = _backup_contents(payload)
    adjustments = {}
    try:
        validate_backup_records(backup['records'], adjustments=adjustments)
        json.dumps(updates, allow_nan=False)
    except BackupFieldError as err:
        raise ApiError(str(err), 400, issues=err.issues) from err
    except (TypeError, ValueError) as err:
        raise ApiError(str(err), 400) from err
    counts = {key: len(rows) for key, rows in backup['records'].items()}
    if 'events' in counts:
        counts.setdefault('lineTaskHistory', 0)
        counts.setdefault('financeMovements', 0)
    prefix = f'{uuid.uuid4()}.{int(time.time())+600}.{records.restore_version()}'
    approval = prefix + '.' + _signature(backup, actor, prefix)
    return {'ok': True, 'requestId': approval, 'exportedAt': backup.get('exportedAt'),
            'counts': counts, 'adjustments': adjustments,
            'settings': 'settings' in updates, 'glossOptions': 'glossOptions' in updates}


def restore_points(point_id=''):
    ensure_record_storage()
    if not point_id:
        return {'ok': True, 'points': backup_archive.read()}
    try:
        point_id = str(uuid.UUID(str(point_id)))
    except ValueError as err:
        raise ApiError('復原檔識別碼錯誤。', 400) from err
    backup = backup_archive.read(point_id)
    if backup is None:
        raise ApiError('找不到此復原檔，請重新查看可用檔案。', 404)
    return {'ok': True, 'backup': backup}


def restore_backup(payload, actor):
    if not isinstance(payload, dict) or payload.get('confirm') != '還原備份':
        raise ApiError('confirmation required', 400)
    backup, updates = _backup_contents(payload)
    try:
        approval = str(payload.get('requestId') or '')
        if not approval:
            validate_backup_records(backup['records'])
            raise ApiError('請先預覽備份。', 400)
        parts = approval.split('.')
        if (len(parts) != 4 or not parts[1].isascii() or not parts[1].isdigit()
                or not hmac.compare_digest(parts[3].encode(), _signature(backup, actor, '.'.join(parts[:3])).encode())
                or int(parts[1]) <= time.time()):
            raise ApiError('預覽失效，請重新預覽。', 409)
        result = restore_records(backup['records'], state_updates=updates,
                                 request_id=str(uuid.UUID(parts[0])), expected_version=parts[2])
    except BackupFieldError as err:
        raise ApiError(str(err), 400, issues=err.issues) from err
    except (ValueError, TypeError) as err:
        raise ApiError(str(err), 400) from err
    return {'ok': True, 'restored': result.get('restored') or {}, 'syncTick': result.get('updatedAt'),
            'restorePointId': result.get('restorePointId'), 'message': '備份已還原，還原前的資料已另外備份。'}
