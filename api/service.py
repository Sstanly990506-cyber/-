"""Transport-independent API operations shared by Flask and the built-in server."""
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from api.records import customer_price_rules, DuplicateOrderNumber, RecordConflict, dashboard_counts, get_record, get_records_by_ids, write_record_batch, changes_since, count_records_by_entity, delete_record, first_pages_for_entities, list_records, upsert_record
from api import auth_attempts, backup_service, finance_service, recognition_jobs, storage
from api.errors import ApiError
from api._common import parse_record_version, record_stage, unexpected_error_response
from api.business_dates import TAIPEI
from api.finance_amounts import FINANCE_FIELDS, outstanding_balance, validate_finance_amounts
from api.finance_movements import has_payment_history, payment_change, payment_warnings
from api.operations_summary import summarize_operations
from api.inventory_history import inventory_audit, low_stock_notice, prepare_inventory_conversion, prepare_movement, protected_history
from api.records import customer_ids_by_name, snapshot_entity
from api.order_service import find_orders_by_number as _orders_by_number, find_related_receivables as _related_receivables, prepare_order_write
from api.order_service import adjusted_receivable_terms, keep_receivable
from api.ai_orders import OrderRecognitionError, add_recognition_review, get_order_recognition_result, get_order_recognition_status, normalize_document_layout, normalize_recognized_order, recognize_order_image, relevant_order_corrections
from api.storage import DEFAULT_APP_STATE, VALID_ROLES, authenticate_user, change_finance_module_password, create_session_token, ensure_storage, get_storage_mode, normalize_allowed_views, read_state, read_users, register_user, sanitize_account_public, verify_finance_module_password, verify_session_token, write_state, write_users
from api.storage import AccountConflict, account_for_permissions, update_user_permissions
from api.storage import authenticate_user_with_session
from api.trip_optimizer import optimize_trip
from api.pricing import calculate_customer_quote
from api.settings_store import visible_settings, settings_field_versions, settings_version, update_settings_if_version
REQUIRED_STATE_KEYS=('glossOptions','customers','orders','audits','receivables','payables')
ENTITY_VIEW={'orders':'ordersView','customers':'customersView','inventory':'inventoryView','events':'notificationsView','audits':'auditView','receivables':'financeView','payables':'financeView','priceRules':'ordersView','aiCorrections':'ordersView','lineDestinations':'notificationsView'}
STATE_FIELD_VIEW={'glossOptions':'ordersView','customers':'customersView','orders':'ordersView','audits':'auditView','receivables':'financeView','payables':'financeView','priceRules':'ordersView','systemEvents':'notificationsView','inventoryItems':'inventoryView','lineDestinations':'notificationsView'}
def require_account(token):
    account=verify_session_token(token)
    if not account:raise ApiError('login required',401)
    return account
def finance_is_unlocked(account):
    return float((account or {}).get('financeUntil') or 0) > time.time()

def require_finance(account):
    if not account_can_view(account, 'financeView'):
        raise ApiError('permission denied', 403)
    if not finance_is_unlocked(account):
        raise ApiError('finance unlock required', 403, financeLocked=True)

def require_entity_access(token,entity):
    account=require_account(token)
    if entity not in ENTITY_VIEW:raise ApiError('unsupported entity',404)
    if entity=='lineDestinations' and account.get('role')!='admin':raise ApiError('admin role required',403)
    if not account_can_view(account,ENTITY_VIEW[entity]):raise ApiError('permission denied',403)
    if entity in {'receivables', 'payables'}:require_finance(account)
    return account
def require_entity_read_access(token,entity):
    account=require_account(token)
    if entity not in ENTITY_VIEW:raise ApiError('unsupported entity',404)
    if entity in {'receivables', 'payables'}:require_finance(account)
    if not account_can_read_entity(account,entity):raise ApiError('permission denied',403)
    return account
def account_can_view(account,view_id):
    if view_id in {'loginView','dashboardView'}:return True
    if (account or {}).get('role')=='admin':return True
    return view_id in normalize_allowed_views((account or {}).get('allowedViews'),(account or {}).get('role') or 'viewer')
def account_can_read_entity(account,entity):
    if entity not in ENTITY_VIEW:return False
    if entity in {'receivables','payables'} and not finance_is_unlocked(account):return False
    if entity in {'orders','customers'} and account_can_view(account,'financeView') and finance_is_unlocked(account):return True
    if account_can_view(account,ENTITY_VIEW.get(entity,'')):return True
    return entity in {'orders','customers'} and account_can_view(account,'tripsView')
def bootstrap_entities_for_account(account):
    return [entity for entity in ENTITY_VIEW if account_can_read_entity(account,entity)]

def visible_record(account,entity,row):
    if entity not in {'orders','customers'} or account_can_view(account,ENTITY_VIEW[entity]) or (account_can_view(account,'financeView') and finance_is_unlocked(account)):return row
    fields={'id','name','address','phone','active','role','_updatedAt','updatedAt'} if entity=='customers' else {'id','orderNumber','orderDate','status','upstream','downstream','address','_updatedAt','updatedAt'}
    return {key:value for key,value in row.items() if key in fields}
def filter_state_for_account(state,account):
    payload=dict(DEFAULT_APP_STATE)
    for field in DEFAULT_APP_STATE:
        if field=='settings':
            payload[field]=visible_settings(state.get(field),account,account_can_view)
        elif field in STATE_FIELD_VIEW and account_can_view(account,STATE_FIELD_VIEW[field]) and (field not in {'receivables','payables'} or finance_is_unlocked(account)):
            payload[field]=state.get(field,payload[field])
        elif field in {'syncTick'}:
            payload[field]=state.get(field) or state.get('serverUpdatedAt') or 0
        elif field in {'serverUpdatedAt'}:
            payload[field]=state.get(field) or state.get('syncTick') or 0
        else:
            payload[field]=[] if isinstance(payload.get(field),list) else payload.get(field)
    payload['syncTick']=state.get('syncTick') or state.get('serverUpdatedAt') or 0
    payload['serverUpdatedAt']=state.get('serverUpdatedAt') or payload['syncTick']
    return payload
def merge_state_for_account(current,incoming,account):
    merged=dict(current)
    for field in DEFAULT_APP_STATE:
        if field=='syncTick':continue
        if field=='settings':
            if (account or {}).get('role')=='admin' and field in incoming:merged[field]=incoming[field]
            continue
        if field=='lineDestinations' and (account or {}).get('role')!='admin':continue
        if field in incoming and field in STATE_FIELD_VIEW and account_can_view(account,STATE_FIELD_VIEW[field]) and (field not in {'receivables','payables'} or finance_is_unlocked(account)):
            merged[field]=incoming[field]
    if 'syncTick' in incoming:merged['syncTick']=incoming['syncTick']
    return merged
def health_payload():ensure_storage();return {'ok':True,'database':get_storage_mode()}
def capacity_payload(token):
    account=require_account(token)
    if account.get('role')!='admin':raise ApiError('admin role required',403)
    started=time.perf_counter();ensure_storage();storage_ms=(time.perf_counter()-started)*1000
    entities=['orders','customers','receivables','payables','priceRules','inventory','audits','events','aiCorrections']
    errors={};query_ms=0;timings={};source_timings={}
    try:
        counts,query_ms,timings,source_timings=count_records_by_entity(entities)
    except Exception:
        failure = unexpected_error_response()
        counts={entity:0 for entity in entities};errors['counts']=f"{failure['error']}（{failure['reference']}）"
    total=sum(counts.values())
    database_bytes = None
    schema_version = None
    revision = os.getenv('VERCEL_GIT_COMMIT_SHA', '')
    if get_storage_mode() == 'postgresql':
        try:
            with storage.get_read_connection() as conn, conn.cursor() as cur:
                cur.execute('SELECT pg_database_size(current_database()) AS bytes')
                database_bytes = int(cur.fetchone()['bytes'])
                cur.execute('SELECT MAX(version) AS version FROM app_record_schema_versions')
                schema_version = cur.fetchone()['version']
        except Exception:
            schema_version = None
    warnings=[]
    if get_storage_mode()!='postgresql':warnings.append('目前不是 PostgreSQL，正式多人使用建議改用 PostgreSQL。')
    if counts.get('orders',0)>=100000:warnings.append('工單已超過 100,000 筆，建議加強搜尋索引與封存舊工單。')
    elif counts.get('orders',0)>=50000:warnings.append('工單已超過 50,000 筆，建議開始規劃封存與查詢優化。')
    if total>=200000:warnings.append('總資料量已超過 200,000 筆，建議拆分報表或增加資料庫索引。')
    if source_timings.get('connectionMs', 0) >= 1500:warnings.append('這次取得資料庫連線花費超過 1.5 秒。')
    if source_timings.get('groupedQueryMs', sum(timings.values())) >= 1500:warnings.append('這次統計資料筆數花費超過 1.5 秒。')
    status='ok'
    if warnings:status='watch'
    if errors:status='error'
    return {'ok':True,'status':status,'storageMode':get_storage_mode(),'checkedAt':int(time.time()*1000),'storageMs':round(storage_ms,1),'countMs':query_ms,'counts':counts,'totalRecords':total,'databaseBytes':database_bytes,
            'revision':revision if re.fullmatch('[0-9a-fA-F]{7,64}', revision) else None,
            'schemaVersion':schema_version,'timingsMs':timings,'sourceTimingsMs':source_timings,'warnings':warnings,'errors':errors}
def bootstrap_payload(token):
    return build_bootstrap_payload(require_account(token))

def dashboard_payload(token):
    return {'ok':True,'summary':dashboard_summary(require_account(token))}

def dashboard_summary(account):
    entities=[entity for entity in ('orders','inventory','receivables','payables','audits') if account_can_read_entity(account,entity)]
    today=datetime.now(TAIPEI).date().isoformat()
    counts=dashboard_counts(entities,today)
    summary={'financeLocked':not finance_is_unlocked(account)}
    fields={'orders':{'pendingOrders':'pending','todayOrders':'today','ordersTotal':'total','missingNumbers':'missing','duplicateNumbers':'duplicates'},
            'inventory':{'lowInventory':'low'},'receivables':{'pendingReceivables':'unpaid_receivable'},
            'payables':{'pendingPayables':'unpaid_payable'},'audits':{'auditCount':'total'}}
    for entity in entities:
        for key,source in fields[entity].items():summary[key]=counts.get(entity,{}).get(source,0)
    return summary
def build_bootstrap_payload(account,include_pages=True,source_state=None):
    source=filter_state_for_account(read_state() if source_state is None else source_state,account);payload={key:([] if isinstance(value,list) else value) for key,value in DEFAULT_APP_STATE.items()};payload['glossOptions']=source.get('glossOptions') or DEFAULT_APP_STATE['glossOptions'];payload['settings']=source.get('settings');payload['settingsVersion']=settings_version(source.get('settings'));payload['syncTick']=source.get('syncTick') or 0;payload['scalableDataApi']=True
    if account.get('role') == 'admin':
        payload['settingsFieldVersions'] = settings_field_versions(payload['settings'])
    if not include_pages and account.get('id') and storage.SESSION_SECRET_SOURCE != 'runtime-random':
        from api.order_draft_key import save_queue_key
        allowed = [entity for entity in ('orders', 'customers', 'inventory') if account_can_view(account, ENTITY_VIEW[entity])]
        if allowed:
            payload['saveQueue'] = dict(save_queue_key(account), entities=allowed)
    if not include_pages and account_can_view(account, ENTITY_VIEW['orders']) and account.get('id') and storage.SESSION_SECRET_SOURCE != 'runtime-random':
        # Only the private sign-in / remember response. Never store in app state.
        from api.order_draft_key import account_order_key
        payload['orderDraftKey'] = account_order_key(account)
    if include_pages:
        try:
            payload['initialPages']=first_pages_for_entities(bootstrap_entities_for_account(account),100)
            for entity,page in payload['initialPages'].items():
                page['items']=[visible_record(account,entity,row) for row in page.get('items',[])]
            payload['dashboardSummary']=dashboard_summary(account)
        except Exception:
            failure = unexpected_error_response()
            payload['initialPagesError'] = failure['error']
            payload['initialPagesErrorReference'] = failure['reference']
            payload['initialPages'] = {}
    return payload
def get_state_payload(token):
    account=require_account(token);return filter_state_for_account(read_state(),account)
def update_state_payload(token,payload):
    account=require_account(token)
    if not isinstance(payload,dict):raise ApiError('invalid json',400)
    for key in REQUIRED_STATE_KEYS:
        if key not in payload:raise ApiError(f'missing key: {key}',400)
    if type(payload.get('syncTick')) is not int or payload['syncTick'] < 0:
        raise ApiError('缺少有效資料版本，請重新整理後再試。', 400)
    current=read_state();merged=merge_state_for_account(current,dict(payload),account);ok,tick=write_state(merged)
    if not ok:raise ApiError('stale syncTick',409,serverSyncTick=tick)
    return {'ok':True,'syncTick':tick}
def _cursor_options(after_tick, after_id):
    if bool(after_tick) != bool(after_id) or len(str(after_id)) > 512:
        raise ValueError('分頁位置無效。')
    return {'after': (after_tick, after_id)} if after_tick else {}


def list_entity_payload(token,entity,page=1,page_size=100,query='',order_status='',inventory_sort='',after_tick='',after_id='',customer_role='',exact_name=''):
    account=require_entity_read_access(token,entity)
    try:
        filters = {'order_status': order_status} if order_status else {}
        if entity == 'customers' and exact_name == '1':
            filters['exact_name'] = True
        if entity == 'customers' and customer_role:
            filters['customer_role'] = customer_role
        if entity == 'inventory' and inventory_sort:
            filters['inventory_sort'] = inventory_sort
        if after_tick or after_id:
            filters.update(_cursor_options(after_tick, after_id))
        result=list_records(entity,page,page_size,query,**filters)
        result['items']=[visible_record(account,entity,row) for row in result.get('items',[])]
        return result
    except ValueError as err:raise ApiError(str(err),400) from err

def line_tasks_page_payload(token, status='pending', page=1, after_tick='', after_id=''):
    require_entity_read_access(token, 'events')
    if status not in {'pending', 'done'}:
        raise ApiError('待辦狀態無效。', 400)
    try:
        result = list_records('events', page, 50, task_status=status, **_cursor_options(after_tick, after_id))
        for task in result['items']:
            task['historyCount'] = int(task.get('historyCount') or 0) + len(task.pop('history', None) or [])
            task.pop('lineEventIds', None)
        return result
    except (TypeError, ValueError) as err:
        raise ApiError('頁碼無效。', 400) from err


def line_task_history_payload(token, task_id, page=1, after_tick='', after_id=''):
    require_entity_read_access(token, 'events')
    task = get_record('events', task_id)
    if not task or task.get('kind') != 'line_task':
        raise ApiError('找不到這筆 LINE 待辦。', 404)
    try:
        page = max(1, int(page))
        paging = _cursor_options(after_tick, after_id)
        legacy = list(reversed(task.get('history') or []))
        if legacy:
            start = (page - 1) * 20
            return {'ok': True, 'page': page, 'items': legacy[start:start + 20], 'pages': (len(legacy) + 19) // 20}
        return list_records('lineTaskHistory', page, 20, task_id=task_id, **paging)
    except (TypeError, ValueError) as err:
        raise ApiError('頁碼無效。', 400) from err


def resolve_line_task_payload(token, payload):
    account = require_entity_access(token, 'events')
    if not isinstance(payload, dict) or not isinstance(payload.get('id'), str) or type(payload.get('expectedVersion')) is not int:
        raise ApiError('LINE 待辦識別碼或版本無效。', 400)
    task_id = payload['id']
    task = get_record('events', task_id)
    if not task or task.get('kind') != 'line_task':
        raise ApiError('找不到這筆 LINE 待辦。', 404)
    if task.get('taskStatus') != 'pending' or task['_updatedAt'] != payload['expectedVersion']:
        raise ApiError('提醒已更新，請核對最新內容。', 409, conflict=True)
    version = task.pop('_updatedAt')
    actor = account.get('display') or account.get('username') or '員工'
    task.update(taskStatus='done', resolvedBy=actor, resolvedAt=datetime.now(timezone.utc).isoformat())
    try:
        return write_record_batch([('events', task_id, task)], expected_versions={('events', task_id): version})
    except RecordConflict as err:
        raise ApiError('提醒已更新，請核對最新內容。', 409, conflict=True) from err


def order_hint_payload(token, payload):
    from api.records import matching_pending_order
    if not account_can_view(require_account(token), 'ordersView'):
        raise ApiError('permission denied',403)
    if not isinstance(payload,dict):
        raise ApiError('invalid json',400)
    return {'ok':True,'number':matching_pending_order(payload)}


def get_order_payload(token,record_id):
    """Read one authorized order by its exact id for save reconciliation."""
    account=require_entity_access(token,'orders')
    row=get_record('orders',str(record_id or ''))
    if not row:raise ApiError('order not found',404)
    return {'ok':True,'item':visible_record(account,'orders',row)}

def check_save_payload(token, entity, record_id):
    if entity not in ('orders', 'customers', 'inventory') or not record_id:
        raise ApiError('查詢項目不正確', 400)
    account = require_entity_access(token, entity)
    row = get_record(entity, record_id)
    return {'ok': True, 'item': visible_record(account, entity, row) if row else None}


def upsert_entity_payload(token,entity,record_id,payload):
    started = time.perf_counter()
    account=require_entity_access(token,entity)
    record_stage('save_auth', started)
    if not isinstance(payload,dict):raise ApiError('invalid record',400)
    if entity in ('orders', 'customers', 'inventory'):
        payload = dict(payload)
        operation = payload.pop('_operationId', None)
        payload.pop('_saveOperation', None)
        if operation is not None:
            if not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', str(operation)) or type(payload.get('_expectedVersion')) is not int:
                raise ApiError('儲存識別碼或版本無效', 400)
            payload['_saveOperation'] = operation
    return save_entity_record(account,entity,record_id,payload,require_version=True)

def _valid_inventory_quantity(value):
    if type(value) not in (int, float):
        return False
    import math
    try:
        return math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def save_entity_record(account,entity,record_id,payload,require_version=False):
    started = time.perf_counter()
    expected = payload.get('_expectedVersion', payload.get('_updatedAt'))
    if expected is not None:
        try:
            expected = parse_record_version(expected)
        except ValueError as err:
            raise ApiError('invalid record version',400) from err
    # New orders already require an atomic version-zero check inside write_record_batch.
    creating_order = entity == 'orders' and require_version and expected == 0
    previous = None if creating_order else get_record(entity, record_id)
    if entity == 'audits' and (protected_history(previous) or protected_history(payload)):
        raise ApiError('庫存異動紀錄由伺服器建立，不可直接修改。', 403)
    if require_version and previous and expected is None:
        raise ApiError('畫面版本已過期；請先保留修改，再重新登入取得最新資料。',409,conflict=True)
    if expected is not None:
        if expected != int((previous or {}).get('_updatedAt') or 0):
            raise ApiError('資料已由其他人更新；你的修改已保留，請核對最新資料後再儲存。',409,conflict=True)
    if require_version and entity == 'orders' and previous and 'sortOrder' in payload and payload['sortOrder'] != previous.get('sortOrder'):
        raise ApiError('排序必須整批儲存，請重新整理網站後再拖移排序。',409,conflict=True)
    if entity in FINANCE_FIELDS:
        payload = dict(payload)
        payload.pop('_paymentHistory', None)
    if (entity == 'orders' or entity in FINANCE_FIELDS) and previous:
        payload={**previous,**payload}
    if entity == 'orders':
        # Existing legacy orders may have no trustworthy creation date. Never
        # invent one during an edit, and never allow a client to change it.
        payload.pop('createdAt',None)
        if previous:
            if 'createdAt' in previous:payload['createdAt']=previous['createdAt']
        else:
            payload['createdAt']=datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
    if entity == 'orders' and 'orderNumber' in payload:
        payload['orderNumber']=str(payload['orderNumber'] or '').strip()
    if entity == 'orders' and payload.get('actualCost') is not None:
        import math
        try:
            cost = float(payload['actualCost'])
            if not math.isfinite(cost) or cost < 0:raise ValueError()
        except (TypeError, ValueError, OverflowError):raise ApiError('actual cost must be a nonnegative number',400)
    try:
        payload={key:value for key,value in payload.items() if key not in {'_updatedAt','_expectedVersion'}}
        guards={(entity,record_id):int((previous or {}).get('_updatedAt') or 0)}
        if entity != 'orders':
            if entity == 'inventory':
                for field in ('stock', 'safetyStock'):
                    if field in payload and not _valid_inventory_quantity(payload[field]):
                        raise ApiError('庫存與安全庫存須為非負數字。', 400)
                prepare_inventory_conversion(previous, payload)
            if entity in FINANCE_FIELDS:
                validate_finance_amounts(entity, payload, previous)
            if entity == 'receivables':
                linked_id = payload.get('orderId')
                if linked_id and linked_id != (previous or {}).get('orderId'):
                    linked_order = get_record('orders', linked_id)
                    if not linked_order:
                        raise ApiError('找不到要關聯的工單，請重新核對應收款。', 409, conflict=True)
                    guards[('orders', linked_id)] = linked_order['_updatedAt']
                name = str(payload.get('customer') or '').strip()
                matched = customer_ids_by_name([name], include_inactive=True).get(name.lower()) if name else None
                if matched:
                    payload['customerId'] = matched
                else:
                    payload.pop('customerId', None)
                if payload.get('source') == 'auto-order':
                    payload['financeReviewed'] = True
            record_stage('save_prepare', started)
            write_started = time.perf_counter()
            writes = [(entity,record_id,payload)]
            if entity in FINANCE_FIELDS:
                writes = payment_change(account,entity,record_id,previous,payload) + writes
            if entity == 'inventory':
                # Inventory must be last so the returned version is its own, not the audit's.
                writes = inventory_audit(account, record_id, previous, payload, 'update' if previous else 'create') + low_stock_notice(account, record_id, previous, payload) + writes
            if entity == 'priceRules':
                for key, label in [('unitPrice','客戶單價'), ('tierBounds','尺寸級距')]:
                    if (previous or {}).get(key) == payload.get(key):
                        continue
                    writes.append(('audits',str(uuid.uuid4()),dict(recordId=record_id,
                        orderNumber=payload.get('customer') or '-', field=label,
                        before=str((previous or {}).get(key,'')), after=str(payload.get(key,'')),
                        changedAt=datetime.now(timezone.utc).isoformat(), user=account.get('display') or account.get('username'),
                        device=str(payload.get('machineType') or '')+' '+str(payload.get('glossType') or ''))))
            result=write_record_batch(writes,expected_versions=guards,
                **({'unique_inventory':True} if entity == 'inventory' else {'unique_receivable_links':True} if entity == 'receivables' else {}))
            record_stage('save_transaction', write_started)
            return {**result,'id':record_id, **({'warnings':payment_warnings(entity,payload)} if entity in FINANCE_FIELDS else {})}
        writes, linked_deletes, guards = prepare_order_write(account, record_id, payload, previous)
        options = {}
        if not previous and not payload.get('orderNumber'):
            day = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d')
            options['auto_order_prefix'] = f'WO-{day}-'
        record_stage('save_prepare', started)
        write_started = time.perf_counter()
        result=write_record_batch(writes,linked_deletes,expected_versions=guards,unique_orders=True,unique_receivable_links=True,**options)
        record_stage('save_transaction', write_started)
        timestamps = {key: payload[key] for key in ('createdAt', 'completedAt') if key in payload}
        relations = {key: payload.get(key) for key in ('billingCustomerId', 'upstreamCustomerId', 'downstreamCustomerId')}
        return {**result, 'id': record_id, **timestamps, 'customerRelations': relations}
    except DuplicateOrderNumber as err:
        raise ApiError(str(err), 409, conflict=True, duplicateOrderNumber=True) from err
    except RecordConflict as err:raise ApiError(str(err),409,conflict=True) from err
    except ValueError as err:raise ApiError(str(err),400) from err

def inventory_movement_payload(token, payload):
    account = require_entity_access(token, 'inventory')
    if not isinstance(payload, dict):
        raise ApiError('缺少庫存異動資料。',400)
    rid = payload.get('id')
    if not isinstance(rid, str) or not rid or len(rid) > 128:
        raise ApiError('庫存識別碼無效。',400)
    try:
        version = parse_record_version(payload.get('expectedVersion'))
    except ValueError as err:
        raise ApiError('請先核對庫存版本。',400) from err
    previous = get_record('inventory', rid)
    if not previous or previous['_updatedAt'] != version:
        raise ApiError('庫存已變更，請重新核對後再異動。',409,conflict=True)
    try:
        data, details = prepare_movement(previous, payload)
        writes = inventory_audit(account, rid, previous, data, payload['action'], details=details)
        writes.extend(low_stock_notice(account, rid, previous, data))
        writes.append(('inventory', rid, data))
        result = write_record_batch(writes, expected_versions={('inventory',rid):version}, unique_inventory=True)
        return {**result,'id':rid,'stock':data['stock']}
    except RecordConflict as err:
        raise ApiError(str(err),409,conflict=True) from err
    except ValueError as err:
        raise ApiError(str(err),400) from err


def inventory_history_payload(token, record_id, after_tick='', after_id=''):
    require_entity_read_access(token, 'inventory')
    if not isinstance(record_id, str) or not record_id or len(record_id) > 128:
        raise ApiError('庫存識別碼無效。',400)
    try:
        page = list_records('audits',1,50,audit_record_id=record_id,audit_entity='inventory',**_cursor_options(after_tick,after_id))
    except ValueError as err:
        raise ApiError(str(err),400) from err
    fields = ('id','recordId','action','before','after','inventoryBefore','inventoryAfter',
              'changedAt','user','reason','inputQuantity','inputUnit','baseQuantity','baseUnit','conversionFactor')
    page['items'] = [{key: row[key] for key in fields if key in row} for row in page['items']]
    return page


def inventory_export_payload(token, query='', page=1, after_tick='', after_id='', snapshot='', inventory_sort=''):
    require_entity_read_access(token, 'inventory')
    try:
        if snapshot == '1':
            return list_records('inventory', query=query, inventory_sort=inventory_sort, inventory_snapshot=True)
        return list_records('inventory', page, 250, query, **_cursor_options(after_tick, after_id))
    except ValueError as err:
        raise ApiError(str(err), 400) from err


def inventory_import_payload(token, payload):
    account = require_entity_access(token, 'inventory')
    rows = payload.get('items') if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10000:
        raise ApiError('請匯入 1 至 10,000 筆庫存資料。', 400)
    existing = {}
    for item in _all_records('inventory'):
        existing.setdefault(str(item.get('material') or item.get('name') or '').strip(), []).append(item)
    seen = set()
    writes, guards = [], {}
    changed_at = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    for index, row in enumerate(rows, 2):
        if not isinstance(row, dict):
            raise ApiError(f'第 {index} 列格式錯誤。', 400)
        name = row.get('material')
        if not isinstance(name, str) or not (name := name.strip()) or name in seen:
            raise ApiError(f'第 {index} 列品項為空白或重複。', 400)
        for field in ('stock', 'safetyStock'):
            value = row.get(field)
            if not _valid_inventory_quantity(value):
                raise ApiError(f'第 {index} 列庫存與安全庫存須為非負數字。', 400)
        seen.add(name)
        matches = existing.get(name, [])
        if len(matches) > 1:
            raise ApiError(f'庫存品項「{name}」已有重複資料，請先核對清單。', 409, conflict=True)
        previous = matches[0] if matches else {}
        if '_previewId' in row or '_previewVersion' in row:
            expected_id = row.get('_previewId')
            expected_version = row.get('_previewVersion')
            if (not isinstance(expected_id, str) or type(expected_version) is not int
                    or expected_version < 0):
                raise ApiError(f'第 {index} 列預覽資料無效，請重新預覽。', 400)
            if (expected_id != str(previous.get('id') or '')
                    or expected_version != int(previous.get('_updatedAt') or 0)):
                raise ApiError(f'庫存品項「{name}」已更新，整份匯入未寫入，請重新預覽。', 409, conflict=True)
        record_id = previous.get('id') or str(uuid.uuid4())
        guards[('inventory', record_id)] = int(previous.get('_updatedAt') or 0)
        values = {field: str(row.get(field) or '').strip() for field in ('unit', 'category', 'note')}
        values['unit'] = values['unit'] or 'kg'
        data = {**previous, **values, 'material': name, 'stock': row['stock'],
                'safetyStock': row['safetyStock'], 'updatedAt': changed_at}
        data.pop('_updatedAt', None)
        if str(previous.get('unit') or 'kg').strip() != values['unit']:
            data.pop('unitConversions', None)
        writes.append(('inventory', record_id, data))
        writes.extend(inventory_audit(account, record_id, previous or None, data, 'import'))
        writes.extend(low_stock_notice(account, record_id, previous or None, data))
    try:
        write_record_batch(writes, expected_versions=guards, unique_inventory=True)
    except RecordConflict as err:
        raise ApiError(f'{err} 整份庫存匯入未寫入，請重新核對後再試。', 409, conflict=True) from err
    return {'ok': True, 'imported': len(rows)}


def reorder_orders_payload(token, payload):
    require_entity_access(token, 'orders')
    items = payload.get('orders') if isinstance(payload, dict) else None
    if not isinstance(items, list) or not 2 <= len(items) <= 500:
        raise ApiError('invalid order list', 400)
    ids = [item.get('id') if isinstance(item, dict) else None for item in items]
    if any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
        raise ApiError('invalid or duplicate order id', 400)
    writes, guards, rows = [], {}, []
    for position, item in enumerate(items):
        expected = item.get('_expectedVersion')
        if not isinstance(expected, int) or isinstance(expected, bool) or expected < 0:
            raise ApiError('排序資料缺少版本，請重新整理後再試。', 409, conflict=True)
        row = get_record('orders', item['id'])
        if not row or int(row.get('_updatedAt') or 0) != expected:
            raise ApiError('工單已被更新或重新排序，本次排序未儲存，請核對後再試。', 409, conflict=True)
        guards[('orders', item['id'])] = expected
        rows.append(row)
    # Keep this page's existing rank slots instead of assigning page two the
    # same 0..N ranks as page one. Legacy missing ranks retain the old fallback.
    import math
    slots = [row.get('sortOrder') for row in rows]
    valid_slots = all(isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) for value in slots)
    slots = sorted(slots) if valid_slots and len(set(slots)) == len(slots) else list(range(len(rows)))
    for position,row in enumerate(rows):
        writes.append(('orders', row['id'], {**{k:v for k,v in row.items() if k != '_updatedAt'}, 'sortOrder':slots[position]}))
    try:
        result = write_record_batch(writes, expected_versions=guards)
    except RecordConflict as err:
        raise ApiError('工單已被更新或重新排序，本次排序未儲存，請核對後再試。', 409, conflict=True) from err
    return {**result, 'orders':[{'id':item['id'], 'sortOrder':slots[position]} for position,item in enumerate(items)]}

def move_order_payload(token, payload):
    require_entity_access(token,'orders')
    if not isinstance(payload,dict) or not all(isinstance(payload.get(key),str) and 0<len(payload[key])<=128 for key in ['id','targetId']) or not isinstance(payload.get('after',False),bool):
        raise ApiError('invalid move',400)
    from api.records import move_order_record
    try:return move_order_record(payload['id'],payload['targetId'],payload.get('after',False))
    except RecordConflict as err:raise ApiError(str(err),409,conflict=True) from err

def delete_entity_payload(token,entity,record_id,expected_version=None,require_version=False):
    account = require_entity_access(token,entity)
    if entity == 'audits' and protected_history(get_record(entity, record_id)):
        raise ApiError('庫存異動紀錄不可直接刪除。',403)
    if entity=='orders':
        order = get_record('orders', record_id)
        if require_version and expected_version is None:
            raise ApiError('刪除前必須核對工單版本，請重新整理後再試。',409,conflict=True)
        if expected_version is not None:
            try: expected_version=parse_record_version(expected_version)
            except ValueError:raise ApiError('invalid record version',400)
            if expected_version != int((order or {}).get('_updatedAt') or 0):
                raise ApiError('這張工單已被其他人更新，已取消刪除，請先核對最新資料。',409,conflict=True)
        order_number = str((order or {}).get('orderNumber') or '').strip().lower()
        candidates = _related_receivables([record_id], {order_number})
        exact = [row for row in candidates if row.get('orderId') == record_id]
        legacy = [row for row in candidates if order_number and not row.get('orderId')
                  and str(row.get('orderNumber') or '').strip().lower() == order_number]
        ambiguous = legacy and any(row.get('id') != record_id and
                                   str(row.get('orderNumber') or '').strip().lower() == order_number
                                   for row in _orders_by_number({order_number}))
        if ambiguous:
            raise ApiError('有舊應收款可能屬於此工單，請先核對關聯再刪除。', 409, conflict=True)
        linked = exact + legacy
        if len(linked) > 1 or any(keep_receivable(row, adjusted_receivable_terms(row, order or {})) for row in linked):
            raise ApiError('這張工單已有財務紀錄，請先請財務人員核對帳款。', 409, conflict=True)
        guards={('orders',record_id):int((order or {}).get('_updatedAt') or 0)}
        guards.update({('receivables',row['id']):int(row.get('_updatedAt') or 0) for row in linked})
        try:result=write_record_batch([], [('orders',record_id),*(('receivables',row['id']) for row in linked)],
                                      expected_versions=guards, deleting_order_link=(record_id, order_number))
        except RecordConflict as err:raise ApiError(str(err),409,conflict=True) from err
        return {**result,'id':record_id,'deletedLinkedReceivables':len(linked)}
    if entity in FINANCE_FIELDS:
        current = get_record(entity,record_id)
        if current and has_payment_history(entity,current):
            raise ApiError('此款項已有收付款紀錄，請先核對並使用退款或沖銷流程，不可直接刪除。',409,conflict=True)
        # Bind even legacy deletion calls to the checked row, not a later payment.
        if current and expected_version is None and not require_version:
            expected_version = current['_updatedAt']
    if expected_version is None:
        if require_version:
            raise ApiError('刪除前必須核對資料版本，請重新整理後再試。', 409, conflict=True)
        if entity != 'inventory':
            return delete_record(entity, record_id)
        previous = get_record(entity, record_id)
        if not previous:
            return delete_record(entity, record_id)
        expected_version = previous['_updatedAt']
    try:
        version = parse_record_version(expected_version)
        if version <= 0:
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise ApiError('資料版本無效，請重新整理後再試。', 400) from None
    try:
        writes = []
        if entity == 'inventory':
            previous = get_record(entity, record_id)
            if not previous or previous['_updatedAt'] != version:
                raise RecordConflict('庫存已更新，請重新核對。')
            writes = inventory_audit(account, record_id, previous, None, 'delete')
        result = write_record_batch(writes, [(entity, record_id)], expected_versions={(entity, record_id): version})
    except RecordConflict as err:
        raise ApiError('資料已由其他人更新，已取消刪除，請先核對最新資料。', 409, conflict=True) from err
    return {**result, 'id': record_id}
def customer_activity(token, customer_id):
    account = require_entity_access(token, 'customers')
    if not account_can_view(account, 'ordersView'):
        raise ApiError('permission denied', 403)
    if not isinstance(customer_id, str) or not customer_id.strip() or not get_record('customers', customer_id):
        raise ApiError('查無客戶', 404)
    page = list_records('orders', 1, 20, billing_id=customer_id)
    keys = ('id', 'orderNumber', 'status', 'orderDate', 'glossType', 'sheetCount', 'address', 'totalPrice')
    return {'ok': True, 'total': page['total'],
            'items': [{key: row.get(key) for key in keys} for row in page['items']]}


def recycle_page(token, tick='', rid=''):
    require_backup_admin(token)
    from api.records import deleted_orders
    if bool(tick) != bool(rid) or (tick and (not tick.isdecimal() or len(tick) > 16)):
        raise ApiError('分頁位置無效', 400)
    rows = deleted_orders(before=(int(tick), rid) if tick else None)
    fields = ('id','orderNumber','billingCustomer','deletedAt','orderDate','status')
    return {'ok':True, 'more':len(rows)>50, 'items':[{k:r.get(k) for k in fields} for r in rows[:50]]}


def restore_deleted_order(token, payload):
    account = require_account(token)
    if account.get('role') != 'admin':
        raise ApiError('admin role required', 403)
    from api.records import deleted_orders
    if not isinstance(payload,dict) or not isinstance(payload.get('id'),str) or not payload['id']:
        raise ApiError('缺少工單識別碼',400)
    rid = payload['id']
    rows = deleted_orders(rid)
    if not rows or rows[0]['deletedAt'] != payload.get('deletedAt'):
        raise ApiError('工單已還原、變更或逾期。',409,conflict=True)
    row = rows[0]
    deleted_at = row.pop('deletedAt')
    row.pop('_recycledAt', None)
    row.pop('_saveOperation',None)
    number = str(row.get('orderNumber') or '').strip()
    if not number or _related_receivables([rid], {number.lower()}):
        raise ApiError('缺少工號或已有關聯帳款，請先人工核對。',409,conflict=True)
    writes, deletes, guards = prepare_order_write(account,rid,row,dict(row),receivables=[])
    guards[('orders',rid)] = 0
    writes.append(('audits',str(uuid.uuid4()),dict(orderNumber=number,recordId=rid,field='復原工單',
        before='已刪除',after=row.get('status'),user=account.get('display') or account.get('username'),
        changedAt=datetime.now(timezone.utc).isoformat(),device='回收桶')))
    try:
        return write_record_batch(writes,deletes,expected_versions=guards,unique_orders=True,
            unique_receivable_links=True,restore_order=(rid,deleted_at),deleting_order_link=(rid,number.lower()))
    except RecordConflict as err:
        raise ApiError(str(err),409,conflict=True) from err


def require_backup_admin(token):
    account = require_account(token)
    if account.get('role') != 'admin':
        raise ApiError('admin role required', 403)
    return account


def require_admin_confirmation(token, account, payload, peer=None):
    """Recheck the current administrator's own password in the same request."""
    password = payload.get('adminPassword') if isinstance(payload, dict) else None
    if not isinstance(password, str) or not password:
        raise ApiError('請再次輸入目前管理員帳號的密碼。', 400)
    username = storage.normalize_username(account.get('username'))
    def verify():
        confirmed = authenticate_user(username, password)
        return bool(confirmed and confirmed.get('role') == 'admin'
                    and confirmed.get('id') == account.get('id'))
    # Share the login attempt budget, including direct callers with no HTTP peer.
    if not username or not auth_attempts.verify('login', username, peer or 'unknown', verify):
        raise ApiError('管理員身分再次驗證失敗。', 403)
    current = verify_session_token(token)
    if not current or current.get('role') != 'admin' or current.get('id') != account.get('id'):
        raise ApiError('帳號權限已變更，請重新登入。', 403)


def clear_test_data_payload(token, payload, peer=None):
    account = require_backup_admin(token)
    require_admin_confirmation(token, account, payload, peer)
    return backup_service.clear_test_data(payload)


def backup_payload(token):
    require_backup_admin(token)
    return backup_service.export_payload()


def customer_links_payload(token, payload=None):
    require_backup_admin(token)
    from api.migrate import migrate_customer_links
    if payload is None:
        return {'ok': True, **migrate_customer_links()}
    preview = payload.get('preview') if isinstance(payload, dict) else None
    if not isinstance(preview, str) or len(preview) != 64 or any(ch not in '0123456789abcdef' for ch in preview):
        raise ApiError('請先預覽客戶配對結果。', 400)
    return {'ok': True, **migrate_customer_links(True, expected_preview=preview)}


def restore_preview_payload(token, payload):
    account = require_backup_admin(token)
    return backup_service.preview_restore(payload, [account.get("id"), account.get("username"), token])


def restore_points_payload(token, point_id=''):
    require_backup_admin(token)
    return backup_service.restore_points(point_id)


def restore_backup_payload(token, payload, peer=None):
    account = require_backup_admin(token)
    require_admin_confirmation(token, account, payload, peer)
    return backup_service.restore_backup(payload, [account.get("id"), account.get("username"), token])


def changes_payload(token,since=0,limit=1000):
    account=require_account(token)
    try:
        since = max(0, int(since or 0))
        limit = max(1, min(5000, int(limit or 1000)))
    except (TypeError, ValueError, OverflowError) as err:
        raise ApiError('同步游標或筆數無效。',400) from err
    if since > 2**63 - 1:
        raise ApiError('同步游標無效。',400)
    result=changes_since(since,limit)
    result['changes']=[{**row,'data':visible_record(account,row.get('entity'),row.get('data') or {})} for row in result['changes'] if account_can_read_entity(account,row.get('entity'))]
    return result
def _all_records(entity, query=''):
    if storage.DATABASE_URL and not query:
        return snapshot_entity(entity)
    first=list_records(entity,1,500,query) if query else list_records(entity,1,500);rows=list(first['items'])
    for page in range(2,first.get('pages', 1)+1):rows.extend((list_records(entity,page,500,query) if query else list_records(entity,page,500))['items'])
    return rows
def _number(value):
    import math
    try:
        number = float(value or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return number if math.isfinite(number) else 0.0
def _fill_recognized_customer_address(recognized):
    downstream=str(recognized.get('downstream') or '').strip()
    if not downstream:return recognized
    customers = _all_records('customers', downstream)
    key = downstream.casefold()
    names = [(row, str(row.get('name') or '').strip()) for row in customers if row.get('active') is not False]
    exact = [row for row, name in names if name.casefold() == key]
    customer = exact[0] if len(exact) == 1 else None
    if not exact:
        candidates = list(dict.fromkeys(name for _, name in names if key in name.casefold()))[:3]
        if candidates:
            recognized['customerCandidates'] = {'downstream': candidates}
            recognized['reviewFields'] = list(dict.fromkeys([*(recognized.get('reviewFields') or []), 'downstream']))
    image_address = str(recognized.get('address') or '').strip()
    master_address = str((customer or {}).get('address') or '').strip()
    if image_address:
        recognized['addressSource'] = 'image-downstream-destination'
        if master_address and master_address != image_address:
            recognized['customerAddress'] = master_address
            recognized['reviewFields'] = list(dict.fromkeys([*(recognized.get('reviewFields') or []), 'address']))
    elif master_address:
        recognized['downstream'] = customer.get('name') or downstream
        recognized['address'] = master_address
        recognized['addressSource'] = 'customer-system'
    return recognized
def _customer_names_for_ai():
    rows=list_records('customers',1,200).get('items') or []
    names=[]
    for row in rows:
        if row.get('active') is False:continue
        name=str(row.get('name') or '').strip()
        if name and name not in names:names.append(name)
    return names[:80]
def operations_summary_payload(token):
    account = require_account(token)
    if not account_can_view(account, 'opsCenterView'):
        raise ApiError('permission denied', 403)
    today = datetime.now(TAIPEI).date()
    limit = int(_number((read_state().get('settings') or {}).get('orderWarningDays')) or 3)
    return summarize_operations(today, limit, lambda: _all_records('orders'))


def report_payload(token):
    account=require_account(token)
    require_finance(account)
    orders=_all_records('orders');receivables=_all_records('receivables');payables=_all_records('payables');inventory=_all_records('inventory')
    return {'ok': True, 'summary': {
        'ordersLoaded': len(orders),
        'pendingOrders': sum(row.get('status') not in {'已完成', '已送出', '已取消'} for row in orders),
        'receivableOutstanding': outstanding_balance(receivables, 'received'),
        'payableOutstanding': outstanding_balance(payables, 'paid'),
        'lowInventory': sum(_number(row.get('stock')) <= _number(row.get('safetyStock')) for row in inventory),
    }}


def finance_overview_payload(token, start=None, end=None):
    require_finance(require_account(token))
    return finance_service.overview_payload(start, end)


def finance_data_payload(token):
    require_finance(require_account(token))
    return finance_service.details_payload()


def finance_entry_payload(token, number):
    require_finance(require_account(token))
    return finance_service.entry_payload(number)


def finance_reports_payload(token, start, end, month, pages, export, customer):
    require_finance(require_account(token))
    return finance_service.report_payload(start, end, month, pages, export, customer)


def finance_invoice_payload(token, after_tick, after_id, full):
    require_finance(require_account(token))
    return finance_service.invoice_payload(after_tick, after_id, full)


def finance_concerns_payload(token, start, end):
    require_finance(require_account(token))
    return finance_service.concerns_payload(start, end)


def finance_action_payload(token, payload):
    account = require_account(token)
    require_finance(account)
    return finance_service.action_payload(payload, account)


def finance_movements_payload(token, entity, record_id, after_tick='', after_id=''):
    require_finance(require_account(token))
    if entity not in FINANCE_FIELDS or not isinstance(record_id,str) or not record_id or len(record_id)>128:
        raise ApiError('請選擇有效的款項。',400)
    try:
        return list_records('financeMovements',1,50,movement_record_id=record_id,movement_entity=entity,**_cursor_options(after_tick,after_id))
    except ValueError as err:
        raise ApiError(str(err),400) from err


def finance_statement_orders_payload(token, customer_id, month, include_pending):
    require_finance(require_account(token))
    return finance_service.statement_payload(customer_id, month, include_pending)


def line_status_payload(token):
    account=require_account(token)
    if not account_can_view(account,'notificationsView'):raise ApiError('permission denied',403)
    from api.line_bot import line_status_payload as build_line_status
    return build_line_status()
def configure_line_destination_payload(token,payload):
    account=require_account(token)
    if account.get('role')!='admin':raise ApiError('admin role required',403)
    if not isinstance(payload,dict):raise ApiError('invalid json',400)
    destination_id=str(payload.get('id') or '').strip()
    access_mode=str(payload.get('accessMode') or '').strip().lower()
    customer_name=str(payload.get('customerName') or '').strip()
    customer_id=str(payload.get('customerId') or '').strip()
    if not destination_id:raise ApiError('missing destination id',400)
    if access_mode not in {'internal','customer'}:raise ApiError('invalid LINE access mode',400)
    if access_mode=='customer' and not (customer_id or customer_name):raise ApiError('customer group requires customer',400)
    current=get_record('lineDestinations',destination_id)
    if not current:raise ApiError('LINE destination not found',404)
    version = payload.get('expectedVersion')
    if type(version) is not int or version != current.get('_updatedAt'):
        bound = current.get('customerName') or '尚未指定客戶'
        raise ApiError(f'群組設定已更新，目前為「{bound}」。請核對後再儲存。',409,conflict=True)
    updated={key:value for key,value in current.items() if key != '_updatedAt'}
    guards = {('lineDestinations', destination_id): version}
    updated.pop('customerId', None)
    if access_mode == 'customer':
        if customer_id:
            customer = get_record('customers', customer_id)
            if not customer or customer.get('active') is False or not str(customer.get('name') or '').strip():
                raise ApiError('找不到可綁定的客戶，請重新選擇。', 409, conflict=True)
            customer_name = str(customer['name']).strip()
            updated['customerId'] = customer_id
            guards[('customers', customer_id)] = customer['_updatedAt']
        else:
            matched_id = customer_ids_by_name([customer_name]).get(customer_name.lower())
            if matched_id:
                updated['customerId'] = matched_id
    updated.update(accessMode=access_mode,customerName=customer_name if access_mode=='customer' else '')
    try:result=write_record_batch([('lineDestinations',destination_id,updated)],expected_versions=guards)
    except RecordConflict as err:raise ApiError('群組設定已更新，請重新檢查後再儲存。',409,conflict=True) from err
    return {'ok':True,'destination':{'id':destination_id,'version':(result or {}).get('updatedAt'),'customerId':updated.get('customerId',''),'accessMode':access_mode,'customerName':updated.get('customerName') or ''}}
def send_line_payload(token,payload):
    account=require_account(token)
    if not account_can_view(account,'notificationsView'):raise ApiError('permission denied',403)
    if payload is not None and not isinstance(payload,dict):raise ApiError('invalid json',400)
    if (payload or {}).get('manual') is not True:raise ApiError('automatic LINE push is disabled',403)
    from api.line_bot import LineBotError, send_line_message
    try:
        if 'requestId' not in payload:
            return send_line_message(payload.get('message'))
        try:
            key = uuid.UUID(str(payload['requestId']))
        except ValueError as err:
            raise ApiError('推播識別碼無效。', 400) from err
        targets = payload.get('destinations')
        if targets is not None and (not isinstance(targets, list) or not all(isinstance(item, str) for item in targets)):
            raise ApiError('重試對象格式錯誤。', 400)
        return send_line_message(payload.get('message'), key, targets, owner=account.get('id') or account.get('username') or '')
    except LineBotError as err:raise ApiError(str(err),err.status) from err
def _format_customer_phone(value):
    text=str(value or '').strip()
    digits=''.join(ch for ch in text if ch.isdigit())
    if digits.startswith('02'):digits=digits[2:]
    if len(digits)==8:return f'{digits[:4]}-{digits[4:]}'
    return text
def import_customers_payload(token,payload):
    account=require_account(token)
    if account.get('role')!='admin':raise ApiError('admin role required',403)
    if not isinstance(payload,dict):raise ApiError('invalid json',400)
    rows=payload.get('customers')
    if not isinstance(rows,list) or not rows:raise ApiError('missing customers',400)
    customers = {row['id']: row for row in _all_records('customers')}
    names = {}
    tax_ids = {}

    def index_customer(record):
        name_key = str(record.get('name') or '').strip().casefold()
        tax_key = str(record.get('taxId') or '').strip()
        names.setdefault(name_key, set()).add(record['id'])
        if tax_key:
            tax_ids.setdefault(tax_key, set()).add(record['id'])

    for customer in customers.values():
        index_customer(customer)
    updates = {}
    guards = {}
    results = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not str(row.get('name') or '').strip():
            raise ApiError(f'第 {index} 筆缺少客戶名稱。', 400)
        name = str(row['name']).strip()
        tax = str(row.get('taxId') or '').strip()
        if tax and (not tax.isascii() or not tax.isdigit() or len(tax) != 8):
            raise ApiError(f'第 {index} 筆統編應為八位數字。', 400)
        match_ids = names.get(name.casefold(), set()) | tax_ids.get(tax, set())
        matches = [customers[rid] for rid in match_ids]
        if len(matches) > 1 or (matches and tax and matches[0].get('taxId') not in (None, '', tax)):
            raise ApiError(f'第 {index} 筆「{name}」的名稱與統編需要核對。', 409)
        previous = matches[0] if matches else {}
        rid = str(previous.get('id') or row.get('id') or uuid.uuid4())
        if rid in customers and not previous:
            raise ApiError(f'第 {index} 筆「{name}」的客戶識別碼已使用。', 409)
        if previous.get('name') and previous['name'].strip().casefold() != name.casefold():
            raise ApiError(f'第 {index} 筆「{name}」與相同統編的客戶名稱不同，請先核對。', 409)
        guards.setdefault(('customers', rid), int(previous.get('_updatedAt') or 0))
        record = {'role':'上游', 'taxId':'', 'address':'', 'phone':'', 'active':True,
                  **previous, 'id':rid, 'name':name}
        record.pop('_updatedAt', None)
        for field in ('role','address','phone','fax','taxId'):
            value = str(row.get(field) or '').strip()
            if value:
                record[field] = _format_customer_phone(value) if field == 'phone' else value
        if record['role'] == '客人':
            record['role'] = '上游'
        if record['role'] not in {'上游','下游','兩者'}:
            raise ApiError(f'第 {index} 筆客戶角色錯誤。', 400)
        if isinstance(row.get('active'), bool):
            record['active'] = row['active']
        updates[rid] = customers[rid] = record
        index_customer(record)
        results.append({'id':rid,'name':name,'mode':'updated' if previous else 'created'})
    try:
        write_record_batch([('customers', rid, row) for rid,row in updates.items()], expected_versions=guards)
    except RecordConflict as err:
        raise ApiError(str(err), 409, conflict=True) from err
    return {'ok':True,'count':len(results),'results':results}

def user_action_payload(token,payload,peer=None):
    if not isinstance(payload,dict):raise ApiError('invalid json',400)
    action=str(payload.get('action') or '').strip().lower()
    if action=='register':raise ApiError('public registration disabled',403)
    if action=='login':
        username=str(payload.get('username') or '').strip();password=str(payload.get('password') or '')
        if not username or not password:raise ApiError('missing login fields',400)
        result=auth_attempts.verify('login',storage.normalize_username(username),peer,
                                    lambda: authenticate_user_with_session(username,password,include_state=True))
        if not result:raise ApiError('invalid credentials',401)
        account,session,source_state=result
        return {'ok':True,'account':account,'token':session,'bootstrap':build_bootstrap_payload(account,include_pages=False,source_state=source_state)}
    if action=='verify_finance_password':
        account=require_account(token)
        if not account_can_view(account,'financeView'):raise ApiError('finance role required',403)
        password=str(payload.get('password') or '')
        if not password:raise ApiError('missing finance password',400)
        if not auth_attempts.verify('finance',account.get('id') or account.get('username'),peer,
                                    lambda: verify_finance_module_password(password)):
            raise ApiError('invalid finance password',401)
        return {'ok':True,'token':create_session_token(account,finance_unlocked=True),'financeUntil':int(time.time())+15*60}
    if action=='create_account':
        account=require_account(token)
        if account.get('role')!='admin':raise ApiError('admin role required',403)
        require_admin_confirmation(token, account, payload, peer)
        username=str(payload.get('username') or '').strip();password=str(payload.get('password') or '');display=str(payload.get('display') or '').strip();role=str(payload.get('role') or 'viewer').strip()
        if role not in VALID_ROLES:raise ApiError('invalid role',400)
        if not username or len(password)<8:raise ApiError('username required and password must be at least 8 characters',400)
        try:created=register_user(username,password,display or username,role,source='admin-created',allowed_views=normalize_allowed_views(payload.get('allowedViews'),role))
        except ValueError as err:raise ApiError(str(err),409) from err
        return {'ok':True,'account':created}
    if action=='list_accounts':
        account=require_account(token)
        if account.get('role')!='admin':raise ApiError('admin role required',403)
        return {'ok':True,'accounts':[account_for_permissions(user) for user in read_users()]}
    if action=='update_account_permissions':
        account=require_account(token)
        if account.get('role')!='admin':raise ApiError('admin role required',403)
        require_admin_confirmation(token, account, payload, peer)
        user_id=str(payload.get('id') or '').strip();username=str(payload.get('username') or '').strip().lower();role=str(payload.get('role') or '').strip()
        if role and role not in VALID_ROLES:raise ApiError('invalid role',400)
        try:target=update_user_permissions(user_id,username,role,payload.get('allowedViews'),payload.get('expectedVersion'))
        except AccountConflict as err:raise ApiError(str(err),409,conflict=True) from err
        if not target:raise ApiError('account not found',404)
        return {'ok':True,'account':target}
    if action=='change_finance_password':
        account=require_account(token)
        if account.get('role')!='admin':raise ApiError('admin role required',403)
        require_admin_confirmation(token, account, payload, peer)
        password=str(payload.get('password') or '')
        try:change_finance_module_password(password)
        except ValueError as err:raise ApiError(str(err),400) from err
        return {'ok':True}
    if action=='update_settings':
        account=require_account(token)
        if account.get('role')!='admin':raise ApiError('admin role required',403)
        settings=payload.get('settings')
        if not isinstance(settings,dict):raise ApiError('invalid settings',400)
        field_versions = payload.get('expectedFieldVersions')
        if field_versions is not None:
            if not isinstance(field_versions, dict) or not settings or field_versions.keys() != settings.keys():
                raise ApiError('設定欄位版本不完整。', 400)
            try:
                result = update_settings_if_version(settings, payload.get('expectedVersion'), field_versions)
            except ValueError as err:
                raise ApiError(str(err), 400) from err
            if result is not None:
                tick, merged = result
                return {'ok': True, 'syncTick': tick, 'settings': merged, 'settingsVersion': settings_version(merged),
                        'settingsFieldVersions': settings_field_versions(merged)}
            raise ApiError('同一個設定已由其他人更新，請重新核對。你的修改仍保留。', 409, conflict=True)
        tick=update_settings_if_version(settings,payload.get('expectedVersion'))
        if tick is None:raise ApiError('設定已由其他人更新；你的修改仍保留，請先複製備份，再重新整理核對。',409,conflict=True)
        return {'ok':True,'syncTick':tick,'settingsVersion':settings_version(settings)}
    raise ApiError('unsupported action',400)
def optimize_trip_payload(token,payload):
    account=require_account(token)
    if not account_can_view(account,'tripsView'):raise ApiError('permission denied',403)
    if not isinstance(payload,dict):raise ApiError('invalid json',400)
    try:return optimize_trip(payload)
    except ValueError as err:raise ApiError(str(err),400) from err
def trip_orders_payload(token, page=1, query='', selected='', after_tick='', after_id=''):
    account = require_account(token)
    if not account_can_view(account, 'tripsView'):
        raise ApiError('permission denied', 403)
    ids = list(dict.fromkeys(filter(None, str(selected).split(','))))
    if len(ids) > 200 or any(len(order_id) > 128 for order_id in ids):
        raise ApiError('待配送工單選取數量超過上限。', 400)
    try:
        paging = _cursor_options(after_tick, after_id)
        result = list_records('orders', page, 100, query, for_dispatch=True, **paging)
    except ValueError as err:
        raise ApiError(str(err), 400) from err
    by_id = {row['id']: row for row in result['items']}
    by_id.update({row['id']: row for row in get_records_by_ids('orders', [rid for rid in ids if rid not in by_id])})
    selected_rows = [by_id.get(order_id) for order_id in ids]
    result['items'] = [visible_record(account, 'orders', row) for row in result['items']]
    result['selected'] = [visible_record(account, 'orders', row) for row in selected_rows
                          if row and (str(row.get('status') or '').strip() or '未完成') in {'未完成', '已完成'}]
    return result


def execute_trip_payload(token,payload):
    account=require_account(token)
    if not account_can_view(account,'tripsView'):raise ApiError('permission denied',403)
    if not isinstance(payload,dict) or not isinstance(payload.get('orderIds'),list):
        raise ApiError('orderIds required',400)

    order_ids=[]
    for value in payload['orderIds']:
        order_id=str(value or '').strip()
        if order_id and order_id not in order_ids:order_ids.append(order_id)
    if not order_ids:raise ApiError('select at least one order',400)
    if len(order_ids)>200:raise ApiError('too many orders',400)

    expected = payload.get('expectedVersions')
    if expected is not None and (not isinstance(expected, dict) or any(
        type(expected.get(order_id)) is not int or expected[order_id] <= 0 for order_id in order_ids
    )):
        raise ApiError('工單版本不完整，請重新載入待配送清單。', 400)

    orders = get_records_by_ids('orders', order_ids) if storage.DATABASE_URL else _all_records('orders')
    orders_by_id = {row['id']: row for row in orders}
    numbers = {str(row.get('orderNumber') or '').strip() or f"ORDER-{row['id']}" for row in orders}
    receivables = _related_receivables(order_ids, numbers)
    legacy_numbers = {str(row.get('orderNumber') or '').strip() for row in receivables if not row.get('orderId')}
    possible_duplicates = _orders_by_number(legacy_numbers) if legacy_numbers else []
    changed_at = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    writes, deletes, guards, updated_orders, missing = [], [], {}, [], []
    already_sent = 0
    for order_id in order_ids:
        source = orders_by_id.get(order_id)
        if not source:
            if expected is not None:
                raise ApiError('待配送工單已變更，整趟未更新。請重新核對路線。', 409, conflict=True)
            missing.append(order_id)
            continue
        status = str(source.get('status') or '').strip() or '未完成'
        if status == '已送出' and expected is None:
            already_sent += 1
            continue
        if (status not in {'未完成', '已完成'} or
                expected is not None and expected[order_id] != source.get('_updatedAt')):
            raise ApiError('待配送工單已變更，整趟未更新。請重新核對路線。', 409, conflict=True)
        order = {key: value for key, value in source.items() if key != '_updatedAt'}
        order.update(status='已送出', updatedAt=changed_at)
        batch, removals, reasons = prepare_order_write(account, order_id, order, source, receivables, possible_duplicates)
        writes.extend(batch)
        deletes.extend(removals)
        guards.update(reasons)
        updated_orders.append(order)

    if writes:
        try:
            saved = write_record_batch(writes, deletes, expected_versions=guards, unique_orders=True, unique_receivable_links=True)
        except RecordConflict as err:
            raise ApiError('工單或帳款已變更，整趟未更新。請重新核對路線。', 409, conflict=True) from err
        updated_orders = [{**order, '_updatedAt': saved['updatedAt']} for order in updated_orders]

    return {
        'ok':True,
        'processed':len(order_ids)-len(missing),
        'updated':len(updated_orders),
        'alreadySent':already_sent,
        'skippedCompleted':0,
        'missing':missing,
        'orders':[visible_record(account,'orders',row) for row in updated_orders],
    }
def pricing_quote_payload(token,payload):
    account=require_account(token)
    if not account_can_view(account,'ordersView'):raise ApiError('permission denied',403)
    if not isinstance(payload,dict):raise ApiError('invalid json',400)
    try:
        settings=(read_state().get('settings') or {}).get('moduleInternals',{}).get('orders',{}).get('pricingRules')
        customer=str(payload.get('customer') or '').strip().lower()
        prices = customer_price_rules(customer) if customer else ()
        return {'ok': True, **calculate_customer_quote(payload, settings, customer, prices)}
    except ValueError as err:raise ApiError(str(err),400) from err
def recognize_order_payload(token,payload):
    account=require_account(token)
    if not account_can_view(account,'ordersView'):raise ApiError('permission denied',403)
    if not isinstance(payload,dict):raise ApiError('invalid json',400)
    owner = recognition_jobs.owner_id(account)
    corrections = relevant_order_corrections(list_records('aiCorrections', 1, 80).get('items') or [],
                                             str(payload.get('customerHint') or '')[:200])
    customers=_customer_names_for_ai()
    try:job=recognize_order_image(payload.get('image'),payload.get('glossOptions'),corrections,customers,True,True)
    except ValueError as err:raise ApiError(str(err),400) from err
    except OrderRecognitionError as err:raise ApiError(str(err),503) from err
    recognition_jobs.check(job.get('recognitionId'),owner,register=True)
    return {'ok':True,'pending':True,**job}
def recognize_order_status_payload(token,recognition_id=''):
    account=require_account(token)
    if not account_can_view(account,'ordersView'):raise ApiError('permission denied',403)
    if not recognition_id:return {'ok':True,**get_order_recognition_status()}
    recognition_jobs.check(recognition_id,recognition_jobs.owner_id(account))
    try:result=get_order_recognition_result(recognition_id)
    except ValueError as err:raise ApiError(str(err),400) from err
    except OrderRecognitionError as err:raise ApiError(str(err),503) from err
    if result.get('pending'):return {'ok':True,**result}
    customers=_customer_names_for_ai()
    recognized=add_recognition_review(_fill_recognized_customer_address(normalize_recognized_order(result.get('order') or {})),customers)
    return {'ok':True,**result,'order':recognized}
def report_order_correction_payload(token,payload):
    account=require_account(token)
    if not account_can_view(account,'ordersView'):raise ApiError('permission denied',403)
    if not isinstance(payload,dict) or not isinstance(payload.get('changes'),dict):raise ApiError('invalid correction',400)
    allowed={'orderNumber','itemName','orderDate','billingCustomer','upstream','downstream','address','sheetCountText','sheetCount','sizeLength','sizeWidth','sizeUnit','glossType','totalPrice'}
    changes={}
    for key,value in payload['changes'].items():
        if key not in allowed or not isinstance(value,dict) or value.get('wrong')==value.get('correct'):continue
        wrong=value.get('wrong');correct=value.get('correct')
        import math
        for field in (wrong, correct):
            if field is not None and (type(field) not in (str,int,float) or
                                      isinstance(field,float) and not math.isfinite(field)):
                raise ApiError('無效修正值',400)
        if isinstance(wrong,str):wrong=wrong[:200]
        if isinstance(correct,str):correct=correct[:200]
        changes[key]={'wrong':wrong,'correct':correct}
    if not changes:raise ApiError('沒有可回報的修正欄位',400)
    record_id=str(uuid.uuid4())
    upsert_record('aiCorrections',record_id,{'id':record_id,'changes':changes,'confidence':payload.get('confidence'),
                    'documentLayout': normalize_document_layout(payload.get('documentLayout')),
                    'customerHint': str(payload.get('customerHint') or '').strip()[:200],
                    'reportedById':account.get('id'),'reportedAt':int(time.time()*1000),'reportedBy':account.get('username') or account.get('display') or ''})
    return {'ok':True,'savedFields':len(changes)}


# Reapply business fields only. IDs, ordering, transaction metadata and
# completion timestamps remain under server control.
VERSION_FIELDS = dict(orderNumber='工單編號', orderDate='交貨日期', itemName='品名',
    billingCustomer='客戶', upstream='上游', downstream='下游', address='地址',
    sheetCount='計算張數', sheetCountText='數量', sizeLength='天', sizeWidth='地',
    sizeUnit='尺寸單位', sizeNotation='尺寸寫法', pricingMode='計價方式', glossType='上光', machineType='級距', unitPrice='單價',
    totalPrice='總價', actualCost='成本', status='狀態', note='備註')


def order_versions(token, number):
    require_backup_admin(token)
    from api.records import order_history
    key = str(number or '').strip().lower()
    if not key:
        raise ApiError('請輸入完整工單編號', 400)
    ids = [r['id'] for r in _orders_by_number({key})
           if str(r.get('orderNumber') or '').strip().lower() == key]
    current = get_record('orders', ids[0]) if len(ids) == 1 else None
    if not current or current.get('orderNumber','').strip().lower() != key:
        raise ApiError('找不到唯一的工單，請核對編號', 404)
    items = []
    for version, old in order_history(ids[0]):
        changes = [[label,current.get(k),old.get(k)] for k,label in VERSION_FIELDS.items()
                   if current.get(k) != old.get(k)]
        if changes:
            items.append(dict(version=version,changes=changes))
    return dict(ok=True,id=ids[0],expected=current['_updatedAt'],items=items)


def revert_version(token, payload):
    account = require_backup_admin(token)
    from api.records import order_history
    if not isinstance(payload,dict) or not isinstance(payload.get('id'),str) or any(
            type(payload.get(k)) is not int for k in ('version','expected')):
        raise ApiError('請重新查詢工單版本',400)
    rid = payload['id']
    current = get_record('orders',rid)
    if not current or current['_updatedAt'] != payload['expected']:
        raise ApiError('工單已變更，請重新比對',409,conflict=True)
    old = dict(order_history(rid)).get(payload['version'])
    if not old or not str(old.get('orderNumber') or '').strip():
        raise ApiError('版本不存在或缺少工單編號',409)
    data = {**current, **{k:old.get(k) for k in VERSION_FIELDS}}
    data.pop('_saveOperation',None)
    data['updatedAt'] = datetime.now(timezone.utc).isoformat()
    numbers = {str(row.get('orderNumber') or '').strip().lower() for row in (data, current)}
    receipts = _related_receivables([rid], numbers)
    if any(current.get(k) != data.get(k) for k in
           ('orderNumber','billingCustomer','upstream','orderDate','status','totalPrice')):
        linked = [row for row in receipts if not row.get('orderId') or row.get('orderId') == rid]
        if len(linked) > 1 or any(keep_receivable(row, adjusted_receivable_terms(row, current)) for row in linked):
            raise ApiError('此版本會影響已收款或人工調整的帳款，請先請財務核對。',409)
    writes,deletes,guards = prepare_order_write(account,rid,data,current,receivables=receipts)
    for field in ('billingCustomerId','upstreamCustomerId','downstreamCustomerId'):
        if old.get(field) and data.get(field) != old[field]:
            raise ApiError('歷史客戶關聯已變動，請人工核對',409)
    writes.append(('audits',str(uuid.uuid4()),dict(recordId=rid,orderNumber=data['orderNumber'],
        field='復原版本',before=current['_updatedAt'],after=payload['version'],
        changedAt=data['updatedAt'],user=account.get('username'),device='版本管理')))
    try:
        return write_record_batch(writes,deletes,expected_versions=guards,unique_orders=True,unique_receivable_links=True)
    except (DuplicateOrderNumber,RecordConflict) as err:
        raise ApiError(str(err),409,conflict=True) from err


def company_suggestions(token, query):
    require_entity_access(token, 'customers')
    from api.records import suggest_companies
    return {'ok':True, 'items':suggest_companies(query)}
