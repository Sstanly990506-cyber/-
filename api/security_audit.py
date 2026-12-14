"""Server-authored security evidence independent of client audit rows.

Record mutations and their evidence commit together. The reserved entity is
excluded from ordinary CRUD, change feeds, clear and business backup/restore.
"""
from contextvars import ContextVar
import json
import math
import time
import uuid
from api import storage, security_controls
from api.errors import ApiError

ENTITY = '_securityAudit'
_context = ContextVar('security_audit_context', default=None)
NUMBERS = frozenset({'amount','received','paid','totalPrice','unitPrice','actualCost',
                     'stock','safetyStock','sheetCount','sizeLength','sizeWidth','sortOrder'})
STATUSES = frozenset({'未完成','進行中','已完成','已送出','已取消','待處理','pending','done'})


def begin(operation):
    return _context.set({'operation': operation, 'actor': None})


def end(token):
    _context.reset(token)


def bind(account):
    ctx = _context.get()
    if ctx is not None:
        ctx['actor'] = {'id': str(account.get('id') or account.get('username') or ''),
                        'role': account.get('role') or 'viewer'}


def active():
    return bool((_context.get() or {}).get('actor'))


def safe_snapshot(row):
    if row is None:
        return None
    values, private = {}, {}
    for key, value in row.items():
        if key in NUMBERS and type(value) in (int, float) and math.isfinite(value):
            values[key] = value
        elif key == 'status' and isinstance(value, str) and value in STATUSES:
            values[key] = value
        elif key in ('active','financeReviewed','read') and type(value) is bool:
            values[key] = value
        elif key not in ('_updatedAt','id','_expectedVersion'):
            private[key] = value
    if private:
        serialized = json.dumps(private, sort_keys=True, ensure_ascii=False, default=str)
        values['redactedFieldsDigest'] = security_controls._key('audit-snapshot', serialized)
    return values


def _entry(entity, record_id, before, after):
    ctx = _context.get()
    return {'id': uuid.uuid4().hex, 'changedAt': int(time.time()*1000),
            'actorId': ctx['actor']['id'], 'actorRole': ctx['actor']['role'],
            'operation': ctx['operation'], 'entity': entity,
            'recordRef': security_controls._key('audit-record', str(record_id)),
            'before': safe_snapshot(before), 'after': safe_snapshot(after)}


def _targets(writes, deletes):
    targets = {(entity,rid):data for entity,rid,data in writes if entity not in ('audits',ENTITY)}
    targets.update({(entity,rid):None for entity,rid in deletes if entity not in ('audits',ENTITY)})
    return targets


def capture_postgres(cur, writes, deletes):
    if not active():
        return []
    targets = _targets(writes,deletes)
    if not targets:
        return []
    kinds, ids = zip(*targets)
    cur.execute('''SELECT r.entity,r.record_id,r.data_json FROM app_records r
        JOIN unnest(%s::text[],%s::text[]) AS wanted(entity,record_id)
        USING (entity,record_id) WHERE NOT r.deleted''', (list(kinds),list(ids)))
    previous = {(r['entity'],r['record_id']):r['data_json'] for r in cur.fetchall()}
    return [_entry(entity,rid,previous.get((entity,rid)),after)
            for (entity,rid),after in targets.items() if previous.get((entity,rid)) != after]


def capture_local(records,writes,deletes):
    if not active():
        return []
    entries=[]
    for (entity,rid),after in _targets(writes,deletes).items():
        old=records.get(entity,{}).get(rid,{})
        before=old.get('data') if not old.get('deleted') else None
        if before != after:
            entries.append(_entry(entity,rid,before,after))
    return entries


def append_postgres(cur,entries,tick):
    if entries:
        cur.executemany('''INSERT INTO app_records(entity,record_id,data_json,updated_at,deleted)
            VALUES (%s,%s,%s,%s,FALSE)''',
            [(ENTITY,row['id'],storage.Jsonb(row),tick) for row in entries])


def append_local(records,entries,tick):
    if entries:
        table=records.setdefault(ENTITY,{})
        for row in entries:
            table[row['id']]={'data':row,'updatedAt':tick,'deleted':False}


def admin_event(account,scope,outcome):
    from api import records
    row={'id':uuid.uuid4().hex,'changedAt':int(time.time()*1000),
         'actorId':str(account.get('id') or ''),'actorRole':'admin',
         'operation':scope,'entity':'admin','outcome':outcome}
    records.ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_db_connection() as conn, conn.transaction(), conn.cursor() as cur:
            append_postgres(cur,[row],records.allocate_record_tick(cur))
    else:
        with records.RECORDS_LOCK:
            data=records._load_local()
            append_local(data,[row],records.local_record_tick(data))
            records._write_local(data)


def list_payload(token,before_tick='',before_id=''):
    from api import records
    from api.service import require_account,account_can_view
    account=require_account(token)
    if account.get('role') not in ('admin','audit') or not account_can_view(account,'auditView'):
        raise ApiError('permission denied',403)
    if bool(before_tick)!=bool(before_id) or (before_tick and (
            not str(before_tick).isdigit() or len(str(before_tick))>16
            or len(str(before_id))!=32 or any(c not in '0123456789abcdef' for c in before_id))):
        raise ApiError('無效的稽核分頁。',400)
    cursor=(int(before_tick),before_id) if before_tick else None
    records.ensure_record_storage()
    if storage.DATABASE_URL:
        with storage.get_read_connection() as conn,conn.cursor() as cur:
            params=[ENTITY]
            where='entity=%s AND NOT deleted'
            if cursor:
                where+=' AND (updated_at,record_id)<(%s,%s)'
                params.extend(cursor)
            cur.execute(f'SELECT record_id,updated_at,data_json FROM app_records WHERE {where} ORDER BY updated_at DESC,record_id DESC LIMIT 101',params)
            rows=[(r['updated_at'],r['record_id'],r['data_json']) for r in cur.fetchall()]
    else:
        with records.RECORDS_LOCK:
            rows=[(v['updatedAt'],rid,v['data']) for rid,v in records._load_local().get(ENTITY,{}).items()
                  if not v.get('deleted') and (not cursor or (v['updatedAt'],rid)<cursor)]
        rows=sorted(rows,key=lambda row:(row[0],row[1]),reverse=True)[:101]
    return {'ok':True,'items':[row[2] for row in rows[:100]],
            'nextCursor':list(rows[99][:2]) if len(rows)>100 else None}
