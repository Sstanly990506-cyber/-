"""Customer-group webhook, durable staff task, and reopening integration."""
import base64
import hashlib
import hmac
import json
import tempfile
from threading import Barrier
import unittest
from pathlib import Path
from unittest.mock import patch

from api import line_bot, records, service, storage


class CustomerWebhookIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for obj, name, value in [
            (storage, 'DATABASE_URL', ''), (storage, 'DATA_DIR', Path(tmp.name)),
            (storage, 'ensure_storage', lambda: None), (records, 'RECORDS_PATH', Path(tmp.name) / 'records.json'),
            (records, 'RECORD_STORAGE_READY', True),
        ]:
            p = patch.object(obj, name, value); p.start(); self.addCleanup(p.stop)
        env = patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'fixture-secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'fixture-token', 'LINE_ALLOWED_USER_IDS': ''})
        env.start(); self.addCleanup(env.stop)
        self.posts = []
        p = patch.object(line_bot, '_line_api_post', side_effect=self._post)
        p.start(); self.addCleanup(p.stop)
        records.upsert_record('lineDestinations', 'G1', {'id':'G1','destinationId':'G1','type':'group','active':True,'accessMode':'customer','customerName':'測試-公司'})
        records.upsert_record('orders', 'own', {'id':'own','orderNumber':'WO-1','itemName':'自己品名','billingCustomer':'測試-公司','status':'未完成','createdAt':'2026-11-15T01:00:00Z','orderDate':'2026-12-25'})
        records.upsert_record('orders', 'other', {'id':'other','orderNumber':'WO-2','itemName':'其他公司機密','billingCustomer':'測試公司','status':'未完成','createdAt':'2026-11-15T02:00:00Z'})

    def _post(self, url, data):
        self.posts.append(data)
        return {'status': 200, 'sentMessages': [{'id': str(len(self.posts))}]}

    def send(self, text, event_id, group='G1', quote=None, mentions=None):
        payload = {'events':[{'type':'message','webhookEventId':event_id,'replyToken':'test-reply',
                    'source':{'type':'group','groupId':group,'userId':'U1'},
                    'message':{'type':'text','text':text}}]}
        if mentions:
            payload['events'][0]['message']['mention'] = {'mentionees': mentions}
        if quote:
            payload['events'][0]['message']['quotedMessageId'] = quote
        body = json.dumps(payload, ensure_ascii=False).encode()
        sig = base64.b64encode(hmac.new(b'fixture-secret', body, hashlib.sha256).digest()).decode()
        line_bot.handle_line_webhook(body, sig)

    def test_redelivery_replies_once_and_failed_attempt_can_retry(self):
        self.send('@三青 我的工單好了嗎？', 'repeat')
        self.send('@三青 我的工單好了嗎？', 'repeat')
        self.assertEqual(len(self.posts), 1)
        with patch.object(line_bot, '_handle_event', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.send('@三青 我的工單好了嗎？', 'retry')
        self.send('@三青 我的工單好了嗎？', 'retry')
        self.assertEqual(len(self.posts), 2)

    def test_group_query_and_task_lifecycle_without_external_line_requests(self):
        self.send('我的工單好了嗎？', 'no-mention')
        self.assertEqual(self.posts, [])
        self.send('@三青 我的工單好了嗎？', 'list')
        msg = self.posts[-1]['messages'][0]
        self.assertIn('WO-1', msg['text']); self.assertIn('自己品名', msg['text'])
        self.assertNotIn('WO-2', msg['text']); self.assertNotIn('2026-12-25', msg['text'])
        self.assertTrue(all(a['action']['text'].startswith('@三青 ') for a in msg['quickReply']['items']))
        self.send('@三青 請問 WO-2 工單進度如何？', 'missing-1')
        self.assertIn('查不到', self.posts[-1]['messages'][0]['text'])
        self.send('@三青 請問 WO-2 工單進度如何？', 'missing-1')
        self.send('@三青 請問 WO-2 工單進度如何？', 'missing-2')
        tasks = records.all_records('events'); self.assertEqual(len(tasks), 1); self.assertEqual(tasks[0]['count'], 2)
        task = tasks[0]; version = task.pop('_updatedAt'); task.update(taskStatus='done', resolvedAt='2026-11-15T03:00:00Z', resolvedBy='員工')
        records.write_record_batch([('events', task['id'], task)], expected_versions={('events', task['id']):version})
        self.send('@三青 請問 WO-2 工單進度如何？', 'missing-3')
        task = records.get_record('events', task['id']); self.assertEqual(task['taskStatus'], 'pending')
        self.assertEqual(task['count'], 1); self.assertEqual(task['historyCount'], 1)
        self.assertEqual(records.list_records('lineTaskHistory', task_id=task['id'])['items'][0]['count'], 2)
        self.send('@三青 我的工單好了嗎？', 'new-group', group='G2')
        self.assertIn('尚未綁定', self.posts[-1]['messages'][0]['text'])
        self.assertEqual(records.get_record('lineDestinations', 'G2')['customerName'], '')
        self.assertEqual(len(records.all_records('events')), 2)

    def test_emoji_mention_and_price_word_in_item_only_return_own_status(self):
        for rid, customer in [('own-tag', '測試-公司'), ('other-tag', '測試公司')]:
            records.upsert_record('orders', rid, {
                'orderNumber': rid, 'itemName': '價格標籤', 'billingCustomer': customer,
                'status': '已完成', 'totalPrice': 9827,
            })
        text = '  😀 @官方帳號 價格標籤的工單好了嗎？'
        self.send(text, 'emoji-mention', mentions=[{'index': 5, 'length': 5, 'isSelf': True}])
        message = self.posts[-1]['messages'][0]['text']
        self.assertIn('own-tag（價格標籤） 目前狀態是「已完成」', message)
        self.assertNotIn('9827', message)
        self.assertNotIn('other-tag', message)
        self.send('@三青 請問這張工單的價格多少？', 'actual-price-query')
        self.assertIn('只能查看貴公司的工單編號、品名與狀態', self.posts[-1]['messages'][0]['text'])

    def test_mention_targets_exact_occurrence_and_rejects_split_surrogate(self):
        text = '😀 @同名 @同名 請查工單'
        mention = {'index': 7, 'length': 3, 'isSelf': True}
        self.assertEqual(line_bot._shared_chat_query(text, {'mention': {'mentionees': [mention]}}),
                         '😀 @同名   請查工單')
        self.send(text, 'invalid-boundary', mentions=[{'index': 1, 'length': 3, 'isSelf': True}])
        self.assertEqual(self.posts, [])

    def test_namesake_mention_never_replies_when_line_identifies_another_user(self):
        text = '😀 @三青 查工單'
        mention = {'index': 3, 'length': 3, 'userId': 'Uother'}
        with patch.dict('os.environ', {'LINE_BOT_USER_ID': 'Ubot'}):
            self.send(text, 'other-user', mentions=[mention])
            self.assertEqual(self.posts, [])
            self.send(text, 'actual-bot', mentions=[{**mention, 'userId': 'Ubot'}])
        self.assertEqual(len(self.posts), 1)

    def test_one_webhook_processes_separate_chats_in_parallel_without_reordering_a_chat(self):
        barrier = Barrier(2, timeout=3)
        seen = []
        def handle(event):
            if event['id'] in ('one', 'other'):
                barrier.wait()
            seen.append(event['id'])
        events = [{'id': event_id, 'source': {'groupId': group}}
                  for event_id, group in [('one', 'G1'), ('two', 'G1'), ('other', 'G2')]]
        body = json.dumps({'events': events}).encode()
        sig = base64.b64encode(hmac.new(b'fixture-secret', body, hashlib.sha256).digest()).decode()
        with patch.object(line_bot, '_handle_event', side_effect=handle):
            result = line_bot.handle_line_webhook(body, sig)
        self.assertEqual(result['handled'], 3)
        self.assertLess(seen.index('one'), seen.index('two'))

    def test_product_query_and_numbered_quote_use_the_current_status_and_exact_group(self):
        records.upsert_record('orders', 'corn-old', {
            'id': 'corn-old', 'orderNumber': 'CORN-100', 'itemName': '玉米貼紙',
            'billingCustomer': '測試-公司', 'status': '未完成', 'createdAt': '2026-11-15T00:00:00Z',
        })
        records.upsert_record('orders', 'corn-new', {
            'id': 'corn-new', 'orderNumber': 'CORN-101', 'itemName': '10045玉米盒',
            'billingCustomer': '測試-公司', 'status': '已完成', 'createdAt': '2026-11-16T00:00:00Z',
        })
        records.upsert_record('orders', 'secret', {
            'id': 'secret', 'orderNumber': 'CORN-SECRET', 'itemName': '玉米貼紙',
            'billingCustomer': '測試公司', 'status': '已完成',
        })
        self.send('@三青 品名 10045玉米盒好了嗎？', 'unique')
        self.assertIn('CORN-101（10045玉米盒） 目前狀態是「已完成」', self.posts[-1]['messages'][0]['text'])

        self.send('@三青 上次那個玉米的工單好了嗎？', 'choices')
        message = self.posts[-1]['messages'][0]['text']
        self.assertIn('1. CORN-101', message)
        self.assertIn('2. CORN-100', message)
        self.assertNotIn('CORN-SECRET', message)
        records.upsert_record('lineDestinations', 'G2', {
            'destinationId': 'G2', 'type': 'group', 'accessMode': 'customer', 'customerName': '測試-公司',
        })
        self.send('第二張', 'no-quote')
        self.send('第二張', 'wrong-group', group='G2', quote='2')
        self.send('第二張', 'unknown-quote', quote='123')
        self.assertEqual(len(self.posts), 2)

        records.upsert_record('orders', 'corn-old', {
            **records.get_record('orders', 'corn-old'), 'status': '已送出',
        })
        self.send('第二張', 'valid-quote', quote='2')
        self.assertIn('CORN-100（玉米貼紙） 目前狀態是「已送出」', self.posts[-1]['messages'][0]['text'])

        self.send('第９張', 'out-of-range', quote='2')
        self.assertIn('共有 2 張', self.posts[-1]['messages'][0]['text'])
        with patch('api.line_order_choices.time.time', return_value=line_bot.time.time() + 86401):
            self.send('第二張', 'expired', quote='2')
        self.assertEqual(len(self.posts), 4)

        records.upsert_record('orders', 'corn-old', {
            **records.get_record('orders', 'corn-old'), 'billingCustomer': '測試公司',
        })
        self.send('@三青 那上一張呢？', 'relative', quote='3')
        self.assertIn('CORN-101', self.posts[-1]['messages'][0]['text'])
        self.send('第二張', 'order-moved', quote='2')
        self.assertNotIn('CORN-100', self.posts[-1]['messages'][0]['text'])
        self.assertIn('重新查詢', self.posts[-1]['messages'][0]['text'])

        records.upsert_record('lineDestinations', 'G1', {
            'destinationId': 'G1', 'type': 'group', 'accessMode': 'customer', 'customerName': '測試公司',
        })
        self.send('第二張', 'group-rebound', quote='2')
        self.assertEqual(len(self.posts), 6)
        self.assertEqual(records.all_records('events'), [])

    def test_customer_product_miss_loads_chat_and_order_rows_once(self):
        with (
            patch.object(line_bot, 'load_line_destination', wraps=records.load_line_destination) as destination,
            patch.object(line_bot, 'load_line_customer_orders', wraps=records.load_line_customer_orders) as orders,
            patch.object(line_bot, 'list_records', side_effect=AssertionError('legacy scan')),
        ):
            self.send('@三青 不存在品名的工單好了嗎？', 'unknown-item')
            self.assertIn('WO-1', self.posts[-1]['messages'][0]['text'])
            destination.assert_called_once_with('G1')
            orders.assert_called_once_with('測試-公司', '')

    def test_all_groups_are_visible_and_an_older_group_can_be_bound(self):
        for index in range(105):
            group = f'G{index + 1000}'
            records.upsert_record('lineDestinations', group, {'id':group, 'destinationId':group, 'type':'group', 'active':True})
        status = line_bot.line_status_payload()
        self.assertEqual(status['destinationCount'], 106)
        self.assertEqual(len(status['destinations']), 106)
        with patch.object(service, 'verify_session_token', return_value={'role':'admin'}):
            service.configure_line_destination_payload('token', {'id':'G1', 'expectedVersion':records.get_record('lineDestinations','G1')['_updatedAt'], 'accessMode':'customer', 'customerName':'重新指定公司'})
        self.assertEqual(records.get_record('lineDestinations', 'G1')['customerName'], '重新指定公司')

    def test_stale_line_binding_does_not_replace_a_new_owner(self):
        version = line_bot.line_status_payload()['destinations'][0]['version']
        body = {'id': 'G1', 'expectedVersion': version, 'accessMode': 'customer'}
        with patch.object(service, 'verify_session_token', return_value={'role':'admin'}):
            service.configure_line_destination_payload('token', {**body, 'customerName': '甲公司'})
            with self.assertRaises(service.ApiError) as raised:
                service.configure_line_destination_payload('token', {**body, 'customerName': '乙公司'})
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(records.get_record('lineDestinations', 'G1')['customerName'], '甲公司')

    def test_id_binding_survives_rename_and_quoted_choices_cannot_cross_customers(self):
        from api.migrate import migrate_customer_links
        records.upsert_record('customers', 'owner', {'name': '測試-公司'})
        records.upsert_record('customers', 'other-owner', {'name': '測試公司'})
        preview = migrate_customer_links()
        self.assertEqual(preview['recordsWithMatches'], 3)
        self.assertNotIn('customerId', records.get_record('lineDestinations', 'G1'))
        migrate_customer_links(True)
        self.assertEqual(migrate_customer_links(True)['recordsWithMatches'], 0)
        self.send('@三青 我的工單好了嗎？', 'before-rename')
        records.upsert_record('customers', 'owner', {'name': '改名後的公司'})
        self.send('第一張', 'quote-rename', quote='1')
        self.assertIn('WO-1', self.posts[-1]['messages'][0]['text'])
        self.send('@三青 我的工單好了嗎？', 'after-rename')
        text = self.posts[-1]['messages'][0]['text']
        self.assertIn('改名後的公司', text)
        self.assertIn('WO-1', text)
        self.assertNotIn('WO-2', text)
        destination = records.get_record('lineDestinations', 'G1')
        with patch.object(service, 'verify_session_token', return_value={'role': 'admin'}):
            service.configure_line_destination_payload('token', {
                'id': 'G1', 'expectedVersion': destination['_updatedAt'],
                'accessMode': 'customer', 'customerId': 'other-owner',
            })
        self.send('第一張', 'quote-reassigned', quote='1')
        self.assertEqual(len(self.posts), 3)
        self.send('@三青 請問 WO-1 工單好了嗎？', 'other-scope')
        self.assertIn('查不到', self.posts[-1]['messages'][0]['text'])
        self.assertNotIn('自己品名', self.posts[-1]['messages'][0]['text'])

    def test_bound_customer_disabled_or_deleted_cannot_use_old_name_or_quote(self):
        records.upsert_record('customers','fixture-owner',{'name':'測試-公司','active':True})
        group = records.get_record('lineDestinations','G1')
        records.upsert_record('lineDestinations','G1',{**group,'customerId':'fixture-owner'})
        order = records.get_record('orders','own')
        records.upsert_record('orders','own',{**order,'billingCustomerId':'fixture-owner'})
        self.send('@三青 我的工單好了嗎？','bound')
        self.assertIn('WO-1',self.posts[-1]['messages'][0]['text'])
        self.assertNotIn('WO-2',self.posts[-1]['messages'][0]['text'])
        records.upsert_record('customers','fixture-owner',{'name':'測試-公司','active':False})
        for action in ('disabled','deleted'):
            if action == 'deleted':
                records.delete_record('customers','fixture-owner')
            count = len(self.posts)
            self.send('第一張',action+'-quote',quote='1')
            self.assertEqual(len(self.posts),count)
            self.send('@三青 我的工單好了嗎？',action+'-query')
            self.assertGreater(len(self.posts),count)
            text = self.posts[-1]['messages'][0]['text']
            self.assertNotIn('WO-1',text)
            self.assertNotIn('WO-2',text)
            self.assertNotIn('自己品名',text)

    def test_pending_internal_push_cannot_retry_into_reclassified_customer_group(self):
        import uuid
        internal = {'destinationId':'fixture-internal','type':'group','active':True,'accessMode':'internal'}
        records.upsert_record('lineDestinations','fixture-internal',internal)
        key = uuid.uuid4()
        with patch.object(line_bot,'_line_api_post',side_effect=line_bot.LineBotError('fixture offline')) as provider:
            first = line_bot.send_line_message('fixture reminder',key,owner='fixture-operator')
            self.assertEqual([row['id'] for row in first['failed']],['fixture-internal'])
            self.assertEqual(provider.call_count,1)
        records.upsert_record('lineDestinations','fixture-internal',{**internal,
            'accessMode':'customer','customerName':'測試-公司'})
        with patch.object(line_bot,'_line_api_post') as provider:
            retry = line_bot.send_line_message('fixture reminder',key,['fixture-internal'],owner='fixture-operator')
            provider.assert_not_called()
        self.assertEqual(retry['sent'],0)
        self.assertEqual(retry['unavailable'],['fixture-internal'])

    def test_item_number_and_estimated_completion_question_get_status(self):
        records.upsert_record('orders', 'numeric-item', {
            'billingCustomer': '測試-公司', 'orderNumber': '26A05P0127', 'itemName': '102602', 'status': '未完成',
        })
        for index, message in enumerate(('102602', '品名 102602', '請問 26A05P0127 預計什麼時候會完成？')):
            self.send('@三青 ' + message, f'item-{index}')
            self.assertIn('26A05P0127', self.posts[-1]['messages'][0]['text'])
            self.assertIn('未完成', self.posts[-1]['messages'][0]['text'])
        self.assertEqual(records.all_records('events'), [])

    def test_conflicting_group_binding_is_rejected(self):
        with patch.object(service, 'verify_session_token', return_value={'role':'admin'}), \
                patch.object(service, 'write_record_batch', side_effect=records.RecordConflict('conflict')):
            with self.assertRaises(service.ApiError) as raised:
                service.configure_line_destination_payload('token', {'id':'G1', 'accessMode':'customer', 'customerName':'另一家公司'})
        self.assertEqual(raised.exception.status, 409)
        self.assertEqual(records.get_record('lineDestinations', 'G1')['customerName'], '測試-公司')
