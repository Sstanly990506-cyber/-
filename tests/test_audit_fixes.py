"""Regression cases reproduced during the October operations audit."""
import copy
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from api import records, service, storage


class AuditFixTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='audit-fixes-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target, name, value in (
            (storage, 'DATABASE_URL', ''), (storage, 'DATA_DIR', self.root),
            (storage, 'LOCAL_STATE_PATH', self.root / 'state.json'),
            (storage, 'ensure_storage', lambda: None),
            (records, 'RECORDS_PATH', self.root / 'records.json'),
            (records, 'RECORD_STORAGE_READY', True),
            (service, 'verify_session_token', lambda token: {'username':'fixture','role':'admin'}),
        ):
            p = patch.object(target, name, value); p.start(); self.addCleanup(p.stop)

    def order(self, record_id='o1', number='WO-1', amount=1000, **extra):
        return {'id':record_id,'orderNumber':number,'status':'已完成','totalPrice':amount,'note':'original',**extra}

    def save(self, row):
        return service.upsert_entity_payload('fixture','orders',row['id'],row)

    def test_reject_invalid_order_numbers_and_preserve_unchanged_legacy_values(self):
        for field in ('sheetCount', 'sizeLength', 'sizeWidth', 'totalPrice', 'unitPrice'):
            for bad in (-1, 'NaN', 'Infinity', True, '不詳'):
                with self.subTest(field=field, bad=bad):
                    order = self.order(record_id='new-' + field, number='WO-' + field, status='未完成', **{field: bad})
                    with self.assertRaises(service.ApiError) as error:
                        self.save(order)
                    self.assertEqual(error.exception.status, 400)
                    self.assertIsNone(records.get_record('orders', order['id']))
        legacy = self.order(record_id='old', number='OLD', status='未完成', sizeLength='待確認')
        records.upsert_record('orders', 'old', legacy)
        self.save({**records.get_record('orders', 'old'), 'itemName': '新版'})
        self.assertEqual(records.get_record('orders', 'old')['sizeLength'], '待確認')
        with self.assertRaises(service.ApiError):
            self.save({**records.get_record('orders', 'old'), 'sizeLength': -1})

    def test_record_versions_reject_coercions_without_mutating_data(self):
        self.save(self.order())
        original = records.get_record('orders','o1')
        tick = original['_updatedAt']
        for bad in (True, False, float(tick), tick + .5, str(tick)+'.0', -1, 2**63, 10**400):
            with self.subTest(bad=bad):
                with self.assertRaises(service.ApiError) as error:
                    self.save({**original, 'note':'invalid', '_expectedVersion':bad})
                self.assertEqual(error.exception.status,400)
                with self.assertRaises(service.ApiError) as error:
                    service.delete_entity_payload('fixture','orders','o1',bad,True)
                self.assertEqual(error.exception.status,400)
                self.assertEqual(records.get_record('orders','o1'),original)
        self.save({**original, 'note':'valid', '_expectedVersion':str(tick)})
        self.assertEqual(records.get_record('orders','o1')['note'],'valid')

    def test_payment_history_and_refunds_preserve_legacy_balance_and_permissions(self):
        records.upsert_record('receivables','fixture-r',{'amount':100,'received':20})
        account={'id':'fixture-finance','username':'fixture','role':'admin','financeUntil':10**20}
        with patch.object(service,'verify_session_token',return_value=account):
            original=records.get_record('receivables','fixture-r')
            body={'entity':'receivables','id':'fixture-r','expectedVersion':original['_updatedAt'],
                  'action':'payment','amount':'30.25','reason':'fixture transfer'}
            first=service.finance_action_payload('fixture',body)
            self.assertEqual(records.get_record('receivables','fixture-r')['received'],50.25)
            self.assertEqual(first['updatedAt'],records.get_record('receivables','fixture-r')['_updatedAt'])
            with self.assertRaises(service.ApiError) as stale:
                service.finance_action_payload('fixture',body)
            self.assertEqual(stale.exception.status,409)
            body.update(action='refund',amount='50.25',expectedVersion=first['updatedAt'],reason='fixture refund')
            second=service.finance_action_payload('fixture',body)
            self.assertEqual(records.get_record('receivables','fixture-r')['received'],0)
            history=service.finance_movements_payload('fixture','receivables','fixture-r')['items']
            self.assertEqual([x['action'] for x in history],['refund','payment'])
            self.assertEqual(history[1]['before'],'20')
            self.assertEqual(history[1]['delta'],'30.25')
            self.assertEqual(float(history[0]['after']),0)
            self.assertTrue(all(x['actorId']=='fixture-finance' for x in history))
            with self.assertRaises(service.ApiError):
                service.finance_action_payload('fixture',{'entity':'receivables','id':'fixture-r','expectedVersion':second['updatedAt'],'action':'delete'})
            with self.assertRaises(service.ApiError):
                service.delete_entity_payload('fixture','receivables','fixture-r',second['updatedAt'],True)
            with self.assertRaises(service.ApiError):
                service.upsert_entity_payload('fixture','financeMovements',history[0]['id'],{})
            self.assertFalse(service.changes_payload('fixture',0)['changes'] and any(x['entity']=='financeMovements' for x in service.changes_payload('fixture',0)['changes']))
        with patch.object(service,'verify_session_token',return_value={'role':'admin'}):
            with self.assertRaises(service.ApiError):
                service.finance_movements_payload('fixture','receivables','fixture-r')

    def test_specific_reversal_is_scoped_and_cannot_be_applied_twice(self):
        records.upsert_record('payables','p',{'amount':100,'paid':20})
        row=records.get_record('payables','p')
        body={'entity':'payables','id':'p','expectedVersion':row['_updatedAt'],'action':'payment','amount':'12.25','reason':'fixture'}
        paid=service.finance_service.action_payload(body)
        original=records.all_records('financeMovements')[0]
        reversal={**body,'expectedVersion':paid['updatedAt'],'action':'reverse','movementId':original['id'],'reason':'wrong entry'}
        records.upsert_record('payables','other',{'amount':100,'paid':50})
        with self.assertRaises(service.ApiError):
            service.finance_service.action_payload({**reversal,'id':'other','expectedVersion':records.get_record('payables','other')['_updatedAt']})
        result=service.finance_service.action_payload(reversal)
        self.assertEqual(records.get_record('payables','p')['paid'],20)
        entries=records.all_records('financeMovements')
        self.assertEqual(len(entries),2)
        self.assertEqual(entries[0]['reversalOf'],original['id'])
        self.assertEqual(float(entries[0]['delta']),-12.25)
        self.assertEqual(records.get_record('financeMovements',original['id']),original)
        with self.assertRaises(service.ApiError) as duplicate:
            service.finance_service.action_payload({**reversal,'expectedVersion':result['updatedAt']})
        self.assertEqual(duplicate.exception.status,409)
        self.assertEqual(len(records.all_records('financeMovements')),2)

    def test_duplicate_legacy_receivables_require_review_before_new_payment(self):
        for rid in ('one','two'):
            records.upsert_record('receivables',rid,{'orderNumber':'legacy','amount':100,'received':0})
        row=records.get_record('receivables','one')
        with self.assertRaises(service.ApiError) as error:
            service.finance_service.action_payload({'entity':'receivables','id':'one','expectedVersion':row['_updatedAt'],
                'action':'payment','amount':10,'reason':'fixture'})
        self.assertEqual(error.exception.status,409)
        self.assertEqual(records.get_record('receivables','one')['received'],0)
        self.assertFalse(records.all_records('financeMovements'))

    def test_cumulative_payment_edits_capture_history_without_retroactive_dates(self):
        service.save_entity_record({'username':'fixture'},'payables','p',{'amount':100,'paid':20})
        row=records.get_record('payables','p')
        service.save_entity_record({},'payables','p',{'_updatedAt':row['_updatedAt'],'note':'note only'})
        self.assertEqual(len(records.all_records('financeMovements')),1)
        row=records.get_record('payables','p')
        service.save_entity_record({},'payables','p',{'_updatedAt':row['_updatedAt'],'paid':0,'_paymentHistory':False})
        row=records.get_record('payables','p')
        self.assertTrue(row['_paymentHistory'])
        self.assertEqual(len(records.all_records('financeMovements')),2)
        self.assertTrue(all(x['recordedAt'] for x in records.all_records('financeMovements')))
        self.assertEqual(len(service.finance_service.payment_warnings('payables',{'amount':100,'paid':110})),1)

    def test_finance_actions_reject_coerced_versions_without_mutating_data(self):
        records.upsert_record('receivables','r',{'amount':100,'received':0})
        original = records.get_record('receivables','r')
        tick = original['_updatedAt']
        for bad in (True, float(tick), tick + .5, 2**63):
            with self.subTest(bad=bad):
                with self.assertRaises(service.ApiError) as error:
                    service.finance_service.action_payload({'entity':'receivables','action':'complete','id':'r','expectedVersion':bad})
                self.assertEqual(error.exception.status,400)
                self.assertEqual(records.get_record('receivables','r'),original)
        service.finance_service.action_payload({'entity':'receivables','action':'complete','id':'r','expectedVersion':str(tick)})
        self.assertEqual(records.get_record('receivables','r')['received'],100)

    def test_actual_cost_integer_overflow_is_a_validation_error(self):
        with self.assertRaises(service.ApiError) as error:
            self.save(self.order(actualCost=10**400))
        self.assertEqual(error.exception.status,400)
        self.assertIsNone(records.get_record('orders','o1'))

    def test_stale_snapshot_cannot_overwrite_price_or_receivable(self):
        self.save(self.order())
        first = records.get_record('orders','o1')
        stale = copy.deepcopy(first)
        first['totalPrice'] = 1500
        self.save(first)
        stale['note'] = 'only editing note'
        with self.assertRaises(service.ApiError) as caught:self.save(stale)
        self.assertEqual(caught.exception.status,409)
        self.assertEqual(records.get_record('orders','o1')['totalPrice'],1500)
        self.assertEqual(records.all_records('receivables')[0]['amount'],1500)

    def test_same_millisecond_write_changes_version(self):
        with patch.object(records,'_now',return_value=100):
            self.save(self.order())
            first = records.get_record('orders','o1')
            second = self.save({**first,'note':'next'})
        self.assertGreater(second['updatedAt'],first['_updatedAt'])

    def test_an_old_browser_without_a_version_cannot_overwrite_existing_data(self):
        self.save(self.order())
        with self.assertRaises(service.ApiError) as caught:self.save(self.order(amount=1))
        self.assertEqual(caught.exception.status,409)
        self.assertEqual(records.get_record('orders','o1')['totalPrice'],1000)

    def test_concurrent_duplicate_number_only_creates_one_receivable(self):
        barrier = threading.Barrier(2)
        original = service.get_record
        def simultaneous_read(entity, record_id):
            value = original(entity, record_id)
            if entity == 'orders':barrier.wait(timeout=5)
            return value
        def create(record_id):
            try:
                self.save(self.order(record_id=record_id)); return 200
            except service.ApiError as err:return err.status
        with patch.object(service,'get_record',side_effect=simultaneous_read):
            with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(create,['o1','o2']))
        self.assertEqual(sorted(statuses),[200,409])
        self.assertEqual(len(records.all_records('orders')),1)
        self.assertEqual(len(records.all_records('receivables')),1)

    def test_whitespace_does_not_bypass_order_number_uniqueness(self):
        self.save(self.order())
        with self.assertRaises(service.ApiError) as caught:self.save(self.order('other','\tWO-1\n'))
        self.assertEqual(caught.exception.status,409)
        self.assertEqual(len(records.all_records('receivables')),1)

    def test_order_number_case_in_writes_backups_and_legacy_edits(self):
        self.save(self.order(number='Abc-1', status='未完成'))
        with self.assertRaisesRegex(service.ApiError, '編號已存在'):
            self.save(self.order('other', 'abc-1'))
        rows = {entity: [] for entity in records.ENTITY_FIELDS}
        rows['orders'] = [self.order(number='Abc-1'), self.order('other', ' ABC-1 ')]
        with self.assertRaisesRegex(ValueError, '第 1 筆與第 2 筆'):
            records.validate_backup_records(rows)
        records.upsert_record('orders', 'old', self.order('old', 'ABC-1', status='未完成'))
        for rid in ['old', 'o1']:
            self.save({**records.get_record('orders', rid), 'itemName': '已核對'})
        self.assertIsNone(service.finance_service.entry_payload('abc-1')['order'])
        self.assertEqual(records.get_record('orders', 'o1')['orderNumber'], 'Abc-1')

    def test_finance_write_rejects_invalid_changes_and_keeps_legacy_data(self):
        for entity, paid in [('receivables', 'received'), ('payables', 'paid')]:
            for field in ('amount', paid):
                for bad in (-1, True, None, '', 'NaN', 'Infinity', '-1e-9999'):
                    with self.subTest(entity=entity, field=field, bad=bad):
                        with self.assertRaisesRegex(service.ApiError, '非負'):
                            service.save_entity_record({}, entity, 'bad', {field: bad})
                        self.assertIsNone(records.get_record(entity, 'bad'))
            legacy = {'amount': -1, paid: 0, 'note': 'original'}
            records.upsert_record(entity, 'old', legacy)
            service.save_entity_record({}, entity, 'old', {'note': '待核對'})
            saved = records.get_record(entity, 'old')
            self.assertEqual((saved['amount'], saved['note']), (-1, '待核對'))
            with self.assertRaisesRegex(service.ApiError, '非負'):
                service.finance_service.action_payload({'action': 'complete', 'entity': entity, 'id': 'old',
                                                        'expectedVersion': saved['_updatedAt']})
            service.save_entity_record({}, entity, 'old', {'amount': '12.50', paid: 13})
            self.assertEqual(records.get_record(entity, 'old')[paid], 13)

    def test_backup_identifies_negative_finance_and_inventory_fields(self):
        rows = {entity: [] for entity in records.ENTITY_FIELDS}
        rows.update(receivables=[{'id': 'r', 'received': -1}], payables=[{'id': 'p', 'amount': -2}],
                    orders=[{'id': 'o', 'sizeWidth': -3}], inventory=[{'id': 'i', 'stock': -4}])
        with self.assertRaises(records.BackupFieldError) as result:
            records.validate_backup_records(rows)
        self.assertEqual({(item['entity'], item['field']) for item in result.exception.issues},
                         {('receivables', 'received'), ('payables', 'amount'), ('orders', 'sizeWidth'), ('inventory', 'stock')})

    def test_editing_order_preserves_reviewed_receivable_fields(self):
        self.save(self.order(orderDate='2026-11-15', billingCustomer='甲公司'))
        receipt = records.get_record('receivables', 'auto-order-o1')
        records.upsert_record('receivables', receipt['id'], {**receipt, 'date':'2026-12-04',
                              'amount':900, 'customer':'乙公司', 'received':300})
        before = records.get_record('receivables', receipt['id'])
        self.save({**records.get_record('orders','o1'), 'itemName':'新版海報'})
        self.assertEqual(records.get_record('receivables', receipt['id']), before)
        self.save({**records.get_record('orders','o1'), 'orderNumber':'WO-2'})
        updated = records.get_record('receivables', receipt['id'])
        self.assertEqual(updated['orderNumber'], 'WO-2')
        for field in ('date', 'amount', 'customer', 'received'):
            self.assertEqual(updated[field], before[field])

    def test_legacy_receivable_keeps_paid_money_when_number_changes(self):
        records.upsert_record('orders','o1',self.order())
        records.upsert_record('receivables','legacy',{'id':'legacy','source':'auto-order','orderNumber':'WO-1','amount':1000,'received':300})
        self.save({**records.get_record('orders','o1'),'orderNumber':'WO-RENAMED'})
        rows = records.all_records('receivables')
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['id'],rows[0]['orderId'],rows[0]['orderNumber'],rows[0]['received']),('legacy','o1','WO-RENAMED',300))

    def test_old_duplicate_numbers_do_not_delete_other_orders_receivable(self):
        for record_id in ['o1','o2']:records.upsert_record('orders',record_id,self.order(record_id))
        for record_id in ['o1','o2']:
            records.upsert_record('receivables',record_id,{'id':record_id,'source':'auto-order','orderId':record_id,'orderNumber':'WO-1','amount':1000})
        service.delete_entity_payload('fixture','orders','o1')
        self.assertEqual([row['orderId'] for row in records.all_records('receivables')],['o2'])

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_malformed_restore_preserves_original_records_and_settings(self):
        self.save(self.order())
        storage.write_local_state_file({'syncTick':1,'settings':{'appTitle':'Original'}})
        before = records.RECORDS_PATH.read_bytes()
        state_before = storage.LOCAL_STATE_PATH.read_bytes()
        for bad in ['wrong-type',[42],[{'id':'same'},{'id':'same'}]]:
            backup = records.export_records(); backup['orders'] = bad
            with self.assertRaises(service.ApiError):
                service.restore_backup_payload('fixture',{'confirm':'還原備份','backup':{'records':backup,'settings':{'appTitle':'Changed'}}})
            self.assertEqual(records.RECORDS_PATH.read_bytes(),before)
            self.assertEqual(storage.LOCAL_STATE_PATH.read_bytes(),state_before)

    def test_completion_time_survives_unrelated_edits(self):
        self.save(self.order(status='未完成'))
        row = records.get_record('orders', 'o1')
        self.assertNotIn('completedAt', row)
        self.save({**row, 'status': '已完成'})
        completed = records.get_record('orders', 'o1')
        self.assertIn('completedAt', completed)
        self.save({**completed, 'itemName': '新名稱', 'completedAt': '2020-01-01T00:00:00Z'})
        edited = records.get_record('orders', 'o1')
        self.assertEqual(edited['completedAt'], completed['completedAt'])

    def test_backup_preview_rejects_invalid_order_values(self):
        original = {entity: [] for entity in records.ENTITY_FIELDS}
        for field, value in [('status', '示範無效狀態'), ('totalPrice', '示範非數字')]:
            with self.subTest(field=field):
                backup = {**original, 'orders': [{'id': 'fixture', field: value}]}
                with self.assertRaisesRegex(ValueError, 'orders.*第 1 筆'):
                    records.validate_backup_records(backup)

    def test_backup_reports_multiple_invalid_rows_and_normalizes_legacy_status(self):
        entities = {entity: [] for entity in records.ENTITY_FIELDS}
        entities['orders'] = [{'id': '1', 'totalPrice': 'bad'}, {'id': '2', 'totalPrice': 'bad'}]
        with self.assertRaises(records.BackupFieldError) as caught:
            records.validate_backup_records(entities)
        self.assertEqual(caught.exception.issues[0]['count'], 2)
        self.assertEqual(caught.exception.issues[0]['rows'], [1, 2])
        entities['orders'] = [{'id': '1', 'status': '完成'}]
        adjustments = {}
        prepared = records.validate_backup_records(entities, adjustments=adjustments)
        self.assertEqual(adjustments, {'完成': 1})
        self.assertEqual(prepared[0][2]['status'], '已完成')

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_restore_preview_and_confirm_reject_duplicate_order_numbers(self):
        self.save(self.order())
        before = records.RECORDS_PATH.read_bytes()
        backup = service.backup_payload('fixture')['backup']
        backup['records']['orders'].append(self.order('another'))
        for action, extra in ((service.restore_preview_payload, {}),
                              (service.restore_backup_payload, {'confirm': '還原備份'})):
            with self.assertRaisesRegex(service.ApiError, '工單編號.*重複'):
                action('fixture', {'backup': backup, **extra})
            self.assertEqual(records.RECORDS_PATH.read_bytes(), before)

    def test_restore_storage_failure_rolls_back_settings_and_records(self):
        self.save(self.order())
        storage.write_local_state_file({'syncTick':1,'settings':{'appTitle':'Original'}})
        before = records.RECORDS_PATH.read_bytes()
        state_before = storage.LOCAL_STATE_PATH.read_bytes()
        backup = records.export_records(); backup['orders'] = [self.order('other','WO-OTHER')]
        with patch.object(records,'_write_local',side_effect=OSError('fixture disk failure')):
            with self.assertRaises(OSError):records.restore_records(backup,{'settings':{'appTitle':'Changed'}})
        self.assertEqual(records.RECORDS_PATH.read_bytes(),before)
        self.assertEqual(storage.LOCAL_STATE_PATH.read_bytes(),state_before)
        self.assertEqual(service.restore_points_payload('fixture')['points'], [])

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_restore_approval_is_bound_to_data_actor_time_and_state(self):
        self.save(self.order())
        body = dict(confirm='還原備份', backup=service.backup_payload('fixture')['backup'])
        with self.assertRaises(service.ApiError):
            service.restore_backup_payload('fixture', body)
        body['requestId'] = service.restore_preview_payload('fixture', body)['requestId']
        altered = copy.deepcopy(body)
        altered['backup']['records']['orders'][0]['note'] = 'changed'
        with self.assertRaises(service.ApiError):
            service.restore_backup_payload('fixture', altered)
        with self.assertRaises(service.ApiError):
            service.restore_backup_payload('other', body)
        with patch('api.backup_service.time.time',return_value=9999999999), self.assertRaises(service.ApiError):
            service.restore_backup_payload('fixture', body)
        records.upsert_record('inventory','late',{'stock':7})
        with self.assertRaisesRegex(service.ApiError, '資料已變動'):
            service.restore_backup_payload('fixture',body)
        self.assertEqual(records.get_record('inventory','late')['stock'],7)
        self.assertEqual(service.restore_points_payload('fixture')['points'],[])

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_legacy_backup_preview_recovery_and_repeated_confirm(self):
        # The original version 1 exporter did not emit the two later categories.
        self.save(self.order())
        records.upsert_record('priceRules', 'rule', {'rate': 20})
        records.upsert_record('lineDestinations', 'dest', {'name': 'fixture'})
        original = service.backup_payload('fixture')['backup']
        incoming = copy.deepcopy(original)
        incoming['records'].pop('priceRules')
        incoming['records'].pop('lineDestinations')
        incoming['records']['orders'][0]['note'] = 'restored'
        payload = {'backup': incoming}
        preview = service.restore_preview_payload('fixture', payload)
        self.assertEqual(preview['exportedAt'], original['exportedAt'])
        self.assertEqual(preview['counts']['orders'], 1)
        self.assertNotIn('lineDestinations', preview['counts'])
        self.assertEqual(service.restore_points_payload('fixture')['points'], [])
        self.assertEqual(records.get_record('orders', 'o1')['note'], 'original')
        payload.update(confirm='還原備份', requestId=preview['requestId'])
        result = service.restore_backup_payload('fixture', payload)
        self.assertEqual(records.get_record('orders', 'o1')['note'], 'restored')
        self.assertEqual(records.get_record('priceRules', 'rule')['rate'], 20)
        self.assertEqual(records.get_record('lineDestinations', 'dest')['name'], 'fixture')
        snapshot = service.restore_points_payload('fixture', result['restorePointId'])['backup']
        self.assertEqual(snapshot['records'], original['records'])
        with self.assertRaisesRegex(service.ApiError, '這次還原已完成'):
            service.restore_backup_payload('fixture', payload)
        self.assertEqual(len(service.restore_points_payload('fixture')['points']), 1)
        approval = service.restore_preview_payload('fixture', {'backup':snapshot})
        service.restore_backup_payload('fixture', {'confirm':'還原備份','backup':snapshot,'requestId':approval['requestId']})
        self.assertEqual(service.backup_payload('fixture')['backup']['records'], original['records'])

    def test_restore_points_and_preview_require_an_administrator(self):
        with patch.object(service, 'verify_session_token', return_value={'role': 'ops'}):
            for action, args in [(service.restore_preview_payload, ({},)),
                                 (service.restore_points_payload, ()),
                                 (service.restore_points_payload, ('bad-id',)),
                                 (service.restore_backup_payload, ({},))]:
                with self.subTest(action=action, args=args), self.assertRaises(service.ApiError) as error:
                    action('fixture', *args)
                self.assertEqual(error.exception.status, 403)

    def test_dashboard_counts_all_pages_and_excludes_finished_sent_cancelled(self):
        with patch.object(records,'_now',return_value=100):
            for index in range(150):records.upsert_record('orders',str(index),self.order(str(index),f'WO-{index}',status='未完成' if index == 0 or index >= 100 else '已完成'))
        for status in ['已送出','已取消']:records.upsert_record('orders',status,self.order(status,status,status=status))
        self.assertEqual(service.dashboard_payload('fixture')['summary']['pendingOrders'],51)
        records.upsert_record('orders','new',self.order('new',' wo-0 '))
        self.assertEqual(service.dashboard_payload('fixture')['summary']['duplicateNumbers'],1)
        service.list_entity_payload('fixture','orders',page=2)
        self.assertEqual(service.dashboard_payload('fixture')['summary']['pendingOrders'],51)

    def test_dashboard_does_not_expose_locked_finance_or_driver_money(self):
        with patch.object(service,'verify_session_token',return_value={'role':'finance'}):
            summary = service.dashboard_payload('fixture')['summary']
            self.assertTrue(summary['financeLocked'])
            self.assertNotIn('pendingReceivables',summary)
        with patch.object(service,'verify_session_token',return_value={'role':'driver'}):
            summary = service.dashboard_payload('fixture')['summary']
            self.assertNotIn('pendingReceivables',summary)
            self.assertNotIn('lowInventory',summary)

    def test_trip_save_uses_same_stable_receivable_and_atomic_audit(self):
        self.save(self.order(status='未完成'))
        result = service.execute_trip_payload('fixture',{'orderIds':['o1']})
        self.assertEqual(result['updated'],1)
        self.assertEqual(records.all_records('receivables')[0]['orderId'],'o1')
        self.assertEqual(records.all_records('audits')[0]['after'],'已送出')

    def test_paid_balance_survives_reopening_and_order_deletion_is_rejected(self):
        self.save(self.order())
        receipt = records.all_records('receivables')[0]
        records.upsert_record('receivables', receipt['id'], {**receipt, 'received': 300})
        for status in ('未完成', '已完成'):
            self.save({**records.get_record('orders', 'o1'), 'status': status})
            current = records.get_record('receivables', receipt['id'])
            self.assertEqual((current['amount'], current['received']), (1000, 300))
        with self.assertRaises(service.ApiError) as caught:
            service.delete_entity_payload('fixture', 'orders', 'o1')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(records.get_record('receivables', receipt['id'])['received'], 300)

    def test_dispatch_rolls_back_all_orders_when_one_changes_before_commit(self):
        for number in (1, 2):
            self.save({**self.order(record_id=f'o{number}'), 'orderNumber': f'WO-{number}', 'status': '未完成'})
        versions = {rid: records.get_record('orders', rid)['_updatedAt'] for rid in ('o1', 'o2')}
        def commit_with_race(*args, **kwargs):
            order = records.get_record('orders', 'o2')
            records.write_record_batch([('orders', 'o2', {**order, 'address': '新地址'})])
            return records.write_record_batch(*args, **kwargs)
        with patch.object(service, 'write_record_batch', side_effect=commit_with_race):
            with self.assertRaises(service.ApiError) as caught:
                service.execute_trip_payload('fixture', {'orderIds': ['o1', 'o2'], 'expectedVersions': versions})
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(records.get_record('orders', 'o1')['status'], '未完成')
        self.assertEqual(records.get_record('orders', 'o2')['status'], '未完成')
        self.assertFalse(records.all_records('receivables'))

    def test_inactive_customer_blocks_new_order_without_blocking_old_order(self):
        records.upsert_record('customers','fixture-customer',{'name':'fixture company','active':True})
        self.save(self.order(upstream='fixture company'))
        original = records.get_record('orders','o1')
        self.assertEqual(original['billingCustomerId'],'fixture-customer')
        records.upsert_record('customers','fixture-customer',{'name':'fixture company','active':False})
        self.save({**original,'note':'historical edit'})
        current = records.get_record('orders','o1')
        self.assertEqual(current['billingCustomerId'],'fixture-customer')
        self.assertEqual(current['note'],'historical edit')
        with self.assertRaises(service.ApiError) as caught:
            self.save(self.order('o2','WO-2',upstream='fixture company'))
        self.assertEqual(caught.exception.status,409)
        self.assertIsNone(records.get_record('orders','o2'))
        self.assertEqual(len(records.all_records('receivables')),1)

    def test_inventory_movement_conversion_history_and_low_stock_notice(self):
        self.upsert_inventory_history_fixture()
        row = records.get_record('inventory','i-history')
        service.upsert_entity_payload('fixture','inventory','i-history',{**row,'unitConversions':{'桶':'2.5'}})
        row = records.get_record('inventory','i-history')
        body = {'id':'i-history','expectedVersion':row['_updatedAt'],'action':'receive',
                'quantity':'2','unit':'桶','reason':'fixture delivery'}
        result = service.inventory_movement_payload('fixture',body)
        self.assertEqual(result['stock'],9)
        self.assertEqual(result['updatedAt'],records.get_record('inventory','i-history')['_updatedAt'])
        with self.assertRaises(service.ApiError) as stale:
            service.inventory_movement_payload('fixture',body)
        self.assertEqual(stale.exception.status,409)
        body.update(expectedVersion=result['updatedAt'],action='issue',quantity='20',unit='kg')
        with self.assertRaises(service.ApiError):
            service.inventory_movement_payload('fixture',body)
        body.update(quantity='8')
        result = service.inventory_movement_payload('fixture',body)
        self.assertEqual(result['stock'],1)
        self.assertEqual(len([e for e in records.all_records('events') if e.get('kind')=='inventory_low']),1)
        body.update(expectedVersion=result['updatedAt'],action='count',quantity='1',reason='fixture count')
        result = service.inventory_movement_payload('fixture',body)
        self.assertEqual(len([e for e in records.all_records('events') if e.get('kind')=='inventory_low']),1)
        records.upsert_record('audits','unrelated',{'entity':'orders','recordId':'i-history'})
        with patch.object(service,'verify_session_token',return_value={'role':'ops','allowedViews':['inventoryView']}):
            history = service.inventory_history_payload('fixture','i-history')['items']
            self.assertEqual(len(history),5)
            self.assertTrue(all(row['recordId']=='i-history' for row in history))
            self.assertEqual(history[0]['reason'],'fixture count')
            with self.assertRaises(service.ApiError):
                service.inventory_history_payload('fixture','')
        audit = history[0]
        with self.assertRaises(service.ApiError) as edit:
            service.upsert_entity_payload('fixture','audits',audit['id'],{'before':'tamper'})
        self.assertEqual(edit.exception.status,403)
        with self.assertRaises(service.ApiError) as delete:
            service.delete_entity_payload('fixture','audits',audit['id'])
        self.assertEqual(delete.exception.status,403)

    def test_inventory_conversion_validation_and_legacy_preservation(self):
        self.upsert_inventory_history_fixture()
        for bad in ({'kg':1},{'桶':0},{'桶':True},{'桶':'NaN'},{'桶':-1},[]):
            row=records.get_record('inventory','i-history')
            with self.assertRaises(service.ApiError):
                service.upsert_entity_payload('fixture','inventory','i-history',{**row,'unitConversions':bad})
        row=records.get_record('inventory','i-history')
        service.upsert_entity_payload('fixture','inventory','i-history',{**row,'unitConversions':{'桶':2}})
        row=records.get_record('inventory','i-history')
        row.pop('unitConversions')
        service.upsert_entity_payload('fixture','inventory','i-history',{**row,'note':'legacy client'})
        self.assertEqual(records.get_record('inventory','i-history')['unitConversions'],{'桶':'2'})
        service.inventory_import_payload('fixture',{'items':[{'material':'fixture material','stock':2,'safetyStock':1,'unit':'箱'}]})
        self.assertNotIn('unitConversions',records.get_record('inventory','i-history'))

    def test_inventory_history_tracks_mutations_not_unchanged_notes(self):
        self.upsert_inventory_history_fixture()
        row = records.get_record('inventory','i-history')
        service.upsert_entity_payload('fixture','inventory','i-history',{**row,'note':'note only'})
        self.assertEqual(len(records.all_records('audits')),1)
        row = records.get_record('inventory','i-history')
        saved = service.upsert_entity_payload('fixture','inventory','i-history',{**row,'stock':6})
        self.assertEqual(saved['updatedAt'], records.get_record('inventory','i-history')['_updatedAt'])
        with self.assertRaises(service.ApiError):
            service.upsert_entity_payload('fixture','inventory','i-history',{**row,'stock':99})
        result = service.inventory_import_payload('fixture',{'items':[{'material':'fixture material','stock':2,'safetyStock':1,'unit':'kg'}]})
        self.assertEqual(result['imported'],1)
        row = records.get_record('inventory','i-history')
        service.delete_entity_payload('fixture','inventory','i-history',row['_updatedAt'],True)
        history = {item['action']:item for item in records.all_records('audits') if item.get('entity')=='inventory'}
        self.assertEqual(set(history),{'create','update','import','delete'})
        self.assertIsNone(history['create']['inventoryBefore'])
        self.assertEqual(history['update']['inventoryBefore']['stock'],4)
        self.assertEqual(history['update']['inventoryAfter']['stock'],6)
        self.assertEqual(history['import']['inventoryBefore']['stock'],6)
        self.assertEqual(history['import']['inventoryAfter']['stock'],2)
        self.assertEqual(history['delete']['inventoryBefore']['stock'],2)
        self.assertIsNone(history['delete']['inventoryAfter'])
        self.assertTrue(all(item['user']=='fixture' for item in history.values()))
        self.assertIsNone(records.get_record('inventory','i-history'))

    def upsert_inventory_history_fixture(self):
        service.upsert_entity_payload('fixture','inventory','i-history',
            {'id':'i-history','material':'fixture material','stock':4,'safetyStock':1,'unit':'kg'})

    def test_single_and_bulk_inventory_share_numeric_validation(self):
        good = {'material': '虛構測試品項', 'stock': 3.5, 'safetyStock': 0}
        created = service.upsert_entity_payload('fixture', 'inventory', 'valid', good)
        for field in ('stock', 'safetyStock'):
            for bad in (-1, -0.5, True, False, '3', None, float('nan'),
                        float('inf'), -float('inf'), 10**400):
                with self.subTest(field=field, bad=bad):
                    before = records.get_record('inventory', 'valid')
                    with self.assertRaises(service.ApiError) as single:
                        service.upsert_entity_payload('fixture', 'inventory', 'valid',
                            {**before, field: bad, '_expectedVersion': before['_updatedAt']})
                    self.assertEqual(single.exception.status, 400)
                    with self.assertRaises(service.ApiError) as bulk:
                        service.inventory_import_payload('fixture', {'items': [{**good, field: bad}]})
                    self.assertEqual(bulk.exception.status, 400)
                    self.assertEqual(records.get_record('inventory', 'valid'), before)
        self.assertEqual(records.get_record('inventory', 'valid')['_updatedAt'], created['updatedAt'])
        service.inventory_import_payload('fixture', {'items': [{**good, 'stock': 0, 'safetyStock': 2.5}]})
        self.assertEqual(records.get_record('inventory', 'valid')['stock'], 0)
        self.assertEqual(records.get_record('inventory', 'valid')['safetyStock'], 2.5)

    def test_inventory_import_matches_off_page_items_and_exports_all_search_matches(self):
        records.write_record_batch([
            ('inventory', f'i{i:03}', {'material': f'材料{i}', 'category': '薄膜', 'unit': 'kg', 'stock': 5, 'safetyStock': 0})
            for i in range(260)
        ])
        item = {'material': '材料259', 'category': '薄膜', 'unit': 'kg', 'stock': 2, 'safetyStock': 0}
        result = service.inventory_import_payload('fixture', {'items': [item]})
        self.assertEqual(result['imported'], 1)
        self.assertEqual(records.get_record('inventory', 'i259')['stock'], 2)
        for page, expected in ((1, 250), (2, 10)):
            result = service.inventory_export_payload('fixture', '薄膜', page)
            self.assertEqual(result['total'], 260)
            self.assertEqual(len(result['items']), expected)
        snapshot = service.inventory_export_payload('fixture', '薄膜', snapshot='1', inventory_sort='stock-asc')
        self.assertEqual(len(snapshot['items']), 260)
        self.assertEqual(snapshot['items'][0]['id'], 'i259')

    def test_dispatch_list_filters_status_and_keeps_known_selection_across_pages(self):
        records.write_record_batch([
            ('orders', f'o{i:03}', {'orderNumber': f'DEL-{i:03}', 'status': '已送出' if i == 101 else '未完成'})
            for i in range(102)
        ])
        result = service.trip_orders_payload('fixture', 2, '', 'o001')
        self.assertEqual(result['total'], 101)
        self.assertEqual([row['id'] for row in result['items']], ['o100'])
        self.assertEqual([row['id'] for row in result['selected']], ['o001'])

    def test_stale_delete_cannot_remove_recent_order_or_receivable(self):
        self.save(self.order())
        first=records.get_record('orders','o1')
        self.save({**first,'totalPrice':1800})
        with self.assertRaises(service.ApiError) as caught:
            service.delete_entity_payload('fixture','orders','o1',first['_updatedAt'],True)
        self.assertEqual(caught.exception.status,409)
        self.assertEqual(records.get_record('orders','o1')['totalPrice'],1800)
        self.assertEqual(records.all_records('receivables')[0]['amount'],1800)

    def test_stale_customer_delete_keeps_newer_record(self):
        records.upsert_record('customers', 'c1', {'name': '原客戶'})
        original = records.get_record('customers', 'c1')
        records.upsert_record('customers', 'c1', {'name': '已修改'})
        with self.assertRaises(service.ApiError) as caught:
            service.delete_entity_payload('fixture', 'customers', 'c1', original['_updatedAt'], True)
        self.assertEqual(caught.exception.status, 409)
        latest = records.get_record('customers', 'c1')
        self.assertEqual(latest['name'], '已修改')
        service.delete_entity_payload('fixture', 'customers', 'c1', latest['_updatedAt'], True)
        self.assertIsNone(records.get_record('customers', 'c1'))

    def test_corrupt_local_record_file_is_not_overwritten(self):
        original = b'{broken json'
        records.RECORDS_PATH.write_bytes(original)
        for operation in (
            lambda: records.upsert_record('customers', 'c1', {'name': '測試'}),
            lambda: records.delete_record('customers', 'c1'),
            lambda: records.write_record_batch([('customers', 'c1', {'name': '測試'})]),
        ):
            with self.assertRaisesRegex(RuntimeError, '保留原始檔案'):
                operation()
            self.assertEqual(records.RECORDS_PATH.read_bytes(), original)

    def test_http_delete_requires_version_and_current_delete_removes_linked_records(self):
        self.save(self.order())
        with self.assertRaises(service.ApiError) as caught:
            service.delete_entity_payload('fixture','orders','o1',None,True)
        self.assertEqual(caught.exception.status,409)
        latest=records.get_record('orders','o1')
        service.delete_entity_payload('fixture','orders','o1',latest['_updatedAt'],True)
        self.assertIsNone(records.get_record('orders','o1'))
        self.assertEqual(records.all_records('receivables'),[])

    def test_sort_batch_preserves_business_data_and_rejects_stale_batch_without_partial_writes(self):
        for i in range(3):self.save(self.order(f'o{i}',f'WO-{i}',1000+i,sortOrder=i))
        original={row['id']:row for row in records.all_records('orders')}
        payload={'orders':[{'id':f'o{i}','_expectedVersion':original[f'o{i}']['_updatedAt']} for i in [2,0,1]]}
        result=service.reorder_orders_payload('fixture',payload)
        self.assertEqual([row['id'] for row in result['orders']],['o2','o0','o1'])
        saved={row['id']:row for row in records.all_records('orders')}
        self.assertEqual([saved[f'o{i}']['sortOrder'] for i in range(3)],[1,2,0])
        for rid,row in saved.items():self.assertEqual(row['totalPrice'],original[rid]['totalPrice'])
        with self.assertRaises(service.ApiError) as caught:service.reorder_orders_payload('fixture',payload)
        self.assertEqual(caught.exception.status,409)
        self.assertEqual({row['id']:row for row in records.all_records('orders')},saved)

    def test_sort_race_after_reads_is_rejected_atomically(self):
        for i in range(2):self.save(self.order(f'o{i}',f'WO-{i}',sortOrder=i))
        original={row['id']:row for row in records.all_records('orders')}
        payload={'orders':[{'id':f'o{i}','_expectedVersion':original[f'o{i}']['_updatedAt']} for i in [1,0]]}
        batch=records.write_record_batch
        def racing_write(writes,**kwargs):
            changed={k:v for k,v in original['o0'].items() if k!='_updatedAt'}
            changed['note']='other operator'
            batch([('orders','o0',changed)],expected_versions={('orders','o0'):original['o0']['_updatedAt']})
            return batch(writes,**kwargs)
        with patch.object(service,'write_record_batch',side_effect=racing_write):
            with self.assertRaises(service.ApiError) as caught:service.reorder_orders_payload('fixture',payload)
        self.assertEqual(caught.exception.status,409)
        self.assertEqual(records.get_record('orders','o0')['note'],'other operator')
        self.assertEqual(records.get_record('orders','o1'),original['o1'])
        self.assertEqual(records.get_record('orders','o0')['sortOrder'],0)

    def test_sort_rejects_duplicate_rows_and_unauthorized_accounts(self):
        with self.assertRaises(service.ApiError) as caught:
            service.reorder_orders_payload('fixture',{'orders':[{'id':'x','_expectedVersion':0}]*2})
        self.assertEqual(caught.exception.status,400)
        with patch.object(service,'verify_session_token',return_value={'role':'viewer'}):
            with self.assertRaises(service.ApiError) as caught:service.reorder_orders_payload('fixture',{})
        self.assertEqual(caught.exception.status,403)


    def test_old_per_row_sort_api_cannot_partially_reorder(self):
        self.save(self.order(sortOrder=0))
        first=records.get_record('orders','o1')
        with self.assertRaises(service.ApiError) as caught:self.save({**first,'sortOrder':1})
        self.assertEqual(caught.exception.status,409)
        self.assertEqual(records.get_record('orders','o1')['sortOrder'],0)


    def test_http_routes_enforce_delete_version_and_support_atomic_sort(self):
        from api_server import app
        if app is None:self.skipTest('Flask unavailable')
        for i in range(2):self.save(self.order(f'o{i}',f'WO-{i}',sortOrder=i))
        client=app.test_client();headers={'Authorization':'Bearer fixture'}
        self.assertEqual(client.delete('/api/data/orders/o0',headers=headers).status_code,409)
        rows={row['id']:row for row in records.all_records('orders')}
        payload={'orders':[{'id':f'o{i}','_expectedVersion':rows[f'o{i}']['_updatedAt']} for i in [1,0]]}
        self.assertEqual(client.post('/api/orders/reorder',json=payload,headers=headers).status_code,200)
        stale=client.delete('/api/data/orders/o0?expectedVersion='+str(rows['o0']['_updatedAt']),headers=headers)
        self.assertEqual(stale.status_code,409)
        self.assertIsNotNone(records.get_record('orders','o0'))


    def test_two_operators_cannot_both_commit_sort_from_the_same_snapshot(self):
        for i in range(3):self.save(self.order(f'o{i}',f'WO-{i}',sortOrder=i))
        rows={row['id']:row for row in records.all_records('orders')}
        def sort(ids):
            try:
                service.reorder_orders_payload('fixture',{'orders':[{'id':rid,'_expectedVersion':rows[rid]['_updatedAt']} for rid in ids]})
                return ids
            except service.ApiError as err:return err.status
        permutations=[['o2','o0','o1'],['o1','o2','o0']]
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(sort,permutations))
        self.assertEqual(results.count(409),1)
        accepted=next(result for result in results if isinstance(result,list))
        actual=sorted(records.all_records('orders'),key=lambda row:row['sortOrder'])
        self.assertEqual([row['id'] for row in actual],accepted)


    def test_sort_preserves_page_rank_slots(self):
        for i in range(3):self.save(self.order(f'o{i}',f'WO-{i}',sortOrder=100+i))
        rows={row['id']:row for row in records.all_records('orders')}
        service.reorder_orders_payload('fixture',{'orders':[{'id':rid,'_expectedVersion':rows[rid]['_updatedAt']} for rid in ['o2','o1']]})
        self.assertEqual(records.get_record('orders','o2')['sortOrder'],101)
        self.assertEqual(records.get_record('orders','o1')['sortOrder'],102)
        self.assertEqual(records.get_record('orders','o0'),rows['o0'])


    def test_relative_move_uses_latest_business_fields_and_only_changes_order_position(self):
        for i in range(3):self.save(self.order(f'o{i}',f'WO-{i}',sortOrder=i))
        old=records.get_record('orders','o0')
        self.save({**old,'totalPrice':1900,'note':'other operator'})
        receivables=records.all_records('receivables')
        result=service.move_order_payload('fixture',{'id':'o0','targetId':'o2','after':True,'totalPrice':1})
        self.assertEqual(result['orders'][0]['totalPrice'],1900)
        self.assertEqual(records.get_record('orders','o0')['note'],'other operator')
        self.assertEqual(records.all_records('receivables'),receivables)
        actual=sorted(records.all_records('orders'),key=lambda row:row['sortOrder'])
        self.assertEqual([row['id'] for row in actual],['o1','o2','o0'])

    def test_relative_move_normalizes_legacy_ranks_and_rejects_deleted_targets(self):
        for i in range(3):self.save(self.order(f'o{i}',f'WO-{i}',sortOrder=None))
        service.move_order_payload('fixture',{'id':'o0','targetId':'o2','after':False})
        rows=records.all_records('orders');self.assertEqual(len(set(row['sortOrder'] for row in rows)),3)
        ordered=sorted(rows,key=lambda row:row['sortOrder'])
        self.assertEqual(ordered.index(next(row for row in ordered if row['id']=='o2')),ordered.index(next(row for row in ordered if row['id']=='o0'))+1)
        version=records.get_record('orders','o2')['_updatedAt']
        service.delete_entity_payload('fixture','orders','o2',version,True)
        before=records.all_records('orders')
        with self.assertRaises(service.ApiError) as caught:service.move_order_payload('fixture',{'id':'o0','targetId':'o2'})
        self.assertEqual(caught.exception.status,409);self.assertEqual(records.all_records('orders'),before)

    def test_relative_moves_from_two_users_both_complete_without_losing_orders(self):
        for i in range(4):self.save(self.order(f'o{i}',f'WO-{i}',sortOrder=i))
        def move(spec):return service.move_order_payload('fixture',spec)
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(move,[{'id':'o0','targetId':'o2','after':True},{'id':'o1','targetId':'o3','after':True}]))
        self.assertTrue(all(row['ok'] for row in result))
        rows=records.all_records('orders');self.assertEqual(len(rows),4);self.assertEqual(len(set(row['sortOrder'] for row in rows)),4)
        self.assertTrue(all(row['totalPrice']==1000 for row in rows))

    def test_relative_move_route_and_permissions(self):
        from api_server import app
        for i in range(2):self.save(self.order(f'o{i}',f'WO-{i}',sortOrder=i))
        if app is not None:
            result=app.test_client().post('/api/orders/move',json={'id':'o0','targetId':'o1','after':True},headers={'Authorization':'Bearer fixture'})
            self.assertEqual(result.status_code,200)
        with patch.object(service,'verify_session_token',return_value={'role':'viewer'}):
            with self.assertRaises(service.ApiError) as caught:service.move_order_payload('fixture',{'id':'o0','targetId':'o1'})
        self.assertEqual(caught.exception.status,403)


if __name__ == '__main__':unittest.main()
