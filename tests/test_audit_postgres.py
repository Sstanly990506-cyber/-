"""Run against an explicitly configured disposable PostgreSQL database in CI."""
import copy
import os
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from unittest.mock import patch

from api import local_ai_records, records, service, storage


@unittest.skipUnless(os.environ.get('AUDIT_TEST_DATABASE_URL'), 'disposable PostgreSQL not configured')
class PostgresAuditTests(unittest.TestCase):
    def setUp(self):
        self.schema = 'audit_' + uuid.uuid4().hex
        source = os.environ['AUDIT_TEST_DATABASE_URL']
        parsed = urlparse(source)
        params = dict(parse_qsl(parsed.query)); params['options'] = f'-csearch_path={self.schema}'
        self.url = urlunparse(parsed._replace(query=urlencode(params)))
        with storage.connect(source) as conn:conn.execute(f'CREATE SCHEMA {self.schema}')
        def cleanup():
            with storage.connect(source) as conn:conn.execute(f'DROP SCHEMA {self.schema} CASCADE')
        self.addCleanup(cleanup)
        for target, name, value in (
            (storage,'DATABASE_URL',self.url), (storage,'STORAGE_READY',True),
            (records,'RECORD_STORAGE_READY',False),
            (service,'verify_session_token',lambda token: {'username':'fixture','role':'admin'}),
        ):
            p=patch.object(target,name,value);p.start();self.addCleanup(p.stop)
        with storage.get_db_connection() as conn:
            conn.execute('CREATE TABLE app_state(id INTEGER PRIMARY KEY,state_json JSONB NOT NULL,updated_at BIGINT NOT NULL)')
            conn.execute('INSERT INTO app_state VALUES(1,%s,1)',(storage.Jsonb({'settings':{'appTitle':'Original'}}),))
        records.ensure_record_storage()

    def save(self, rid, number='WO-1', **changes):
        row={'id':rid,'orderNumber':number,'status':'已完成','totalPrice':1000,**changes}
        return service.upsert_entity_payload('fixture','orders',rid,row)

    def test_simultaneous_duplicate_numbers_cannot_both_commit(self):
        barrier=threading.Barrier(2); original=service.get_record
        def read(entity,rid):
            row=original(entity,rid)
            if entity=='orders':barrier.wait(timeout=10)
            return row
        def create(rid):
            try:self.save(rid);return 200
            except service.ApiError as err:return err.status
        with patch.object(service,'get_record',side_effect=read):
            with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(create,['a','b']))
        self.assertEqual(sorted(statuses),[200,409])
        self.assertEqual(len(records.all_records('receivables')),1)

    def test_customer_line_status_paginates_and_sorts_legacy_after_dates(self):
        from api import line_bot
        for index in range(10):
            records.upsert_record('orders', f'own-{index}', {
                'billingCustomer': '甲股份', 'orderNumber': f'WO-{index}',
                'createdAt': f'2026-10-{index + 1:02d}T00:00:00Z',
                'status': '未完成',
            })
        records.upsert_record('orders', 'old', {
            'billingCustomer': '甲股份', 'orderNumber': 'LEGACY', 'createdAt': '2026-02-31',
        })
        records.upsert_record('orders', 'other', {
            'billingCustomer': '甲-股份', 'orderNumber': 'OTHER', 'status': '未完成',
        })
        records.upsert_record('orders', 'sent', {
            'billingCustomer': '甲股份', 'orderNumber': 'SENT', 'status': '已送出',
        })
        first = line_bot._reply_customer_orders('甲股份')
        self.assertEqual(first.order_ids, tuple(f'own-{i}' for i in range(9, 1, -1)))
        self.assertIn('共 11 筆', first)
        self.assertIn('部分舊工單', first)
        last = line_bot._reply_customer_orders('甲股份', page=99)
        self.assertEqual(last.order_ids, ('own-1', 'own-0', 'old'))
        self.assertEqual(last.page, 2)
        self.assertEqual(line_bot._reply_customer_orders('甲股份', status='已送出').order_ids, ('sent',))

    def test_import_scans_all_customers_and_keeps_missing_contact_fields(self):
        rows = [(str(i), {'id': str(i), 'name': f'客戶{i}', 'address': '原地址',
                         'phone': '原電話', 'role': '兩者'}) for i in range(501)]
        records.write_record_batch([('customers', rid, row) for rid,row in rows])
        result = service.import_customers_payload('fixture', {'customers': [{'name': '客戶0'}]})
        self.assertEqual(result['results'][0]['id'], '0')
        self.assertEqual(records.list_records('customers')['total'], 501)
        customer = records.get_record('customers', '0')
        self.assertEqual((customer['phone'], customer['address'], customer['role']), ('原電話', '原地址', '兩者'))

    def test_fast_line_queries_use_exact_scopes_and_only_customer_fields(self):
        records.upsert_record('lineDestinations', 'legacy-binding', {
            'destinationId': 'G1', 'active': True, 'customerName': '三青-測試',
        })
        records.upsert_record('lineDestinations', 'G2', {'active': False})
        self.assertEqual(records.load_line_destination('G1')['id'], 'legacy-binding')
        self.assertIsNone(records.load_line_destination('legacy-binding'))
        self.assertFalse(records.load_line_destination('G2')['active'])
        for rid, company, code in (
            ('order-a', ' 三青-測試 ', 'WO 123'),
            ('order-b', '三青測試', 'WO123'),
            ('order-c', '別家', 'WO123'),
            ('order-d', '三青-測試', 'WO124'),
        ):
            records.upsert_record('orders', rid, {
                'billingCustomer': company, 'orderNumber': code, 'itemName': '測試品',
                'totalPrice': 999, 'address': '不應在 LINE 查詢中讀取',
            })
        self.assertEqual({row['id'] for row in records.load_line_customer_orders('三青-測試')},
                         {'order-a', 'order-d'})
        match = records.load_line_customer_orders('三青-測試', 'wo123')
        self.assertEqual([row['id'] for row in match], ['order-a'])
        self.assertNotIn('totalPrice', match[0])
        self.assertNotIn('address', match[0])

    def test_dispatch_and_inventory_filters_and_version_guards_in_postgres(self):
        first = self.save('o1', 'RUN-101', status='未完成', downstream='送貨客戶')
        self.save('o2', 'RUN-102', status='已送出', downstream='送貨客戶')
        found = service.trip_orders_payload('fixture', query='送貨客戶', selected='o2')
        self.assertEqual([row['id'] for row in found['items']], ['o1'])
        self.assertEqual(found['selected'], [])
        dispatched = service.execute_trip_payload('fixture', {'orderIds': ['o1'], 'expectedVersions': {'o1': first['updatedAt']}})
        self.assertEqual(dispatched['updated'], 1)
        self.assertEqual(records.get_record('orders', 'o1')['status'], '已送出')
        records.upsert_record('inventory', 'film', {'name': 'Old film', 'stock': 5})
        service.inventory_import_payload('fixture', {'items': [
            {'material': 'Old film', 'stock': 3, 'safetyStock': 0},
            {'material': 'New film', 'stock': 10, 'safetyStock': 2},
        ]})
        exported = service.inventory_export_payload('fixture', query='film')
        self.assertEqual(exported['total'], 2)
        self.assertEqual(records.get_record('inventory', 'film')['stock'], 3)
        self.assertEqual(records.changes_since(first['updatedAt'], 1)['hasMore'], True)

    def test_stale_write_and_renumber_preserve_money(self):
        self.save('o1');stale=records.get_record('orders','o1')
        self.save('o1',totalPrice=1500,_expectedVersion=stale['_updatedAt'])
        with self.assertRaises(service.ApiError):service.upsert_entity_payload('fixture','orders','o1',stale)
        self.assertEqual(records.get_record('orders','o1')['totalPrice'],1500)
        receipt=records.all_records('receivables')[0]
        records.upsert_record('receivables',receipt['id'],{**receipt,'received':300})
        self.save('o1','WO-NEW',totalPrice=1500,_expectedVersion=records.get_record('orders','o1')['_updatedAt'])
        after=records.all_records('receivables')[0]
        self.assertEqual((after['orderId'],after['orderNumber'],after['received']),('o1','WO-NEW',300))

    def test_restore_sql_failure_rolls_back_and_valid_restore_commits_settings(self):
        self.save('original')
        backup=records.export_records();broken=copy.deepcopy(backup)
        broken['orders']=[{'id':'first','orderNumber':'FIRST'},{'id':'fail','orderNumber':'FAIL'}]
        with storage.get_db_connection() as conn:conn.execute("ALTER TABLE app_records ADD CONSTRAINT fixture_failure CHECK(record_id <> 'fail')")
        with self.assertRaises(storage.PsycopgError):records.restore_records(broken,{'settings':{'appTitle':'Bad'}})
        self.assertEqual(records.export_records(),backup)
        self.assertEqual(service.restore_points_payload('fixture')['points'], [])
        self.assertEqual(storage.read_state()['settings']['appTitle'],'Original')
        result = records.restore_records(backup,{'settings':{'appTitle':'Restored'}})
        point = service.restore_points_payload('fixture', result['restorePointId'])['backup']
        self.assertEqual(point['settings']['appTitle'], 'Original')
        self.assertEqual(point['records'], backup)
        self.assertEqual(service.restore_points_payload('fixture')['points'][0]['id'], result['restorePointId'])
        self.assertEqual(storage.read_state()['settings']['appTitle'],'Restored')

    def test_dashboard_sql_counts_all_pages_and_only_unlocked_finance(self):
        records.write_record_batch([('orders',str(i),{'id':str(i),'status':'未完成' if i==0 or i>=100 else '已完成'}) for i in range(150)])
        records.upsert_record('inventory','film',{'stock':1,'safetyStock':10})
        records.upsert_record('receivables','r1',{'amount':100,'received':10})
        summary=service.dashboard_payload('fixture')['summary']
        self.assertEqual((summary['pendingOrders'],summary['lowInventory']),(51,1))
        self.assertNotIn('pendingReceivables',summary)
        with patch.object(service,'verify_session_token',return_value={'role':'finance','financeUntil':10**12}):
            self.assertEqual(service.dashboard_payload('fixture')['summary']['pendingReceivables'],1)

    def test_ai_note_and_browser_edit_use_consistent_lock_order(self):
        records.upsert_record('inventory','film',{'id':'film','stock':40,'note':'original'})
        stale=records.get_record('inventory','film')
        expected=local_ai_records.fingerprint(local_ai_records.inventory_snapshot('film'))
        ai_ready=threading.Event();browser_ready=threading.Event();release=threading.Event()
        fingerprint=local_ai_records.fingerprint;get_record=service.get_record
        def paused_fingerprint(value):
            ai_ready.set()
            if not release.wait(5):raise AssertionError('browser did not reach the write')
            return fingerprint(value)
        def read(entity,rid):
            row=get_record(entity,rid);browser_ready.set();return row
        def browser_edit():
            try:service.upsert_entity_payload('fixture','inventory','film',{**stale,'stock':50});return 200
            except service.ApiError as err:return err.status
        with patch.object(local_ai_records,'fingerprint',side_effect=paused_fingerprint),patch.object(service,'get_record',side_effect=read):
            with ThreadPoolExecutor(max_workers=2) as pool:
                ai=pool.submit(local_ai_records.update_inventory_note,'film',expected,'AI note','fixture')
                self.assertTrue(ai_ready.wait(5))
                browser=pool.submit(browser_edit)
                self.assertTrue(browser_ready.wait(5));release.set()
                self.assertTrue(ai.result(timeout=10)['ok'])
                self.assertEqual(browser.result(timeout=10),409)
        self.assertEqual(records.get_record('inventory','film')['note'],'AI note')
