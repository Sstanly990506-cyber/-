"""Persist a short-lived binding, never the image, result or access token."""
import hashlib
import json
import time

from api import storage
from api.ai_orders import RESPONSE_ID_PATTERN
from api.errors import ApiError


def owner_id(account):
    owner = str(account.get('id') or '').strip()
    if not owner:
        raise ApiError('請重新登入以確認辨識工作所屬帳號。', 403)
    return owner


def check(job, owner, *, register=False):
    if not isinstance(job, str) or not RESPONSE_ID_PATTERN.fullmatch(job):
        raise ApiError('無效辨識工作', 400)
    key = hashlib.sha256(job.encode()).hexdigest()
    now = int(time.time())
    expiry = now + 86400
    if storage.DATABASE_URL:
        from api.records import ensure_record_storage
        ensure_record_storage()
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            if register:
                cur.execute('DELETE FROM app_recognition_jobs WHERE expires_at<=%s', (now,))
                cur.execute('INSERT INTO app_recognition_jobs VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',
                            (key,owner,expiry))
            cur.execute('SELECT owner_id FROM app_recognition_jobs WHERE job_hash=%s AND expires_at>%s', (key,now))
            found = (cur.fetchone() or {}).get('owner_id')
    else:
        path = storage.DATA_DIR / '.recognition-jobs.json'
        with storage.LOCAL_FILE_LOCK:
            jobs = json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
            jobs = {k:v for k,v in jobs.items() if v[1]>now}
            if register:
                jobs.setdefault(key,[owner,expiry])
                path.parent.mkdir(parents=True,exist_ok=True)
                temp = path.with_suffix('.tmp')
                temp.write_text(json.dumps(jobs),encoding='utf8')
                temp.replace(path)
            found = jobs.get(key,[None])[0]
    if found != owner:
        raise ApiError('辨識工作不存在或已逾期，請重新辨識。',404)
