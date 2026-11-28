"""Keep the three most recent pre-restore snapshots outside the restored data."""
import json
import uuid

from api import storage


LIMIT = 3


def make_backup(state, records, timestamp):
    return {'version': 1, 'app': 'sanqing-operations', 'exportedAt': timestamp,
            'settings': state.get('settings') or {},
            'glossOptions': state.get('glossOptions', storage.DEFAULT_APP_STATE['glossOptions']),
            'records': records}


def ensure_table(cur):
    cur.execute('''CREATE TABLE IF NOT EXISTS app_restore_points (
        sequence BIGSERIAL PRIMARY KEY, id UUID NOT NULL UNIQUE, captured_at BIGINT NOT NULL,
        backup JSONB NOT NULL)''')


def archive_path():
    return storage.DATA_DIR / '.restore-points.json'


def local_points():
    path = archive_path()
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else []


def save(backup, cur=None, request_id=None):
    point_id = request_id or str(uuid.uuid4())
    if cur is None:
        points = local_points()
        if any(point['id'] == point_id for point in points):
            raise ValueError('這次還原已完成，請重新整理後查看資料。')
        points.insert(0, {'id': point_id, 'backup': backup})
        temp = archive_path().with_suffix('.tmp')
        temp.write_text(json.dumps(points[:LIMIT], ensure_ascii=False, allow_nan=False), encoding='utf-8')
        temp.replace(archive_path())
    else:
        cur.execute('SELECT 1 FROM app_restore_points WHERE id=%s', (point_id,))
        if cur.fetchone():
            raise ValueError('這次還原已完成，請重新整理後查看資料。')
        cur.execute('INSERT INTO app_restore_points(id,captured_at,backup) VALUES (%s,%s,%s)',
                    (point_id, backup['exportedAt'], storage.Jsonb(backup)))
        cur.execute('DELETE FROM app_restore_points WHERE sequence IN (SELECT sequence FROM app_restore_points ORDER BY sequence DESC OFFSET %s)', (LIMIT,))
    return point_id


def read(point_id=None):
    # This function is called only after record storage is initialized.
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.cursor() as cur:
            if point_id:
                cur.execute('SELECT backup FROM app_restore_points WHERE id=%s', (point_id,))
                row = cur.fetchone()
                return row['backup'] if row else None
            cur.execute('SELECT id, captured_at FROM app_restore_points ORDER BY sequence DESC')
            return [{'id': str(row['id']), 'exportedAt': row['captured_at']} for row in cur.fetchall()]
    with storage.LOCAL_FILE_LOCK:
        points = local_points()
        if point_id:
            return next((p['backup'] for p in points if p['id'] == point_id), None)
        return [{'id': p['id'], 'exportedAt': p['backup']['exportedAt']} for p in points]
