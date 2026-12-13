"""Run against an explicitly configured disposable PostgreSQL database in CI."""
import copy
import os
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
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

    def test_simultaneous_writes_have_one_winner(self):
        for entity, initial, field in [('inventory', {'stock': 1}, 'stock'),
                                       ('orders', {'orderNumber':'W1','status':'未完成'}, 'sheetCount')]:
            records.upsert_record(entity, 'same', dict(initial, id='same'))
            original = records.get_record(entity,'same')
            def update(value):
                try:
                    service.upsert_entity_payload('fixture', entity, 'same',
                        {**original, field:value, '_expectedVersion':original['_updatedAt']})
                    return 200
                except service.ApiError as err:
                    return err.status
            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertCountEqual(pool.map(update, range(2,6)), [200,409,409,409])

    def test_order_customer_guard_rejects_concurrent_deactivation(self):
        records.upsert_record('customers','fixture-customer',{'name':'fixture company','active':True})
        original = service.write_record_batch
        def deactivate_then_write(*args, **kwargs):
            records.upsert_record('customers','fixture-customer',{'name':'fixture company','active':False})
            return original(*args, **kwargs)
        with patch.object(service,'write_record_batch',side_effect=deactivate_then_write):
            with self.assertRaises(service.ApiError) as caught:
                self.save('fixture-order',upstream='fixture company')
        self.assertEqual(caught.exception.status,409)
        self.assertIsNone(records.get_record('orders','fixture-order'))
        self.assertFalse(records.all_records('receivables'))

    def test_inventory_movement_atomic_and_scoped_history_in_postgres(self):
        service.upsert_entity_payload('fixture','inventory','fixture-stock',
            {'material':'fixture stock','stock':4,'safetyStock':1,'unit':'kg','unitConversions':{'桶':2}})
        row=records.get_record('inventory','fixture-stock')
        def issue(_):
            try:
                service.inventory_movement_payload('fixture',{'id':'fixture-stock','expectedVersion':row['_updatedAt'],
                    'action':'issue','quantity':'1.5','unit':'桶','reason':'fixture usage'})
                return 200
            except service.ApiError as err:
                return err.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(issue,range(2)),[200,409])
        self.assertEqual(records.get_record('inventory','fixture-stock')['stock'],1)
        history=service.inventory_history_payload('fixture','fixture-stock')['items']
        self.assertEqual([row['action'] for row in history],['issue','create'])
        self.assertEqual(history[0]['baseQuantity'],'3.0')
        self.assertEqual(len([e for e in records.all_records('events') if e.get('kind')=='inventory_low']),1)

    def test_inventory_history_only_records_winning_transaction(self):
        service.upsert_entity_payload('fixture','inventory','fixture-stock',
            {'material':'fixture stock','stock':4,'safetyStock':1,'unit':'kg'})
        row = records.get_record('inventory','fixture-stock')
        def change(value):
            try:
                service.upsert_entity_payload('fixture','inventory','fixture-stock',{**row,'stock':value})
                return 200
            except service.ApiError as err:
                return err.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(change,[5,6]),[200,409])
        events = [item for item in records.all_records('audits') if item.get('entity')=='inventory']
        self.assertEqual(len(events),2)
        winner = next(item for item in events if item['action']=='update')
        self.assertEqual(winner['inventoryBefore']['stock'],4)
        self.assertEqual(winner['inventoryAfter']['stock'],records.get_record('inventory','fixture-stock')['stock'])

    def test_order_dates_shipment_and_audit(self):
        for value in ('2026-02-29','2026-13-01','20260101',False):
            with self.assertRaises(service.ApiError):
                self.save('o', orderDate=value)
        self.save('o', orderDate='2028-02-29', status='已送出', shippedAt='fake')
        row = records.get_record('orders','o')
        self.assertNotEqual(row['shippedAt'], 'fake')
        self.save('o', status='已送出', shippedAt='other', unitPrice=2, pricingMode='sheet',
                  machineType='BIG', note='test', _expectedVersion=row['_updatedAt'])
        self.assertEqual(records.get_record('orders','o')['shippedAt'],row['shippedAt'])
        self.assertTrue({'單價','計價方式','尺寸級距','備註'} <= {x['field'] for x in records.all_records('audits')})

    def test_quote_scope_and_priority(self):
        for rid, customer in [('1',' A甲　'), ('2','a甲乙'), ('3','a甲'), ('4','A甲')]:
            records.upsert_record('priceRules',rid,dict(customer=customer,unitPrice=int(rid)))
        records.delete_record('priceRules','4')
        self.assertEqual([x['id'] for x in records.customer_price_rules('a甲')], ['3','1'])
        self.assertEqual(records.customer_price_rules(''), [])

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_restore_version_guard_rolls_back_archive(self):
        body = dict(confirm='還原備份', backup=service.backup_payload('fixture')['backup'])
        body['requestId'] = service.restore_preview_payload('fixture', body)['requestId']
        self.save('late')
        with self.assertRaisesRegex(service.ApiError,'資料已變動'):
            service.restore_backup_payload('fixture',body)
        self.assertEqual(service.restore_points_payload('fixture')['points'],[])
        self.assertIsNotNone(records.get_record('orders','late'))
        body['requestId'] = service.restore_preview_payload('fixture', body)['requestId']
        service.restore_backup_payload('fixture',body)
        self.assertIsNone(records.get_record('orders','late'))

    def test_webhook_claim_is_atomic_across_workers(self):
        from api.line_event_receipts import claim
        def receive(_):
            with claim('event-1') as acquired:
                return acquired
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(receive,range(4))),1)
        self.assertFalse(receive(None))

    def test_capacity_reports_checked_version_only_to_admin(self):
        with patch.dict(os.environ, {'VERCEL_GIT_COMMIT_SHA':'abcd1234'}):
            status = service.capacity_payload('fixture')
        self.assertEqual(status['revision'],'abcd1234')
        self.assertEqual(status['schemaVersion'], records.RECORD_SCHEMA_VERSION)

    def test_auth_backoff_across_connections_is_scoped(self):
        from api import auth_attempts
        def attempt(_):
            try:
                return auth_attempts.verify('login','one','peer',lambda:False)
            except service.ApiError as exc:
                return exc.status
        with patch('api.auth_attempts.time.time',return_value=100):
            with ThreadPoolExecutor(max_workers=6) as pool:
                self.assertCountEqual(pool.map(attempt,range(7)), [False]*5+[429]*2)
            self.assertTrue(auth_attempts.verify('login','one','elsewhere',lambda:True))
            self.assertTrue(auth_attempts.verify('finance','one','peer',lambda:True))
        with patch('api.auth_attempts.time.time',return_value=102):
            self.assertTrue(auth_attempts.verify('login','one','peer',lambda:True))
            self.assertFalse(attempt(None))

    def test_order_hint_looks_beyond_page_and_limits_projection(self):
        spec = dict(billingCustomer='fixture',orderDate='2026-10-01',glossType='PVA光',
                    sizeUnit='tai',sizeLength=20.4,sizeWidth=24,sheetCount=100)
        self.save('old', number='OLD',status='未完成',**spec)
        records.write_record_batch([('orders',str(i),dict(spec,orderNumber=str(i),status='已完成')) for i in range(120)])
        self.assertEqual(service.order_hint_payload('fixture',dict(spec,sizeWidth='24.00')),{'ok':True,'number':'OLD'})
        self.assertIsNone(service.order_hint_payload('fixture',dict(spec,sheetCount=101))['number'])
        with patch.object(service,'verify_session_token',return_value={'role':'driver','allowedViews':['tripsView']}):
            with self.assertRaises(service.ApiError):
                service.order_hint_payload('fixture',spec)

    def test_activity_only_matches_linked_customer(self):
        records.upsert_record('customers','one',{'id':'one','name':'虛構公司'})
        for rid, key in [('A','one'),('B','two'),('C','')]:
            records.upsert_record('orders',rid,{'id':rid,'billingCustomer':'虛構公司','billingCustomerId':key})
        result = service.customer_activity('fixture','one')
        self.assertEqual([r['id'] for r in result['items']], ['A'])
        with self.assertRaises(service.ApiError):
            service.customer_activity('fixture','')

    def test_recognition_owner_survives_separate_connections(self):
        from api import recognition_jobs
        recognition_jobs.check('resp_fixture123','one',register=True)
        recognition_jobs.check('resp_fixture123','one')
        with self.assertRaises(service.ApiError):
            recognition_jobs.check('resp_fixture123','two',register=True)

    def test_history_revert_checks_version_and_linked_money(self):
        self.save('h', number='TEST-H', status='未完成', address='虛構地址甲')
        first = records.get_record('orders','h')['_updatedAt']
        self.save('h', number='TEST-H', address='虛構地址乙', _expectedVersion=first)
        page = service.order_versions('fixture','TEST-H')
        self.assertEqual(page['items'][0]['version'],first)
        body = dict(id='h', expected=page['expected'], version=first)
        with patch.object(service,'verify_session_token',return_value={'role':'ops'}):
            with self.assertRaises(service.ApiError):
                service.revert_version('fixture',body)
        self.assertEqual(len(records.all_records('receivables')),1)
        service.revert_version('fixture', body)
        self.assertEqual(records.get_record('orders','h')['address'],'虛構地址甲')
        self.assertEqual(records.all_records('receivables'),[])
        with self.assertRaises(service.ApiError):
            service.revert_version('fixture',body)
        self.assertEqual(len(records.order_history('h')),2)

    def test_revert_preserves_collected_amount(self):
        self.save('paid', number='TEST-P', status='未完成')
        first = records.get_record('orders','paid')['_updatedAt']
        self.save('paid', number='TEST-P', _expectedVersion=first)
        receipt, = records.all_records('receivables')
        records.upsert_record('receivables',receipt['id'],dict(receipt,received=500))
        with self.assertRaises(service.ApiError):
            service.revert_version('fixture',dict(id='paid',expected=records.get_record('orders','paid')['_updatedAt'],version=first))
        self.assertEqual(records.all_records('receivables')[0]['received'],500)
        self.assertEqual(records.get_record('orders','paid')['status'],'已完成')

    def test_change_events_arrive_on_independent_pg_connection(self):
        from api import realtime
        with patch.dict(os.environ, SANQING_SSE='1'), storage.connect(self.url,autocommit=True) as listener:
            listener.execute('LISTEN sanqing_change')
            from contextlib import closing
            with closing(listener.notifies(timeout=2,stop_after=1)) as events:
                self.save('event',number='TEST-E',status='未完成')
                self.assertEqual(next(events).payload,'')

    def test_ranked_customer_suggestions_do_not_change_exact_lookup(self):
        for rid,name in [('1','三青'),('2','三青印刷'),('3','三清實業')]:
            records.upsert_record('customers',rid,dict(id=rid,name=name,phone='02-5555-6789'))
        result = service.company_suggestions('fixture','三 青')['items']
        self.assertEqual([row['name'] for row in result],['三青','三青印刷','三清實業'])
        self.assertTrue(result[-1]['similar'])
        self.assertEqual(len(records.suggest_companies('6789')),3)
        self.assertEqual(records.list_records('customers',query='三青',exact_name=True)['total'],1)

    def test_recover_completed_order_once(self):
        self.save('rec', number='ZZ-101', billingCustomer='虛構紙業', _expectedVersion=0)
        self.assertEqual(records.list_records('orders', query='ZZ-101 紙業')['total'], 1)
        version = records.get_record('orders', 'rec')['_updatedAt']
        service.delete_entity_payload('fixture', 'orders', 'rec', version, True)
        item, = service.recycle_page('fixture')['items']
        with self.assertRaises(service.ApiError):
            service.restore_deleted_order('fixture', dict(item, deletedAt=0))
        service.restore_deleted_order('fixture', item)
        self.assertEqual(len(records.all_records('receivables')), 1)
        self.assertNotIn('_recycledAt', records.get_record('orders', 'rec'))
        with self.assertRaises(service.ApiError):
            service.restore_deleted_order('fixture', item)

    def test_legacy_state_writers_cannot_overwrite_each_other(self):
        current = storage.read_state()
        version = current['serverUpdatedAt']
        writes = [{**current, 'syncTick': version, 'marker': value} for value in ('first', 'second')]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(storage.write_state, writes))
        self.assertEqual(sum(ok for ok, _ in outcomes), 1)
        self.assertIn(storage.read_state()['marker'], ('first', 'second'))
        self.assertGreater(storage.read_state()['serverUpdatedAt'], version)

    def test_audit_csv_atomically_imports_all_rows_and_exports_one_revision(self):
        from api import log_service
        rows = [[f'W-{i}', '價格', '100', '120', '2026-12-01', '員工', '手機'] for i in range(502)]
        rows[0][3] = '130'
        with self.assertRaises(service.ApiError):
            log_service.import_audits_payload('fixture', {'rows': [*rows, ['格式錯誤']]})
        self.assertEqual(log_service.log_page_payload('fixture', 'audits', {})['total'], 0)
        barrier = threading.Barrier(2)
        def import_from_browser():
            barrier.wait(timeout=10)
            return log_service.import_audits_payload('fixture', {'rows': rows})
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(import_from_browser) for _ in range(2)]
            results = [attempt.result(timeout=10) for attempt in attempts]
        self.assertEqual(sorted((result['imported'], result['existing']) for result in results),
                         [(0, 502), (502, 0)])
        filtered = log_service.log_page_payload('fixture', 'audits', {'anomaly': '1', 'start': '2026-12-01'})
        self.assertEqual([item['orderNumber'] for item in filtered['items']], ['W-0'])
        self.assertEqual((filtered['fields'], filtered['trend']), (['價格'], [('2026-12-01', 1)]))
        options = {'export': '1'}
        first = log_service.log_page_payload('fixture', 'audits', options)
        self.assertEqual((len(first['items']), first['pages']), (250, 3))
        options.update(page='3', revision=first['revision'])
        last = log_service.log_page_payload('fixture', 'audits', options)
        self.assertEqual([row['orderNumber'] for row in last['items']], ['W-1', 'W-0'])
        records.delete_record('audits', last['items'][0]['id'])
        with self.assertRaises(service.ApiError) as changed:
            log_service.log_page_payload('fixture', 'audits', options)
        self.assertEqual(changed.exception.status, 409)

    def test_notification_aggregate_and_filtered_mark_read_across_pages(self):
        from api import log_service
        from datetime import datetime, timezone
        start = int(datetime(2026, 12, 1, 16, tzinfo=timezone.utc).timestamp() * 1000)
        records.write_record_batch([('events', f'e{i}', {
            'at': start + i * 1000, 'level': 'warning' if i < 42 else 'info', 'message': f'測試訊息{i}',
        }) for i in range(85)])
        records.upsert_record('events', 'old', {'at': '2026-12-01T15:59:59Z', 'level': 'warning', 'message': '測試訊息舊'})
        filters = {'start': '2026-12-02', 'level': 'warning', 'keyword': '測試'}
        page = log_service.log_page_payload('fixture', 'events', {**filters, 'page': '2'})
        self.assertEqual(page['summary'], dict(total=86, warning=43, info=43, latestAt=start + 84000))
        self.assertEqual((page['total'], [item['id'] for item in page['items']]), (42, ['e1', 'e0']))
        self.assertEqual(log_service.mark_events_read_payload('fixture', filters)['marked'], 42)
        with self.assertRaises(service.ApiError) as changed:
            log_service.log_page_payload('fixture', 'events', {**filters, 'export': '1', 'revision': page['revision']})
        self.assertEqual(changed.exception.status, 409)
        self.assertEqual(log_service.mark_events_read_payload('fixture', filters)['marked'], 0)
        self.assertFalse(records.get_record('events', 'old').get('readAt'))
        self.assertFalse(records.get_record('events', 'e42').get('readAt'))
        exported = log_service.log_page_payload('fixture', 'events', {**filters, 'export': '1'})
        self.assertTrue(all(item['readAt'] for item in exported['items']))

    def test_month_close_uses_selected_month_and_separate_credit_balances(self):
        from api.finance_reports import reports
        records.write_record_batch([
            ('orders', 'o', dict(orderDate='2026-10-01', status='已完成', billingCustomerId='a', totalPrice=1000)),
            ('receivables', 'r', dict(orderId='o', date='2026-11-01', amount=1000, received=1200)),
            ('receivables', 'b', dict(date='2026-11-30', amount=500, received=0)),
            ('payables', 'p', dict(date='2026-11-30', amount=500, paid=0)),
            ('payables', 'q', dict(date='2026-11-01', amount=100, paid=150)),
        ])
        today = date(2026, 12, 4)
        args = (today, today, today, '2026-11', [1, 1, 1])
        summary = reports(*args)['summary']
        self.assertEqual(summary, reports(*args, 'month')['summary'])
        self.assertEqual((summary['receivableUnpaid'], summary['receivedExcess']), (500, 200))
        self.assertEqual((summary['payableUnpaid'], summary['paidExcess']), (500, 50))
        self.assertEqual(len(reports(*args, 'statement', '', 'a')['items']), 1)
        self.assertEqual(reports(today, today, today, '2026-10', [], 'month')['summary']['receivableTotal'], 0)

    def test_aging_filters_by_receipt_date_after_linking(self):
        from api.finance_reports import reports
        records.write_record_batch([
            ('orders', 'o', dict(orderNumber='O-1', orderDate='2026-11-15', status='已完成', totalPrice=1000)),
            ('receivables', 'r', dict(orderId='o', orderNumber='O-1', date='2026-12-04', amount=900, received=300)),
        ])
        for month, day, balance in [('2026-11', 30, 0), ('2026-12', 31, 600)]:
            start = date.fromisoformat(month + '-01')
            args = (start, start.replace(day=day), date(2026,12,5), month, [1,1,1])
            report = reports(*args)
            self.assertEqual(report['a']['items'], reports(*args, 'a')['items'])
            self.assertEqual(sum(r['remain'] for r in report['a']['items']), balance)
            self.assertEqual(report['summary']['receivableUnpaid'], balance)
            self.assertEqual(report['b']['total'], int(month == '2026-11'))
            self.assertEqual(report['c']['total'], int(month == '2026-12'))

    def test_completed_order_remains_in_today_count_after_dispatch(self):
        from datetime import datetime
        from api.operations_summary import summarize_operations
        from api.business_dates import TAIPEI
        today = datetime.now(TAIPEI).date()
        self.save('o', 'T-1', status='未完成')
        self.save('o', 'T-1', status='已完成', _expectedVersion=records.get_record('orders','o')['_updatedAt'])
        self.assertEqual(summarize_operations(today, 3, lambda: [])['completedToday'], 1)
        self.save('o', 'T-1', status='已送出', _expectedVersion=records.get_record('orders','o')['_updatedAt'])
        self.assertEqual(summarize_operations(today, 3, lambda: [])['completedToday'], 1)

    def test_receivable_reconciliation_is_scoped_across_months(self):
        from api.finance_reports import reports
        records.write_record_batch([
            ('orders', 'o', {'status':'已完成', 'orderNumber':'W1', 'billingCustomer':'甲公司',
                             'billingCustomerId':'a', 'orderDate':'2026-11-01', 'totalPrice':900}),
            ('receivables', 'r1', {'orderId':'o', 'orderNumber':'W1', 'customer':'乙公司',
                                    'customerId':'b', 'date':'2026-11-05', 'amount':900, 'received':300}),
            ('receivables', 'r2', {'orderId':'o', 'orderNumber':'W1', 'customer':'乙公司',
                                    'customerId':'b', 'date':'2026-12-04', 'amount':900, 'received':200}),
        ])
        for month, day in ((11, 30), (12, 31)):
            start, end = date(2026, month, 1), date(2026, month, day)
            result = reports(start, end, end, f'2026-{month:02}', [1, 1, 1])
            self.assertEqual(result['a']['total'], 1)
            self.assertTrue(result['a']['items'][0]['needsReview'])
            self.assertEqual(result['a']['items'][0]['customerId'], 'b')
            self.assertEqual(result['summary']['duplicateReceivables'], 1)
            self.assertEqual(result['summary']['receivableTotal'], 0)

    def test_capacity_counts_selected_active_records_in_one_grouped_query(self):
        records.write_record_batch([
            ('orders', 'live', {}), ('orders', 'deleted', {}), ('customers', 'customer', {}),
        ])
        records.delete_record('orders', 'deleted')
        counts, total_ms, per_entity, phases = records.count_records_by_entity(('orders', 'inventory'))
        self.assertEqual(counts, {'orders': 1, 'inventory': 0})
        self.assertEqual(per_entity, {})
        self.assertGreaterEqual(total_ms, phases['groupedQueryMs'])
        self.assertGreaterEqual(total_ms, phases['connectionMs'])

    def test_relative_move_uses_adjacent_rank_and_preserves_distant_orders(self):
        for position, record_id in enumerate(('first', 'second', 'third', 'fourth')):
            self.save(record_id, number=record_id, sortOrder=position)
        moved = records.move_order_record('fourth', 'second', after=True)['orders']
        self.assertEqual([(row['id'], row['sortOrder']) for row in moved], [('fourth', 1.5)])
        self.assertEqual(records.get_record('orders', 'third')['sortOrder'], 2)

    def test_line_tasks_filter_by_type_and_status_before_paging(self):
        rows = [('events', f'pending-{i}', {'kind': 'line_task', 'taskStatus': 'pending'}) for i in range(51)]
        rows.extend([('events', 'done', {'kind': 'line_task', 'taskStatus': 'done'}),
                     ('events', 'other', {'kind': 'reminder', 'taskStatus': 'pending'})])
        records.write_record_batch(rows)
        page = service.line_tasks_page_payload('fixture', 'pending', 2)
        self.assertEqual((page['total'], len(page['items'])), (51, 1))
        page = service.line_tasks_page_payload('fixture', 'done')
        self.assertEqual([row['id'] for row in page['items']], ['done'])

    def test_inventory_sorts_all_matching_rows_and_summarizes_by_unit(self):
        rows = [
            ('inventory', 'a', {'material': '甲紙', 'stock': 120, 'unit': 'kg', 'safetyStock': 100}),
            ('inventory', 'b', {'material': '乙紙', 'stock': 20, 'unit': 'kg', 'safetyStock': 50}),
            ('inventory', 'c', {'material': '丙紙', 'stock': 3, 'unit': '桶', 'safetyStock': 3}),
            ('inventory', 'd', {'material': '墨水', 'stock': 0, 'unit': '桶', 'safetyStock': 1}),
        ]
        records.write_record_batch(rows)
        result = service.list_entity_payload('fixture', 'inventory', 1, 1, '紙', inventory_sort='stock-asc')
        self.assertEqual((result['total'], result['items'][0]['id']), (3, 'c'))
        self.assertEqual(result['summary'], {'low': 2, 'units': [['kg', 140.0], ['桶', 3.0]]})
        low = service.inventory_export_payload('fixture', '紙', snapshot='1', inventory_sort='low-stock')
        self.assertEqual([row['id'] for row in low['items']], ['b', 'c'])

    def test_inventory_custom_sort_cursors_survive_removal_of_previous_page(self):
        items = [('inventory', label, {'material': label, 'stock': stock, 'safetyStock': 8})
                 for label, stock in [('a', 1), ('b', 1), ('c', 2)]]
        for sort, expected in [('material-asc', 'b'), ('stock-asc', 'b'), ('stock-desc', 'a'),
                               ('safety-asc', 'b'), ('low-stock', 'b')]:
            with self.subTest(sort=sort):
                records.write_record_batch(items)
                first = service.list_entity_payload('fixture', 'inventory', 1, 1, inventory_sort=sort)
                rank, rid = first['nextCursor']
                records.delete_record('inventory', rid)
                second = service.list_entity_payload('fixture', 'inventory', 2, 1, inventory_sort=sort,
                                                     after_tick=rank, after_id=rid)
                self.assertEqual([row['id'] for row in second['items']], [expected])

    def test_finance_entry_detects_an_unlinked_receipt_beside_an_exact_link(self):
        from api.finance_service import entry_payload

        records.write_record_batch([
            ('orders', 'one', {'orderNumber': 'ABC01', 'itemName': 'unneeded field', 'totalPrice': 100}),
            ('orders', 'two', {'orderNumber': 'ABC02', 'totalPrice': 200}),
            ('receivables', 'linked', {'orderId': 'one', 'orderNumber': 'ABC01', 'amount': 100}),
            ('receivables', 'legacy', {'orderNumber': 'ABC01', 'amount': 800}),
            ('receivables', 'other', {'orderId': 'two', 'orderNumber': 'ABC02', 'amount': 200}),
        ])
        self.assertIsNone(entry_payload('ABC0')['order'])
        result = entry_payload('abc01')
        self.assertEqual(result['order']['id'], 'one')
        self.assertNotIn('itemName', result['order'])
        self.assertTrue(result['ambiguousReceivable'])
        self.assertIsNone(result['receivable'])
        records.delete_record('receivables', 'legacy')
        self.assertEqual(entry_payload('abc01')['receivable']['id'], 'linked')

    def test_finance_report_page_and_export_share_the_same_balance_and_date_rules(self):
        from api.finance_service import report_payload

        orders = [('orders', f'o{i:02}', {'orderNumber': f'WO-{i}', 'orderDate': '2026-12-02', 'status': '已完成',
                   'totalPrice': 100, 'actualCost': 30}) for i in range(51)]
        entries = [('receivables', 'r1', {'orderId': 'o00', 'date': '2026-12-02', 'amount': 100, 'received': 20}),
                   ('payables', 'p1', {'date': '2026-12-03', 'amount': 45, 'paid': 10})]
        records.write_record_batch(orders + entries)
        args = ('2026-12-01', '2026-12-31', '2026-12', (2, 1, 1))
        page = report_payload(*args, '', '')
        export = report_payload(*args, 'a', '')
        self.assertEqual(len(export['items']), 51)
        self.assertEqual(page['a']['items'], export['items'][50:])
        self.assertEqual(page['b']['items'][0]['gross'], 70)
        self.assertEqual(page['c']['items'][0]['net'], 10)
        self.assertEqual(page['summary']['payableUnpaid'], 35)
        self.assertEqual(page['summary']['receivedTotal'], 20)

    def test_adjusted_unpaid_receipt_survives_reopen_and_second_completion(self):
        self.save('o', orderDate='2026-12-01', billingCustomer='甲廠')
        receipt = records.get_record('receivables', 'auto-order-o')
        adjustment = dict(amount=800, customer='乙廠', date='2026-12-02', note='約定金額')
        service.save_entity_record({}, 'receivables', receipt['id'], {**receipt, **adjustment})
        for status, price in [('未完成', 800), ('已完成', 1200)]:
            self.save('o', status=status, totalPrice=price, _expectedVersion=records.get_record('orders', 'o')['_updatedAt'])
            rows = records.all_records('receivables')
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['id'], receipt['id'])
            self.assertEqual({key: rows[0][key] for key in adjustment}, adjustment)
            self.assertEqual(rows[0]['received'], 0)
        with self.assertRaises(service.ApiError) as conflict:
            service.delete_entity_payload('fixture', 'orders', 'o', records.get_record('orders', 'o')['_updatedAt'], True)
        self.assertEqual(conflict.exception.status, 409)

    def test_receipt_entered_before_completion_remains_authoritative(self):
        self.save('o', status='未完成')
        service.save_entity_record({}, 'receivables', 'manual', dict(orderId='o', orderNumber='WO-1',
                                   source='manual', customer='甲廠', amount=800, received=250, note='訂金'))
        before = records.get_record('receivables', 'manual')
        self.save('o', _expectedVersion=records.get_record('orders', 'o')['_updatedAt'])
        self.assertEqual(records.all_records('receivables'), [before])

    def test_ambiguous_cross_month_receipt_excluded_until_staff_selects_order(self):
        from api.finance_service import action_payload, report_payload
        from api.finance_overview import finance_overview
        records.write_record_batch([
            ('orders', 'nov', dict(orderNumber='AbC', orderDate='2026-11-01', status='已完成', totalPrice=100)),
            ('orders', 'dec', dict(orderNumber='ABC', orderDate='2026-12-02', status='已完成', totalPrice=100)),
            ('receivables', 'legacy', dict(orderNumber='abc', date='2026-12-01', amount=100, received=60, note='已收訂金')),
        ])
        nov = date(2026, 11, 1), date(2026, 11, 30)
        dec = date(2026, 12, 1), date(2026, 12, 31)
        for start, end in (nov, dec):
            self.assertEqual(finance_overview(start, end, end, 30, 14)['receivable'], 0)
        table = report_payload('2026-12-01', '2026-12-31', '2026-12', [1,1,1], 'a', '')['items']
        orphan = next(row for row in table if row.get('receivableId') == 'legacy')
        self.assertTrue(orphan['needsReview'])
        self.assertEqual({row['id'] for row in orphan['candidateOrders']}, {'dec', 'nov'})
        selected = next(row for row in orphan['candidateOrders'] if row['id'] == 'dec')
        action = dict(entity='receivables', action='link', id='legacy', expectedVersion=orphan['_updatedAt'],
                      orderId='dec', expectedOrderVersion=selected['_updatedAt'])
        with self.assertRaises(service.ApiError) as stale:
            action_payload({**action, 'expectedOrderVersion': 0})
        self.assertEqual(stale.exception.status, 409)
        action_payload(action)
        self.assertEqual(records.get_record('receivables', 'legacy')['note'], '已收訂金')
        self.assertEqual(finance_overview(*dec, dec[1], 30, 14)['receivable'], 40)
        self.assertEqual(finance_overview(*nov, nov[1], 30, 14)['receivable'], 100)

    def test_manual_receipt_racing_completion_or_deletion_cannot_be_lost(self):
        self.save('o', status='未完成')
        save_batch = service.write_record_batch
        for operation in ('delete', 'complete'):
            with self.subTest(operation=operation):
                entered = threading.Event()
                ready = threading.Event()
                def delay_order(*args, **kwargs):
                    entered.set()
                    if not ready.wait(5):
                        raise AssertionError('competing receipt was not committed')
                    return save_batch(*args, **kwargs)
                version = records.get_record('orders', 'o')['_updatedAt']
                def change_order():
                    if operation == 'delete':
                        return service.delete_entity_payload('fixture', 'orders', 'o', version, True)
                    return self.save('o', _expectedVersion=version)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    with patch.object(service, 'write_record_batch', side_effect=delay_order):
                        pending = pool.submit(change_order)
                        self.assertTrue(entered.wait(5))
                    try:
                        service.save_entity_record({}, 'receivables', 'manual', dict(orderId='o', orderNumber='WO-1',
                                                   amount=700, received=200))
                    finally:
                        ready.set()
                    with self.assertRaises(service.ApiError) as conflict:
                        pending.result(timeout=5)
                self.assertEqual(conflict.exception.status, 409)
                self.assertEqual(records.get_record('orders', 'o')['status'], '未完成')
                self.assertEqual([r['id'] for r in records.all_records('receivables')], ['manual'])
                records.delete_record('receivables', 'manual')

    def test_finance_invoice_continuation_keeps_remaining_orders_after_removal(self):
        rows = [('orders', f'o{i:02}', {'orderNumber': f'WO-{i}', 'status': '已完成', 'totalPrice': 10})
                for i in range(51)]
        records.write_record_batch(rows + [('orders', 'pending', {'status': '進行中'})])
        first = records.finance_invoice_records()
        self.assertEqual(len(first['orders']), 50)
        records.delete_record('orders', first['orders'][-1]['id'])
        second = records.finance_invoice_records(first['nextCursor'])
        self.assertEqual([row['id'] for row in second['orders']], ['o50'])
        self.assertIsNone(second['nextCursor'])

    def test_partial_payment_and_history_commit_once_in_postgres(self):
        from api.finance_service import action_payload
        records.upsert_record('payables','fixture-p',{'amount':100,'paid':10})
        row=records.get_record('payables','fixture-p')
        body={'entity':'payables','id':'fixture-p','expectedVersion':row['_updatedAt'],
              'action':'payment','amount':'10.25','reason':'fixture'}
        def save(_):
            try:
                action_payload(body,{'username':'fixture'})
                return 200
            except service.ApiError as err:
                return err.status
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(save,range(2)),[200,409])
        self.assertEqual(records.get_record('payables','fixture-p')['paid'],20.25)
        movements=records.list_records('financeMovements',movement_entity='payables',movement_record_id='fixture-p')['items']
        self.assertEqual(len(movements),1)
        self.assertEqual(movements[0]['delta'],'10.25')
        current=records.get_record('payables','fixture-p')
        body.update(action='reverse',movementId=movements[0]['id'],expectedVersion=current['_updatedAt'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(save,range(2)),[200,409])
        self.assertEqual(records.get_record('payables','fixture-p')['paid'],10)
        self.assertEqual(len(records.list_records('financeMovements',movement_entity='payables',movement_record_id='fixture-p')['items']),2)

    def test_finance_completion_rejects_stale_versions_and_survives_order_edits(self):
        from api.errors import ApiError
        from api.finance_service import action_payload

        order = {'orderNumber': 'WO-1', 'status': '已完成', 'totalPrice': 100}
        created = records.write_record_batch([('orders', 'legacy', order)])
        action = {'entity': 'receivables', 'action': 'complete', 'orderId': 'legacy',
                  'expectedVersion': created['updatedAt']}
        action_payload(action)
        with self.assertRaises(ApiError) as duplicate:
            action_payload(action)
        self.assertEqual(duplicate.exception.status, 409)
        self.save('legacy', itemName='更正品名', totalPrice=100, _expectedVersion=created['updatedAt'])
        row = records.get_record('receivables', 'auto-order-legacy')
        self.assertEqual((row['amount'], row['received']), (100, 100))
        with self.assertRaises(ApiError) as stale:
            action_payload({'entity': 'receivables', 'action': 'delete', 'id': row['id'], 'expectedVersion': 0})
        self.assertEqual(stale.exception.status, 409)
        self.assertIsNotNone(records.get_record('receivables', row['id']))

    def test_customer_suggestions_filter_before_paging(self):
        records.write_record_batch([
            ('customers', 'a', {'name': '測試甲', 'role': '上游'}),
            ('customers', 'b', {'name': '測試乙', 'role': '下游', 'active': False}),
            ('customers', 'c', {'name': '測 試丙', 'role': '兩者'}),
            ('customers', 'd', {'name': '測試丁', 'role': '下游'}),
            ('customers', 'e', {'name': '其他', 'address': '測試'}),
        ])
        first = service.list_entity_payload('fixture', 'customers', 1, 1, '測試', customer_role='下游')
        self.assertEqual(first['total'], 2)
        tick, rid = first['nextCursor']
        second = service.list_entity_payload('fixture', 'customers', 2, 1, '測試', customer_role='下游',
                                             after_tick=str(tick), after_id=rid)
        self.assertEqual({first['items'][0]['id'], second['items'][0]['id']}, {'c', 'd'})
        self.assertIsNone(second['nextCursor'])

    def test_continuation_does_not_skip_an_item_deleted_on_previous_page(self):
        records.write_record_batch([('orders', rid, {'status': '未完成'}) for rid in ('a', 'b', 'c')])
        first = service.list_entity_payload('fixture', 'orders', 1, 1, order_status='未完成')
        self.assertEqual(first['items'][0]['id'], 'a')
        records.delete_record('orders', 'a')
        tick, rid = first['nextCursor']
        second = service.list_entity_payload('fixture', 'orders', 2, 1, order_status='未完成',
                                             after_tick=str(tick), after_id=rid)
        self.assertEqual(second['items'][0]['id'], 'b')
        self.assertIsNotNone(second['nextCursor'])

    def test_statement_keeps_the_customer_id_after_a_rename(self):
        records.write_record_batch([('customers', 'client1', {'name': '甲公司'})])
        self.save('order1', billingCustomer='甲公司', orderDate='2026-11-01')
        records.write_record_batch([('customers', 'client1', {'name': '新甲公司'}),
                                    ('customers', 'client2', {'name': '甲公司'})])
        order = records.get_record('orders', 'order1')
        self.save('order1', billingCustomer='甲公司', orderDate='2026-11-01', _expectedVersion=order['_updatedAt'])
        self.assertEqual([row['id'] for row in records.list_statement_orders('新甲公司', '2026-11', ['已完成'], 'client1')], ['order1'])
        self.assertEqual(records.list_statement_orders('甲公司', '2026-11', ['已完成'], 'client2'), [])

    def test_taipei_date_is_used_by_dashboard_and_monthly_statement(self):
        self.save('midnight', billingCustomer='甲公司', orderDate='2026-11-30T16:05:00Z')
        self.save('literal', number='WO-2', billingCustomer='甲公司', orderDate='2026/12/1')
        # Seed a malformed historical row directly. New API writes reject it.
        records.upsert_record('orders','invalid',dict(id='invalid',orderNumber='WO-3',
            status='已完成',billingCustomer='甲公司',orderDate='2026-12-99'))
        self.assertEqual(records.dashboard_counts(['orders'], '2026-12-01')['orders']['today'], 2)
        rows = records.list_statement_orders('甲公司', '2026-12', ['已完成'])
        self.assertEqual({row['id'] for row in rows}, {'midnight', 'literal'})

    def test_finance_overview_applies_range_and_associates_receipts_without_duplicate_amounts(self):
        from api.finance_overview import finance_overview

        records.write_record_batch([
            ('orders', 'first', {'orderNumber': 'ONE', 'status': '已完成', 'orderDate': '2026-12-02', 'totalPrice': '100.3'}),
            ('orders', 'old', {'status': '已送出', 'orderDate': '2026-11-01', 'totalPrice': 99}),
            ('receivables', 'linked', {'orderId': 'first', 'amount': '100.3', 'received': '0.1', 'date': '2026-12-02'}),
            ('receivables', 'manual', {'amount': 3, 'received': '0.2', 'date': '2026-12-05'}),
            ('payables', 'recent', {'amount': 1, 'paid': '0.1', 'date': '2026-12-07'}),
            ('payables', 'older', {'amount': 400, 'paid': 30, 'date': '2026-11-01'}),
        ])
        summary = finance_overview(date(2026, 12, 1), date(2026, 12, 10), date(2026, 12, 10), 7, 14)
        self.assertEqual(summary, {'receivable': 103.0, 'payable': 0.9, 'income': 0.3,
                                   'expense': 0.1, 'net': 0.2, 'concerns': 2})

    def test_version_eight_upgrade_preserves_order_and_is_repeatable(self):
        self.save('existing',status='未完成')
        before = records.get_record('orders','existing')
        with storage.get_db_connection() as conn:
            conn.execute('DROP TABLE app_recognition_jobs, app_line_receipts, app_auth_attempts')
            conn.execute('DELETE FROM app_record_schema_versions WHERE version > 8')
            conn.execute('INSERT INTO app_record_schema_versions(version) VALUES(8) ON CONFLICT DO NOTHING')
        records.migrate_record_schema()
        records.migrate_record_schema()
        self.assertEqual(records.get_record('orders','existing'),before)
        with storage.get_db_connection() as conn:
            for table in ('app_auth_attempts','app_recognition_jobs','app_line_receipts'):
                self.assertIsNotNone(conn.execute('SELECT to_regclass(%s) AS relation',(table,)).fetchone()['relation'])
            latest = conn.execute('SELECT max(version) AS version FROM app_record_schema_versions').fetchone()
            self.assertEqual(latest['version'],records.RECORD_SCHEMA_VERSION)

    def test_managed_startup_requires_the_explicit_record_migration(self):
        with storage.get_db_connection() as conn:
            conn.execute('DELETE FROM app_record_schema_versions')
        with patch.dict(os.environ, {'APP_REQUIRE_RECORD_SCHEMA': '1'}), patch.object(records, 'RECORD_STORAGE_READY', False):
            with self.assertRaisesRegex(RuntimeError, 'api.migrate'):
                records.ensure_record_storage()
            self.assertFalse(records.RECORD_STORAGE_READY)
            records.migrate_record_schema()
            with patch.object(records, 'migrate_record_schema', side_effect=AssertionError('unexpected startup migration')):
                records.ensure_record_storage()
            self.assertTrue(records.RECORD_STORAGE_READY)

    def test_cold_line_lookup_reuses_existing_schema_without_account_startup(self):
        records.upsert_record('lineDestinations', 'fixture', {'accessMode': 'internal', 'active': True})
        records.write_record_batch([
            ('orders', 'suffix', {'orderNumber': '115100074'}),
            ('orders', 'exact', {'orderNumber': '0074'}),
            ('orders', 'unrelated', {'orderNumber': 'WO-NEW', 'itemName': '0074'}),
        ])
        with patch.object(records, 'RECORD_STORAGE_READY', False), \
                patch.object(storage, 'ensure_storage', side_effect=AssertionError('unnecessary account startup')):
            self.assertEqual(records.load_line_destination('fixture')['accessMode'], 'internal')
            self.assertEqual([row['id'] for row in records.load_line_internal_order_codes('0074')], ['exact', 'suffix'])

    def test_line_reply_context_only_prefetches_orders_for_active_internal_chats(self):
        from api import line_bot

        records.write_record_batch([
            ('lineDestinations', 'internal', {'accessMode': 'internal', 'active': True}),
            ('lineDestinations', 'disabled', {'accessMode': 'internal', 'active': False}),
            ('lineDestinations', 'client', {'accessMode': 'customer', 'customerId': 'company', 'customerName': '舊名'}),
            ('customers', 'company', {'name': '現用公司名稱'}),
            ('orders', 'exact', {'orderNumber': '0074'}),
            ('orders', 'suffix', {'orderNumber': '115100074'}),
        ])
        _, _, orders = records.load_line_reply_context('internal', '0074')
        self.assertEqual([row['orderNumber'] for row in orders], ['0074', '115100074'])
        for key in ('disabled', 'client', 'missing'):
            self.assertEqual(records.load_line_reply_context(key, '0074')[2], [])
        destination, customer, _ = records.load_line_reply_context('client')
        self.assertEqual(line_bot._customer_scope(destination, customer), ('現用公司名稱', 'company'))
        records.delete_record('customers', 'company')
        destination, customer, _ = records.load_line_reply_context('client')
        self.assertEqual(line_bot._customer_scope(destination, customer), ('', ''))

        event = {'source': {'userId': 'internal'}, 'replyToken': 'fixture', 'type': 'message',
                 'message': {'type': 'text', 'text': '0074'}}
        with patch.object(line_bot, '_reply') as reply, \
                patch.object(line_bot, '_reply_orders', side_effect=AssertionError('repeat order query')):
            line_bot._handle_event(event)
        self.assertIn('115100074', reply.call_args.args[1])

    def test_line_push_keeps_accepted_destinations_across_requests(self):
        from api import line_bot

        targets = [{'id': key, 'destinationId': key, 'accessMode': 'internal', 'type': 'group'} for key in ('one', 'two')]
        key = uuid.uuid4()
        posts = []

        def post(url, body, retry_key):
            posts.append(body['to'])
            if posts == ['one', 'two']:
                raise line_bot.LineBotError('fixture timeout', 503)

        with patch.object(line_bot, 'line_is_configured', return_value=True), patch.object(line_bot, '_active_destinations', return_value=targets), patch.object(line_bot, '_line_api_post', side_effect=post):
            self.assertEqual(line_bot.send_line_message('fixture', key, owner='A')['accepted'], 1)
            self.assertEqual(line_bot.send_line_message('fixture', key, owner='A')['accepted'], 2)
            self.assertEqual(line_bot.send_line_message('fixture', key, owner='A')['sent'], 0)
            with self.assertRaises(line_bot.LineBotError):
                line_bot.send_line_message('different body', key, owner='A')
        self.assertEqual(posts, ['one', 'two', 'two'])

    def test_operations_summary_returns_only_relevant_order_details(self):
        self.save('waiting', number='OLD', orderDate='2020-01-01', status='未完成',
                  totalPrice=15.1, note='不應出現在摘要')
        self.save('missing', number='MISSING', status='未完成', totalPrice=0.2)
        self.save('finished', number='DONE', sheetCount=120)
        with patch.object(service, '_all_records', side_effect=AssertionError('full order scan')):
            summary = service.operations_summary_payload('fixture')
        self.assertEqual((summary['total'], summary['pending'], summary['completedToday']), (3, 2, 1))
        self.assertEqual((summary['waitingDispatch'], summary['completedSheets']), (1, 120))
        self.assertEqual(summary['waitingRevenue'], 15.3)
        self.assertEqual([row['id'] for row in summary['delayed']], ['waiting'])
        self.assertNotIn('note', summary['delayed'][0])

    def test_new_order_uses_locked_version_check_without_pre_read(self):
        with patch.object(service, 'get_record', side_effect=AssertionError('unnecessary pre-read')):
            self.save('new-order', status='未完成', _expectedVersion=0)
            with self.assertRaises(service.ApiError) as collision:
                self.save('new-order', number='different', status='未完成', _expectedVersion=0)
        self.assertEqual(collision.exception.status, 409)
        self.assertEqual(records.get_record('orders', 'new-order')['orderNumber'], 'WO-1')

    def test_order_save_does_not_read_unrelated_receivables(self):
        self.save('original')
        old = records.get_record('orders', 'original')
        records.upsert_record('receivables', 'other', {'source': 'auto-order', 'orderId': 'someone-else',
                                                       'orderNumber': 'WO-1', 'received': 99})
        with patch.object(service, '_all_records', side_effect=AssertionError('full receivable scan')):
            self.save('original', number='WO-2', _expectedVersion=old['_updatedAt'])
        saved = records.get_record('receivables', 'auto-order-original')
        self.assertEqual(saved['orderNumber'], 'WO-2')
        self.assertEqual(records.get_record('receivables', 'other')['received'], 99)

    def test_legacy_customer_links_leave_ambiguous_names_for_review(self):
        records.upsert_record('customers', 'one', {'name': '甲公司'})
        records.upsert_record('customers', 'two', {'name': '同名'})
        records.upsert_record('customers', 'three', {'name': '同名'})
        records.upsert_record('orders', 'verified', {'billingCustomer': '甲公司', 'status': '未完成'})
        records.upsert_record('orders', 'ambiguous', {'billingCustomer': '同名', 'status': '未完成'})
        before = service.customer_links_payload('fixture')
        self.assertFalse(before['applied'])
        self.assertEqual(before['fieldsWithMatches'], 1)
        self.assertNotIn('billingCustomerId', records.get_record('orders', 'verified'))
        records.upsert_record('orders', 'unmatched', {'billingCustomer': '找不到'})
        with self.assertRaises(service.ApiError) as stale:
            service.customer_links_payload('fixture', {'preview': before['preview']})
        self.assertEqual(stale.exception.status, 409)
        self.assertNotIn('billingCustomerId', records.get_record('orders', 'verified'))
        records.delete_record('orders', 'unmatched')
        result = service.customer_links_payload('fixture', {'preview': before['preview']})
        self.assertTrue(result['applied'])
        self.assertEqual(result['recordsWithMatches'], 1)
        self.assertEqual(result['unresolved'], [{'entity': 'orders', 'id': 'ambiguous',
                                                'field': 'billingCustomerId', 'reason': 'ambiguous'}])
        rows, total, _ = records.line_order_page('新公司名稱', ['未完成'], 1, 8, customer_id='one')
        self.assertEqual((total, rows[0]['id']), (1, 'verified'))
        self.assertEqual(service.customer_links_payload('fixture')['recordsWithMatches'], 0)
        with patch.object(service, 'verify_session_token', return_value={'role': 'viewer', 'username': 'reader'}):
            with self.assertRaises(service.ApiError) as forbidden:
                service.customer_links_payload('fixture')
        self.assertEqual(forbidden.exception.status, 403)

    def test_schema_migration_imports_legacy_records_only_once(self):
        with storage.get_db_connection() as conn:
            conn.execute('DROP TABLE app_record_schema_versions')
            conn.execute('UPDATE app_state SET state_json = %s WHERE id = 1',
                         (storage.Jsonb({'orders': [{'id': 'legacy-order', 'orderNumber': 'OLD'}]}),))
        records.migrate_record_schema()
        self.assertEqual(records.get_record('orders', 'legacy-order')['orderNumber'], 'OLD')
        records.delete_record('orders', 'legacy-order')
        records.migrate_record_schema()
        self.assertIsNone(records.get_record('orders', 'legacy-order'))

    def test_explicit_migration_mode_requires_schema_version_before_startup(self):
        with storage.get_db_connection() as conn:
            conn.execute('DROP TABLE app_record_schema_versions')
        with patch.dict(os.environ, {'APP_REQUIRE_RECORD_SCHEMA': '1'}), patch.object(records, 'RECORD_STORAGE_READY', False):
            with self.assertRaisesRegex(RuntimeError, 'api.migrate'):
                records.ensure_record_storage()
            records.migrate_record_schema()
            records.ensure_record_storage()
            self.assertTrue(records.RECORD_STORAGE_READY)

    def test_unrelated_writer_can_commit_while_order_validation_holds_its_entity_lock(self):
        with ThreadPoolExecutor(max_workers=1) as executor:
            with storage.connect(self.url) as conn, conn.cursor() as cur:
                records.lock_record_entities(cur, ('orders',))
                pending = executor.submit(records.upsert_record, 'inventory', 'material', {'stock': 3})
                inventory = pending.result(timeout=3)
            order = records.upsert_record('orders', 'next-order', {'orderNumber': 'next'})
        self.assertGreater(order['updatedAt'], inventory['updatedAt'])

    def test_each_write_path_advances_sync_even_when_system_time_stands_still(self):
        with patch.object(records, '_now', return_value=100):
            order = records.upsert_record('orders', 'one', {})
            material = records.upsert_record('inventory', 'material', {'stock': 5})
            inventory = local_ai_records.inventory_snapshot('material')
            note = local_ai_records.update_inventory_note('material', local_ai_records.fingerprint(inventory), 'ok', 'fixture')
            deletion = records.delete_record('orders', 'one')
        ticks = [row['updatedAt'] for row in (order, material, note, deletion)]
        self.assertEqual(ticks, [100, 101, 102, 103])
        changes = records.changes_since(material['updatedAt'])
        self.assertEqual({row['entity'] for row in changes['changes']}, {'inventory', 'audits', 'orders'})

    def test_simultaneous_duplicate_numbers_cannot_both_commit(self):
        barrier=threading.Barrier(2); original=service.get_record
        def read(entity,rid):
            row=original(entity,rid)
            if entity=='orders':barrier.wait(timeout=10)
            return row
        def create(rid):
            try:self.save(rid, 'Abc-1' if rid == 'a' else 'ABC-1');return 200
            except service.ApiError as err:return err.status
        with patch.object(service,'get_record',side_effect=read):
            with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(create,['a','b']))
        self.assertEqual(sorted(statuses),[200,409])
        self.assertEqual(len(records.all_records('receivables')),1)

    def test_automatic_numbers_reserve_legacy_lowercase_prefix(self):
        from datetime import datetime
        from api.business_dates import TAIPEI
        prefix = datetime.now(TAIPEI).strftime('WO-%Y%m%d-')
        self.save('old', prefix.lower() + '002')
        self.assertEqual(self.save('new', '')['orderNumber'], prefix + '003')

    def test_automatic_numbers_are_unique_and_linked_to_the_receivable(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            saved = list(pool.map(lambda index: self.save(f'new-{index}', ''), range(4)))
        numbers = {entry['orderNumber'] for entry in saved}
        self.assertEqual(len(numbers), 4)
        self.assertTrue(all(number.startswith('WO-') for number in numbers))
        self.assertEqual({row['orderNumber'] for row in records.all_records('receivables')}, numbers)

    def test_order_filters_and_billing_month_are_applied_in_storage(self):
        for index, customer, status, date in (
            (1, '甲公司', '已完成', '2026-01-10'),
            (2, '乙公司', '未完成', '2026-01-15'),
            (3, '甲公司', '已完成', '2026-02-12'),
            (4, '甲公司', '未完成', '2026-01-10'),
        ):
            self.save(str(index), f'CODE-{index}', billingCustomer=customer, status=status, orderDate=date)
        page = records.list_records('orders', 1, 1, '甲公司', order_status='已完成')
        self.assertEqual(page['total'], 2)
        self.assertEqual({row['id'] for row in records.list_statement_orders('甲公司', '2026-01', ['已完成'])},
                         {'1'})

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

    def test_line_item_query_matches_normalized_names_within_the_company(self):
        matching = {'billingCustomer': '甲公司', 'orderNumber': 'WO-1', 'itemName': '品名 １０２６０２'}
        records.upsert_record('orders', 'own', matching)
        records.upsert_record('orders', 'other', {**matching, 'billingCustomer': '乙公司'})
        records.upsert_record('orders', 'numeric', {**matching, 'orderNumber': '102602', 'itemName': '其他'})
        self.assertEqual({row['id'] for row in records.load_line_customer_orders('甲公司', item_key='102602')},
                         {'own'})
        self.assertEqual({row['id'] for row in records.load_line_customer_orders('甲公司', numeric_key='102602')},
                         {'numeric'})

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
        self.assertEqual((summary['missingNumbers'],summary['duplicateNumbers']),(150,0))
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

    def test_internal_line_scope_matches_full_ledger_and_limits_lists(self):
        from api import line_bot, line_reads
        orders = [
            {'orderNumber': 'DUPE', 'billingCustomer': '虛構 公司甲', 'status': '已完成', 'totalPrice': 100},
            {'orderNumber': 'dupe', 'billingCustomer': '虛構乙', 'status': '未完成'},
            {'orderNumber': 'C', 'billingCustomer': '虛構公司甲', 'status': '已送出', 'totalPrice': 99},
            {'orderNumber': 'D', 'billingCustomer': '虛構乙', 'status': '已完成', 'totalPrice': 50},
        ]
        receipts = [
            {'orderNumber': 'Dupe', 'customer': '虛構乙', 'amount': 70},
            {'orderId': 'o2', 'amount': 125, 'received': 42},
            {'orderId': 'o3', 'customer': '虛構公司甲', 'amount': 25},
            {'orderId': 'o3', 'customer': '虛構乙', 'amount': 40},
            {'customer': '虛構公司甲', 'amount': 8},
        ]
        orders += [dict(orderNumber=f'F-{i}', status='未完成', orderDate='2026-12-12') for i in range(16)]
        with storage.get_db_connection() as conn:
            for entity, rows in [('orders', orders), ('receivables', receipts)]:
                for i, row in enumerate(rows):
                    conn.execute('INSERT INTO app_records VALUES(%s,%s,%s,%s,false)',
                                 (entity, entity[0]+str(i), storage.Jsonb(row), i+1))
        full = records.snapshot_entities(('orders', 'receivables'))
        for name in ['虛構公司甲', '虛構乙', '查不到']:
            self.assertEqual(line_bot._reconciled_receivables(name), line_bot._reconciled_receivables(name, full))
        self.assertLess(len(line_reads.receipt_scope('虛構公司甲')['orders']), len(orders))
        rows, total = line_reads.order_list('F-', 8, kind='pending', day=date(2026,12,12))
        self.assertEqual((len(rows),total), (8,16))
        self.assertEqual(len(line_bot._search_records('orders', '', 5)), 5)

    def test_exact_customer_query_retains_inactive_namesakes(self):
        for i, name in enumerate(['測試甲','測 試甲','測試甲乙']):
            records.upsert_record('customers',str(i),{'name':name,'active':i!=1})
        page = service.list_entity_payload('fixture','customers',1,2,'測試 甲',exact_name='1')
        self.assertEqual(page['total'], 2)
        self.assertEqual({item['id'] for item in page['items']}, {'0','1'})

    def test_queue_replay_cannot_duplicate_or_resurrect_a_deleted_record(self):
        for entity, data in [('orders', {'orderNumber':'TEST-Q', 'status':'未完成'}),
                             ('customers', {'name':'虛構測試甲'}),
                             ('inventory', {'material':'虛構材料甲'})]:
            operation = str(uuid.uuid4())
            payload = dict(data, _operationId=operation, _expectedVersion=0)
            result = service.upsert_entity_payload('fixture', entity, 'q', payload)
            item = service.check_save_payload('fixture', entity, 'q')['item']
            self.assertEqual((item['_saveOperation'], item['_updatedAt']), (operation, result['updatedAt']))
            with self.assertRaises(service.ApiError):
                service.upsert_entity_payload('fixture', entity, 'q', payload)
            records.delete_record(entity, 'q')
            with self.assertRaises(service.ApiError):
                service.upsert_entity_payload('fixture', entity, 'q', payload)
            self.assertIsNone(service.check_save_payload('fixture', entity, 'q')['item'])
