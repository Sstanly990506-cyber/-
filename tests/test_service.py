import base64
import hashlib
import hmac
import json
import unittest
from contextlib import contextmanager
from datetime import date
from unittest.mock import patch

from api.line_bot import handle_line_webhook
from api.service import ApiError, _customer_names_for_ai, _fill_recognized_customer_address, backup_payload, capacity_payload, changes_payload, clear_test_data_payload, configure_line_destination_payload, delete_entity_payload, execute_trip_payload, get_state_payload, health_payload, import_customers_payload, list_entity_payload, optimize_trip_payload, pricing_quote_payload, recognize_order_payload, recognize_order_status_payload, report_order_correction_payload, restore_backup_payload, update_state_payload, upsert_entity_payload, user_action_payload
from api.storage import create_session_token, verify_session_token


@contextmanager
def patch_line_reads(list_records):
    def destination(destination_id):
        return next((row for row in list_records('lineDestinations')['items']
                     if (row.get('destinationId') or row.get('id')) == destination_id), None)

    def customer_orders(customer, order_number=''):
        return list_records('orders', query=order_number or customer)['items']

    with (
        patch('api.line_bot.list_records', side_effect=list_records),
        patch('api.line_bot.snapshot_entities', side_effect=lambda entities: {entity: list_records(entity)['items'] for entity in entities}),
        patch('api.line_bot.load_line_destination', side_effect=destination),
        patch('api.line_bot.load_line_customer_orders', side_effect=customer_orders),
    ):
        yield


class ServiceTests(unittest.TestCase):
    def test_health_hides_environment_by_default(self):
        with patch('api.service.ensure_storage'), patch('api.service.get_storage_mode', return_value='local-json'):
            self.assertEqual(health_payload(), {'ok': True, 'database': 'local-json'})

    def test_line_webhook_verifies_signature_and_replies(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'user', 'userId': 'U1234567890'},
                'message': {'type': 'text', 'text': '綁定'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')
        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch('api.line_bot.load_line_destination', return_value=None), patch('api.line_bot.write_record_batch') as upsert, patch('api.line_bot._line_api_post') as line_post:
            result = handle_line_webhook(body, signature)
        self.assertEqual(result['handled'], 1)
        self.assertEqual(upsert.call_args.args[0][0][0], 'lineDestinations')
        self.assertEqual(upsert.call_args.args[0][0][1], 'U1234567890')
        self.assertEqual(upsert.call_args.args[0][0][2]['accessMode'], 'customer')
        self.assertEqual(line_post.call_args.args[0], 'https://api.line.me/v2/bot/message/reply')
        message = line_post.call_args.args[1]['messages'][0]
        self.assertIn('quickReply', message)
        self.assertIn('未完成工單', [item['action']['label'] for item in message['quickReply']['items']])
        self.assertIn('預設鎖定為客戶查詢', message['text'])

    def test_line_query_requires_bound_destination(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'user', 'userId': 'U1234567890'},
                'message': {'type': 'text', 'text': '工單 WO-1'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')
        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch('api.line_bot.load_line_destination', return_value=None), patch('api.line_bot.write_record_batch') as upsert, patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        upsert.assert_not_called()
        self.assertIn('請先輸入', line_post.call_args.args[1]['messages'][0]['text'])

    def test_line_query_returns_order_result_for_bound_destination(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'user', 'userId': 'U1234567890'},
                'message': {'type': 'text', 'text': '工單 WO-1'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'U1234567890', 'destinationId': 'U1234567890', 'type': 'user', 'active': True, 'accessMode': 'internal'}]}
            if entity == 'orders':
                return {'items': [{'id': 'o1', 'orderNumber': 'WO-1', 'orderDate': '2026-07-07', 'billingCustomer': '三青', 'status': '未完成', 'totalPrice': 1200}]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        reply_text = line_post.call_args.args[1]['messages'][0]['text']
        self.assertIn('【工單查詢】', reply_text)
        self.assertIn('WO-1', reply_text)
        self.assertIn('三青', reply_text)
        labels = [item['action']['label'] for item in line_post.call_args.args[1]['messages'][0]['quickReply']['items']]
        self.assertIn('查客戶', labels)

    def test_line_group_chat_ignores_plain_conversation(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'group', 'groupId': 'G1234567890'},
                'message': {'type': 'text', 'text': '媽媽'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')
        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        line_post.assert_not_called()

    def test_line_group_chat_ignores_unmentioned_commands(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'group', 'groupId': 'G1234567890'},
                'message': {'type': 'text', 'text': '未完成工單'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')
        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        line_post.assert_not_called()

    def test_line_group_chat_replies_when_addressed(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'group', 'groupId': 'G1234567890'},
                'message': {'type': 'text', 'text': '@三青 客戶 媽媽'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'G1234567890', 'destinationId': 'G1234567890', 'type': 'group', 'active': True, 'accessMode': 'internal'}]}
            if entity == 'customers':
                return {'items': [{'id': 'c1', 'name': '媽媽公司', 'role': '上游', 'taxId': '12345678', 'phone': '2222-3333', 'address': '台北市'}]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        reply_text = line_post.call_args.args[1]['messages'][0]['text']
        self.assertIn('【客戶/廠商查詢】', reply_text)
        self.assertIn('媽媽公司', reply_text)
        message = line_post.call_args.args[1]['messages'][0]
        self.assertIn('quickReply', message)
        self.assertIn('未完成工單', [item['action']['label'] for item in message['quickReply']['items']])
        self.assertTrue(all(item['action']['text'].startswith('@三青 ') for item in message['quickReply']['items']))

    def test_line_group_chat_replies_for_other_members_when_addressed(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'group', 'groupId': 'G1234567890', 'userId': 'UOTHER'},
                'message': {'type': 'text', 'text': '@三青 客戶 媽媽'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'G1234567890', 'destinationId': 'G1234567890', 'type': 'group', 'active': True, 'accessMode': 'internal'}]}
            if entity == 'customers':
                return {'items': [{'id': 'c1', 'name': '媽媽公司', 'role': '上游'}]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        self.assertIn('媽媽公司', line_post.call_args.args[1]['messages'][0]['text'])

    def test_line_group_chat_ignores_unlisted_member_when_allowlist_is_set(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'group', 'groupId': 'G1234567890', 'userId': 'UOTHER'},
                'message': {'type': 'text', 'text': '@銝? 摰Ｘ 慦賢直'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        with patch.dict('os.environ', {
            'LINE_CHANNEL_SECRET': 'secret',
            'LINE_CHANNEL_ACCESS_TOKEN': 'token',
            'LINE_ALLOWED_USER_IDS': 'UADMIN',
        }), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        line_post.assert_not_called()

    def test_line_allowlist_helper_parses_config(self):
        from api import line_bot
        with patch.dict('os.environ', {'LINE_ALLOWED_USER_IDS': 'UADMIN,UOTHER'}):
            self.assertTrue(line_bot._is_line_user_allowed({'userId': 'UOTHER'}))
            self.assertFalse(line_bot._is_line_user_allowed({'userId': 'UUNKNOWN'}))

    def test_line_group_chat_replies_to_line_mention_metadata(self):
        mention_text = '@官方帳號 客戶 媽媽'
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'group', 'groupId': 'G1234567890', 'userId': 'UOTHER'},
                'message': {
                    'type': 'text',
                    'text': mention_text,
                    'mention': {'mentionees': [{'index': 0, 'length': len('@官方帳號'), 'isSelf': True}]},
                },
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'G1234567890', 'destinationId': 'G1234567890', 'type': 'group', 'active': True, 'accessMode': 'internal'}]}
            if entity == 'customers':
                return {'items': [{'id': 'c1', 'name': '媽媽公司', 'role': '上游'}]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        reply_text = line_post.call_args.args[1]['messages'][0]['text']
        self.assertIn('【客戶/廠商查詢】', reply_text)
        self.assertIn('媽媽公司', reply_text)

    def test_line_customer_group_buttons_only_show_own_safe_order_fields(self):
        payload = {
            'events': [{
                'type': 'message', 'replyToken': 'reply-token',
                'source': {'type': 'group', 'groupId': 'GCUSTOMER', 'userId': 'UCUSTOMER'},
                'message': {'type': 'text', 'text': '@三青 工單排程'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'GCUSTOMER', 'destinationId': 'GCUSTOMER', 'type': 'group', 'active': True, 'accessMode': 'customer', 'customerName': '富盛印刷'}]}
            if entity == 'orders':
                return {'items': [
                    {'orderNumber': 'WO-FS', 'orderDate': '2026-07-20', 'billingCustomer': '富盛印刷', 'upstream': '秘密廠商', 'address': '秘密地址', 'totalPrice': 9999, 'status': '未完成'},
                    {'orderNumber': 'WO-OTHER', 'orderDate': '2026-07-21', 'billingCustomer': '其他客戶', 'totalPrice': 8888, 'status': '未完成'},
                ]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        message = line_post.call_args.args[1]['messages'][0]
        self.assertIn('WO-FS', message['text'])
        self.assertNotIn('WO-OTHER', message['text'])
        self.assertNotIn('9999', message['text'])
        self.assertNotIn('秘密廠商', message['text'])
        self.assertNotIn('秘密地址', message['text'])
        labels = [item['action']['label'] for item in message['quickReply']['items']]
        self.assertEqual(labels, ['WO-FS', '未完成工單', '已完成工單', '已送出工單'])

    def test_line_customer_group_shows_buttons_when_message_is_only_mention(self):
        payload = {
            'events': [{
                'type': 'message', 'replyToken': 'reply-token',
                'source': {'type': 'group', 'groupId': 'GCUSTOMER', 'userId': 'UCUSTOMER'},
                'message': {'type': 'text', 'text': '@三青'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'GCUSTOMER', 'destinationId': 'GCUSTOMER', 'type': 'group', 'active': True, 'accessMode': 'customer', 'customerName': '富盛印刷'}]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        message = line_post.call_args.args[1]['messages'][0]
        self.assertIn('【富盛印刷查詢窗口】', message['text'])
        self.assertIn('quickReply', message)
        self.assertTrue(all(item['action']['text'].startswith('@三青 ') for item in message['quickReply']['items']))

    def test_line_customer_group_blocks_finance_and_cross_module_queries(self):
        from api import line_bot
        destination = {'type': 'group', 'accessMode': 'customer', 'customerName': '富盛印刷'}
        with patch('api.line_bot._interpret_query_with_ai') as ai_query:
            reply = line_bot._build_reply_text('應收欠款多少', 'GCUSTOMER', 'group', destination)
        self.assertIn('只能查看貴公司的工單編號、品名與狀態', reply)
        ai_query.assert_not_called()

    def test_internal_push_notifications_are_never_sent_to_customer_groups(self):
        from api import line_bot
        destinations = [
            {'id': 'GINTERNAL', 'destinationId': 'GINTERNAL', 'type': 'group', 'active': True, 'accessMode': 'internal'},
            {'id': 'GCUSTOMER', 'destinationId': 'GCUSTOMER', 'type': 'group', 'active': True, 'accessMode': 'customer', 'customerName': '富盛印刷'},
        ]
        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch('api.line_bot._active_destinations', return_value=destinations), patch('api.line_bot._line_api_post') as line_post:
            result = line_bot.send_line_message('內部財務提醒')
        self.assertEqual(result['sent'], 1)
        self.assertEqual(line_post.call_args.args[1]['to'], 'GINTERNAL')

    def test_line_unassigned_customer_group_is_locked(self):
        from api import line_bot
        destination = {'type': 'group', 'accessMode': 'customer', 'customerName': ''}
        reply = line_bot._build_reply_text('工單排程', 'GCUSTOMER', 'group', destination)
        self.assertIn('尚未指定客戶', reply)

    def test_line_smart_query_understands_receivable_question(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'user', 'userId': 'U1234567890'},
                'message': {'type': 'text', 'text': '佳德欠多少'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'U1234567890', 'destinationId': 'U1234567890', 'type': 'user', 'active': True, 'accessMode': 'internal'}]}
            if entity == 'receivables':
                return {'items': [{'id': 'r1', 'customer': '佳德印刷有限公司', 'orderNumber': 'WO-2', 'amount': 3000, 'received': 1000}]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        reply_text = line_post.call_args.args[1]['messages'][0]['text']
        self.assertIn('【應收未收】', reply_text)
        self.assertIn('NT$ 2,000', reply_text)

    def test_line_smart_query_understands_bare_order_number(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'user', 'userId': 'U1234567890'},
                'message': {'type': 'text', 'text': '115060162好了嗎'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'U1234567890', 'destinationId': 'U1234567890', 'type': 'user', 'active': True, 'accessMode': 'internal'}]}
            if entity == 'orders':
                return {'items': [{'id': 'o1', 'orderNumber': '115060162', 'billingCustomer': '三青', 'status': '未完成'}]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        reply_text = line_post.call_args.args[1]['messages'][0]['text']
        self.assertIn('【工單查詢】', reply_text)
        self.assertIn('115060162', reply_text)

    def test_line_query_understands_delivery_question(self):
        payload = {
            'events': [{
                'type': 'message',
                'replyToken': 'reply-token',
                'source': {'type': 'user', 'userId': 'U1234567890'},
                'message': {'type': 'text', 'text': '有哪些要送'},
            }]
        }
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        signature = base64.b64encode(hmac.new(b'secret', body, hashlib.sha256).digest()).decode('ascii')

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'lineDestinations':
                return {'items': [{'id': 'U1234567890', 'destinationId': 'U1234567890', 'type': 'user', 'active': True, 'accessMode': 'internal'}]}
            if entity == 'orders':
                return {'items': [
                    {'id': 'o1', 'orderNumber': 'WO-SEND', 'orderDate': '2026-07-14', 'billingCustomer': '富盛', 'downstream': '成峰', 'address': '新北市測試路1號', 'status': '未完成'},
                    {'id': 'o2', 'orderNumber': 'WO-SENT', 'orderDate': '2026-07-14', 'billingCustomer': '富盛', 'downstream': '成峰', 'address': '新北市測試路2號', 'status': '已送出'},
                    {'id': 'o3', 'orderNumber': 'WO-DONE', 'orderDate': '2026-07-13', 'billingCustomer': '富盛', 'downstream': '成峰', 'address': '新北市測試路3號', 'status': '已完成'},
                ]}
            return {'items': []}

        with patch.dict('os.environ', {'LINE_CHANNEL_SECRET': 'secret', 'LINE_CHANNEL_ACCESS_TOKEN': 'token'}), patch_line_reads(fake_list_records), patch('api.line_bot._line_api_post') as line_post:
            handle_line_webhook(body, signature)
        reply_text = line_post.call_args.args[1]['messages'][0]['text']
        self.assertIn('【待送工單】', reply_text)
        self.assertIn('WO-SEND', reply_text)
        self.assertIn('送往：成峰', reply_text)
        self.assertNotIn('WO-SENT', reply_text)
        self.assertNotIn('WO-DONE', reply_text)

    def test_line_query_filters_tomorrow_delivery_orders(self):
        from api import line_bot

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'orders':
                return {'items': [
                    {'id': 'o1', 'orderNumber': 'TODAY', 'orderDate': '2026-07-15', 'billingCustomer': '富盛', 'status': '未完成'},
                    {'id': 'o2', 'orderNumber': 'TOMORROW', 'orderDate': '2026-07-16', 'billingCustomer': '富盛', 'status': '未完成'},
                ]}
            return {'items': []}

        with patch('api.line_bot.list_records', side_effect=fake_list_records), patch('api.line_bot._today_taipei', return_value=date(2026, 7, 15)):
            reply_text = line_bot._build_query_reply('明天有哪些要送')
        self.assertIn('【明天待送工單】', reply_text)
        self.assertIn('TOMORROW', reply_text)
        self.assertNotIn('TODAY /', reply_text)

    def test_line_query_treats_sent_as_status_instead_of_pending_delivery(self):
        from api import line_bot

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'orders':
                return {'items': [
                    {'id': 'o1', 'orderNumber': 'WO-PENDING', 'billingCustomer': '富盛', 'status': '未完成'},
                    {'id': 'o2', 'orderNumber': 'WO-SENT', 'billingCustomer': '富盛', 'status': '已送出'},
                ]}
            return {'items': []}

        with patch('api.line_bot.list_records', side_effect=fake_list_records):
            reply_text = line_bot._build_query_reply('富盛有哪些已送出工單')
        self.assertIn('【已送出工單】', reply_text)
        self.assertIn('WO-SENT', reply_text)
        self.assertNotIn('WO-PENDING', reply_text)

    def test_line_query_extracts_customer_from_natural_pending_question(self):
        from api import line_bot

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'orders':
                return {'items': [
                    {'id': 'o1', 'orderNumber': 'WO-FS', 'billingCustomer': '富盛印刷', 'status': '未完成'},
                    {'id': 'o2', 'orderNumber': 'WO-OTHER', 'billingCustomer': '佳德印刷', 'status': '未完成'},
                ]}
            return {'items': []}

        with patch('api.line_bot.list_records', side_effect=fake_list_records):
            reply_text = line_bot._build_query_reply('幫我查富盛有哪些未完成工單')
        self.assertIn('WO-FS', reply_text)
        self.assertNotIn('WO-OTHER', reply_text)

    def test_line_pending_query_excludes_sent_orders(self):
        from api import line_bot

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'orders':
                return {'items': [
                    {'id': 'o1', 'orderNumber': 'WO-PENDING', 'status': '未完成'},
                    {'id': 'o2', 'orderNumber': 'WO-SENT', 'status': '已送出'},
                    {'id': 'o3', 'orderNumber': 'WO-DONE', 'status': '已完成'},
                ]}
            return {'items': []}

        with patch('api.line_bot.list_records', side_effect=fake_list_records):
            reply_text = line_bot._build_query_reply('未完成工單')
        self.assertIn('WO-PENDING', reply_text)
        self.assertNotIn('WO-SENT', reply_text)
        self.assertNotIn('WO-DONE', reply_text)

    def test_line_ai_fallback_turns_vague_language_into_database_query(self):
        from api import line_bot

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'orders':
                return {'items': [
                    {'id': 'o1', 'orderNumber': 'WO-FS', 'billingCustomer': '富盛印刷', 'downstream': '成峰', 'status': '未完成'},
                    {'id': 'o2', 'orderNumber': 'WO-OTHER', 'billingCustomer': '佳德印刷', 'status': '未完成'},
                ]}
            return {'items': []}

        plan = {'intent': 'delivery', 'keyword': '富盛', 'dateScope': '', 'status': ''}
        with patch('api.line_bot._interpret_query_with_ai', return_value=plan), patch('api.line_bot.list_records', side_effect=fake_list_records):
            reply_text = line_bot._build_query_reply('富盛那批東西現在怎麼樣了')
        self.assertIn('【待送工單】', reply_text)
        self.assertIn('WO-FS', reply_text)
        self.assertNotIn('WO-OTHER', reply_text)

    def test_line_ai_fallback_is_disabled_without_server_key(self):
        from api import line_bot
        with patch.dict('os.environ', {'OPENAI_API_KEY': ''}):
            self.assertIsNone(line_bot._interpret_query_with_ai('幫我看看那批東西'))

    def test_line_complex_question_routes_to_grounded_multi_module_answer(self):
        from api import line_bot
        plan = {
            'intent': 'general', 'keyword': '', 'dateScope': '', 'status': '未完成',
            'entities': ['orders', 'receivables'],
        }
        with patch('api.line_bot._interpret_query_with_ai', return_value=plan), patch('api.line_bot._reply_grounded_website_question', return_value='富盛同時有未完成工單與未收款。') as grounded:
            reply_text = line_bot._build_query_reply('哪個客戶欠最多而且還有未完成工單？')
        self.assertEqual(reply_text, '富盛同時有未完成工單與未收款。')
        grounded.assert_called_once_with('哪個客戶欠最多而且還有未完成工單？', plan)

    def test_line_context_reads_multiple_modules_and_filters_sensitive_settings(self):
        from api import line_bot

        def fake_list_records(entity, page=1, page_size=100, query=''):
            if entity == 'orders':
                return {'total': 1, 'items': [{'id': 'ord', 'orderNumber': 'WO-1', 'billingCustomer': '富盛', 'status': '未完成', 'password': 'hidden'}]}
            if entity == 'receivables':
                return {'total': 1, 'items': [{'id': 'receipt', 'customer': '富盛', 'orderNumber': 'WO-1', 'amount': 3000, 'received': 1000}]}
            return {'total': 0, 'items': []}

        state = {
            'settings': {'pricing': {'divisor': 4680}, 'financePassword': 'hidden', 'nested': {'apiKey': 'hidden'}},
            'glossOptions': ['PVA光'],
        }
        with patch_line_reads(fake_list_records), patch('api.line_bot.read_state', return_value=state):
            context = line_bot._collect_website_context(['orders', 'receivables', 'settings'])
        serialized = json.dumps(context, ensure_ascii=False)
        self.assertIn('WO-1', serialized)
        self.assertIn('4680', serialized)
        self.assertNotIn('financePassword', serialized)
        self.assertNotIn('apiKey', serialized)
        self.assertNotIn('hidden', serialized)

    def test_line_response_text_accepts_top_level_openai_output(self):
        from api import line_bot
        self.assertEqual(line_bot._response_output_text({'output_text': '網站回答'}), '網站回答')

    def test_line_status_exposes_assistant_version_without_secrets(self):
        from api import line_bot
        with patch('api.line_bot._active_destinations', return_value=[]):
            payload = line_bot.line_status_payload()
        self.assertEqual(payload['assistantVersion'], line_bot.LINE_ASSISTANT_VERSION)
        self.assertNotIn('accessToken', payload)
        self.assertNotIn('channelSecret', payload)

    def test_line_push_retries_only_remaining_group_with_same_provider_key(self):
        import uuid
        from api import line_bot
        routes = [
            {'id': rid, 'destinationId': rid, 'accessMode': 'internal'}
            for rid in ('one', 'two')
        ]
        routes.append({'id': 'customer', 'destinationId': 'customer', 'accessMode': 'customer'})
        key = uuid.uuid4()
        with patch.object(line_bot, 'line_is_configured', return_value=True), \
                patch.object(line_bot, '_active_destinations', return_value=routes), \
                patch.object(line_bot, '_line_api_post', side_effect=[{}, line_bot.LineBotError('offline'), {}]) as post:
            first = line_bot.send_line_message('測試提醒', key)
            self.assertEqual(first['sent'], 1)
            self.assertEqual([item['id'] for item in first['failed']], ['two'])
            second = line_bot.send_line_message('測試提醒', key, ['two'])
        self.assertEqual(second['sent'], 1)
        self.assertEqual([call.args[1]['to'] for call in post.call_args_list], ['one', 'two', 'two'])
        self.assertNotEqual(post.call_args_list[0].kwargs['retry_key'], post.call_args_list[1].kwargs['retry_key'])
        self.assertEqual(post.call_args_list[1].kwargs['retry_key'], post.call_args_list[2].kwargs['retry_key'])

    def test_admin_can_configure_customer_line_destination(self):
        destination = {'id': 'G1', 'destinationId': 'G1', 'type': 'group', 'active': True}
        with patch('api.service.verify_session_token', return_value={'username': 'admin', 'role': 'admin'}), patch('api.service.get_record', return_value={**destination, '_updatedAt': 17}), patch('api.service.write_record_batch', return_value={'ok': True}) as upsert:
            result = configure_line_destination_payload('token', {'id': 'G1', 'expectedVersion':17, 'accessMode': 'customer', 'customerName': '富盛印刷'})
        self.assertTrue(result['ok'])
        self.assertEqual(result['destination']['customerName'], '富盛印刷')
        self.assertEqual(upsert.call_args.args[0][0][2]['accessMode'], 'customer')
        self.assertEqual(upsert.call_args.kwargs['expected_versions'], {('lineDestinations', 'G1'): 17})

    def test_non_admin_cannot_configure_line_destination(self):
        with patch('api.service.verify_session_token', return_value={'username': 'ops', 'role': 'ops'}):
            with self.assertRaises(ApiError) as caught:
                configure_line_destination_payload('token', {'id': 'G1', 'accessMode': 'internal'})
        self.assertEqual(caught.exception.status, 403)

    def test_state_requires_login(self):
        with patch('api.service.verify_session_token', return_value=None):
            with self.assertRaises(ApiError) as caught:
                get_state_payload('bad-token')
        self.assertEqual(caught.exception.status, 401)

    def test_public_registration_is_disabled(self):
        with self.assertRaises(ApiError) as caught:
            user_action_payload('', {'action': 'register'})
        self.assertEqual(caught.exception.status, 403)

    def test_login_returns_session(self):
        account = {'username': 'ops', 'display': 'Ops', 'role': 'ops'}
        bootstrap = {'scalableDataApi': True}
        with patch('api.service.authenticate_user_with_session', return_value=(account, 'token', {'settings': None})), patch('api.service.build_bootstrap_payload', return_value=bootstrap) as build_bootstrap:
            result = user_action_payload('', {'action': 'login', 'username': 'ops', 'password': 'secret'})
        self.assertEqual(result['token'], 'token')
        self.assertEqual(result['account'], account)
        self.assertEqual(result['bootstrap'], bootstrap)
        build_bootstrap.assert_called_once_with(account, include_pages=False, source_state={'settings': None})

    def test_session_verification_revokes_changed_account_permissions(self):
        account = {'username': 'ops', 'display': 'Ops', 'role': 'ops', 'password': 'fixture'}
        with patch('api.storage.read_users', return_value=[account]):
            token = create_session_token(account)
            self.assertEqual(verify_session_token(token)['role'], 'ops')
            account['role'] = 'viewer'
            self.assertIsNone(verify_session_token(token))

    def test_update_rejects_incomplete_payload(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}):
            with self.assertRaises(ApiError) as caught:
                update_state_payload('token', {'orders': []})
        self.assertEqual(caught.exception.status, 400)
        self.assertIn('missing key', str(caught.exception))

    def test_stale_update_returns_server_tick(self):
        payload = {key: [] for key in ('glossOptions', 'customers', 'orders', 'audits', 'receivables', 'payables')}
        payload['syncTick'] = 10
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.read_state', return_value={}), patch('api.service.merge_state_for_account', return_value=payload), patch('api.service.write_state', return_value=(False, 42)):
            with self.assertRaises(ApiError) as caught:
                update_state_payload('token', payload)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(caught.exception.payload['serverSyncTick'], 42)

    def test_incremental_changes_are_filtered_by_role(self):
        source = {'ok': True, 'cursor': 10, 'hasMore': False, 'changes': [
            {'entity': 'orders', 'id': 'o1'}, {'entity': 'receivables', 'id': 'r1'}]}
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.changes_since', return_value=source):
            result = changes_payload('token')
        self.assertEqual([row['entity'] for row in result['changes']], ['orders'])

    def test_incremental_changes_reject_invalid_cursor_before_storage(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.changes_since') as read:
            for since, limit in [('x','10'),('1.2','10'),(str(2**63),'10'),('0','x'),('0','1.5')]:
                with self.subTest(since=since, limit=limit):
                    with self.assertRaises(ApiError) as caught:
                        changes_payload('token', since, limit)
                    self.assertEqual(caught.exception.status, 400)
            read.assert_not_called()

    def test_incremental_changes_preserve_numeric_clamping(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.changes_since', return_value={'changes': []}) as read:
            for since, limit, expected in [('0','1',(0,1)),('1','5000',(1,5000)),('-1','-1',(0,1)),('0','0',(0,1)),('0','5001',(0,5000)),('','',(0,1000))]:
                with self.subTest(since=since, limit=limit):
                    changes_payload('token', since, limit)
                    read.assert_called_with(*expected)

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_admin_can_create_account(self):
        created = {'username': 'new-user', 'role': 'ops'}
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), patch('api.service.register_user', return_value=created) as register:
            result = user_action_payload('token', {'action': 'create_account', 'username': 'new-user', 'password': 'password123', 'role': 'driver', 'allowedViews': ['tripsView']})
        self.assertEqual(result['account'], created)
        self.assertEqual(register.call_args.kwargs['allowed_views'], ['tripsView'])

    def test_admin_can_update_shared_settings(self):
        settings = {'moduleInternals': {'orders': {'pricingRules': {'divisor': 4680}}}}
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), patch('api.service.update_settings_if_version', return_value=5) as write:
            result = user_action_payload('token', {'action': 'update_settings', 'settings': settings, 'expectedVersion': 'version'})
        self.assertEqual(result['syncTick'], 5)
        self.assertEqual(write.call_args.args, (settings, 'version'))

    def test_non_admin_cannot_update_shared_settings(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}):
            with self.assertRaises(ApiError) as caught:
                user_action_payload('token', {'action': 'update_settings', 'settings': {}})
        self.assertEqual(caught.exception.status, 403)

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_admin_can_list_and_update_account_permissions(self):
        users = [{'id': 'u1', 'username': 'driver1', 'usernameKey': 'driver1', 'display': 'Driver', 'role': 'viewer', 'allowedViews': []}]
        changed = {**users[0], 'role': 'driver', 'allowedViews': ['tripsView'], 'accountVersion':'new'}
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), patch('api.service.read_users', return_value=users), patch('api.service.update_user_permissions', return_value=changed) as write:
            listed = user_action_payload('token', {'action': 'list_accounts'})
            updated = user_action_payload('token', {'action': 'update_account_permissions', 'id': 'u1', 'role': 'driver', 'allowedViews': ['tripsView'], 'expectedVersion':listed['accounts'][0]['accountVersion']})
        self.assertEqual(listed['accounts'][0]['username'], 'driver1')
        self.assertEqual(updated['account']['role'], 'driver')
        self.assertEqual(updated['account']['allowedViews'], ['tripsView'])
        write.assert_called_once()

    def test_driver_can_read_trip_dependencies_but_cannot_modify_orders(self):
        driver = {'role': 'driver', 'allowedViews': ['tripsView']}
        with patch('api.service.verify_session_token', return_value=driver), patch('api.service.list_records', return_value={'ok': True, 'items': []}):
            result = list_entity_payload('token', 'orders')
        self.assertEqual(result['items'], [])
        with patch('api.service.verify_session_token', return_value=driver):
            with self.assertRaises(ApiError) as caught:
                upsert_entity_payload('token', 'orders', 'o1', {'orderNumber': 'WO-1'})
        self.assertEqual(caught.exception.status, 403)
        with patch('api.service.verify_session_token', return_value=driver), patch('api.service.optimize_trip', return_value={'ok': True}) as optimize:
            result = optimize_trip_payload('token', {'stops': []})
        self.assertEqual(result, {'ok': True})
        optimize.assert_called_once_with({'stops': []})

    def test_driver_can_execute_trip_for_unfinished_or_completed_orders(self):
        driver = {'role': 'driver', 'display': '司機', 'allowedViews': ['tripsView']}
        orders = [
            {'id': 'o1', 'orderNumber': 'WO-1', 'status': '未完成', 'totalPrice': 1200, 'billingCustomer': '客戶甲', '_updatedAt': 1},
            {'id': 'o2', 'orderNumber': 'WO-2', 'status': '已送出'},
            {'id': 'o3', 'orderNumber': 'WO-3', 'status': '已完成'},
        ]

        def records(entity):
            return orders if entity == 'orders' else []

        with patch('api.service.verify_session_token', return_value=driver), patch('api.service._all_records', side_effect=records), patch('api.service.get_record', side_effect=lambda entity, rid: next((row for row in orders if entity == 'orders' and row['id'] == rid), None)), patch('api.service.write_record_batch', return_value={'ok': True, 'updatedAt': 99}) as batch:
            result = execute_trip_payload('token', {'orderIds': ['o1', 'o2', 'o3']})

        self.assertEqual(result['updated'], 2)
        self.assertEqual(result['alreadySent'], 1)
        self.assertEqual(result['skippedCompleted'], 0)
        self.assertEqual(result['orders'][0]['status'], '已送出')
        writes = [write for call in batch.call_args_list for write in call.args[0]]
        order_writes = [write for write in writes if write[0] == 'orders']
        self.assertEqual([write[1] for write in order_writes], ['o1', 'o3'])
        self.assertTrue(all(write[2]['status'] == '已送出' for write in order_writes))
        self.assertTrue(all('_updatedAt' not in write[2] for write in order_writes))
        self.assertTrue(any(write[0] == 'audits' for write in writes))
        self.assertTrue(any(write[0] == 'receivables' for write in writes))

    def test_ops_can_request_pricing_quote(self):
        payload = {'width': 26, 'height': 18, 'quantity': 1000, 'coatingType': 'PVA', 'machineType': 'BIG'}
        state = {'settings': {'moduleInternals': {'orders': {'pricingRules': {'divisor': 4680}}}}}
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.read_state', return_value=state):
            result = pricing_quote_payload('token', payload)
        self.assertEqual(result['calculatedPrice'], 900)
        self.assertEqual(result['finalPrice'], 1000)
        self.assertTrue(result['minimumApplied'])

    def test_pricing_quote_uses_customer_override(self):
        payload = {'width': 26, 'height': 18, 'quantity': 1000, 'coatingType': 'PVB', 'machineType': 'BIG', 'customer': '三青'}
        rules = [{'id': 'p1', 'customer': '三青', 'glossType': 'PVB光/油', 'pricingMode': 'formula', 'sizeWidthTai': 26, 'sizeLengthTai': 18, 'unitPrice': 800}]
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.read_state', return_value={'settings': None}), patch('api.service.customer_price_rules', return_value=rules):
            result = pricing_quote_payload('token', payload)
        self.assertEqual(result['unitPrice'], 800)
        self.assertEqual(result['calculatedPrice'], 800)
        self.assertEqual(result['finalPrice'], 1000)

    def test_pricing_quote_uses_customer_tier_matrix_price(self):
        payload = {'width': 30, 'height': 20, 'quantity': 1000, 'coatingType': 'PVA', 'machineType': 'REGULAR', 'customer': '三青'}
        rules = [{'id': 'p1', 'customer': '三青', 'glossType': 'PVA光', 'machineType': 'REGULAR', 'pricingMode': 'formula', 'priceScope': 'customer-tier', 'unitPrice': 760}]
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.read_state', return_value={'settings': None}), patch('api.service.customer_price_rules', return_value=rules):
            result = pricing_quote_payload('token', payload)
        self.assertEqual(result['unitPrice'], 760)
        self.assertEqual(result['pricingTier'], 'REGULAR')

    def test_pricing_quote_uses_customer_tier_bounds(self):
        payload = {'width': 40, 'height': 20, 'quantity': 1000, 'coatingType': 'PVA', 'customer': '三青'}
        rules = [
            {'id': 'b1', 'customer': '三青', 'priceScope': 'customer-tier-bounds', 'tierBounds': {'REGULAR': {'shortMin': 18, 'shortMax': 25, 'longMin': 26, 'longMax': 45}}},
            {'id': 'p1', 'customer': '三青', 'glossType': 'PVA光', 'machineType': 'REGULAR', 'pricingMode': 'formula', 'priceScope': 'customer-tier', 'unitPrice': 760},
            {'id': 'p2', 'customer': '三青', 'glossType': 'PVA光', 'machineType': 'BIG', 'pricingMode': 'formula', 'priceScope': 'customer-tier', 'unitPrice': 990},
        ]
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.read_state', return_value={'settings': None}), patch('api.service.customer_price_rules', return_value=rules):
            result = pricing_quote_payload('token', payload)
        self.assertEqual(result['pricingTier'], 'REGULAR')
        self.assertEqual(result['unitPrice'], 760)

    def test_deleting_order_also_deletes_linked_auto_receivable(self):
        records = {
            'orders': [{'id': 'o-1', 'orderNumber': 'WO-1'}],
            'receivables': [
                {'id': 'r-1', 'source': 'auto-order', 'orderNumber': 'WO-1'},
                {'id': 'r-2', 'source': 'manual', 'orderId': 'o-2', 'orderNumber': 'WO-1'},
            ],
        }
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), \
                patch('api.order_service.snapshot_entity', side_effect=lambda entity: records[entity]), \
                patch('api.service.get_record', return_value=records['orders'][0]), \
                patch('api.service.write_record_batch', return_value={'ok': True}) as remove:
            result = delete_entity_payload('token', 'orders', 'o-1')
        self.assertEqual(remove.call_args.args[1], [('orders', 'o-1'), ('receivables', 'r-1')])
        self.assertEqual(remove.call_count, 1)
        self.assertEqual(result['deletedLinkedReceivables'], 1)

    def test_non_admin_cannot_change_finance_password(self):
        with patch('api.service.verify_session_token', return_value={'role': 'finance'}):
            with self.assertRaises(ApiError) as caught:
                user_action_payload('token', {'action': 'change_finance_password', 'password': 'password123'})
        self.assertEqual(caught.exception.status, 403)

    def test_only_admin_can_clear_test_data(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}):
            with self.assertRaises(ApiError) as caught:
                clear_test_data_payload('token', {'confirm': '清空測試資料'})
        self.assertEqual(caught.exception.status, 403)

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_admin_clear_test_data_requires_confirmation(self):
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}):
            with self.assertRaises(ApiError) as caught:
                clear_test_data_payload('token', {'confirm': 'delete'})
        self.assertEqual(caught.exception.status, 400)

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_admin_can_clear_test_data(self):
        cleared = {'ok': True, 'cleared': {'orders': 2}, 'updatedAt': 10}
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), patch('api.backup_service.clear_records', return_value=cleared) as clear:
            result = clear_test_data_payload('token', {'confirm': '清空測試資料'})
        clear.assert_called_once_with()
        self.assertEqual(result['cleared']['orders'], 2)
        self.assertIn('帳號', result['message'])

    def test_admin_can_download_backup_without_passwords(self):
        state = {'settings': {'appTitle': 'A'}, 'glossOptions': ['PVA'], 'passwordHash': 'private'}
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), \
                patch('api.records.ensure_record_storage'), patch('api.storage.DATABASE_URL', ''), \
                patch('api.storage.load_local_state_file', return_value=state), patch('api.records._load_local', return_value={}):
            result = backup_payload('token')
        self.assertEqual(result['backup']['settings']['appTitle'], 'A')
        self.assertEqual(result['backup']['records']['orders'], [])
        self.assertNotIn('password', str(result['backup']).lower())

    def test_settings_project_only_visible_modules_and_keep_admin_state(self):
        from api.service import filter_state_for_account
        source = {'appTitle':'test', 'private':'hidden', 'moduleLabels':{'ordersView':'label','financeView':'hidden'},
                  'moduleInternals':{'orders':{'pricingRules':{'divisor':123},'private':'hidden'},
                                     'trips':{'showManualRoute':True}}}
        data = {'settings':source}
        ops = filter_state_for_account(data,{'role':'ops','allowedViews':['ordersView']})
        self.assertEqual(ops['settings'],{'appTitle':'test','moduleLabels':{'ordersView':'label'},
                         'moduleInternals':{'orders':{'pricingRules':{'divisor':123}}}})
        self.assertEqual(filter_state_for_account(data,{'role':'admin'})['settings'],source)

    def test_admin_can_read_capacity_payload(self):
        counts = {
            'orders': 10,
            'customers': 3,
            'receivables': 2,
            'payables': 1,
            'priceRules': 8,
            'inventory': 4,
            'audits': 5,
            'events': 6,
            'aiCorrections': 7,
        }
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), patch('api.service.ensure_storage'), patch('api.service.get_storage_mode', return_value='postgresql'), patch('api.service.count_records_by_entity', return_value=(counts, 12.3, {'orders': 1.2}, {'connectionMs': 1.5})):
            result = capacity_payload('token')
        self.assertEqual(result['totalRecords'], 46)
        self.assertEqual(result['counts']['orders'], 10)
        self.assertEqual(result['counts']['priceRules'], 8)
        self.assertEqual(result['countMs'], 12.3)
        self.assertEqual(result['timingsMs']['orders'], 1.2)
        self.assertEqual(result['sourceTimingsMs'], {'connectionMs': 1.5})
        self.assertEqual(result['status'], 'ok')

    def test_legacy_per_sheet_price_matches_the_order_screen(self):
        rule = {'customer': '假客戶', 'glossType': 'PVA光', 'machineType': 'BIG',
                'pricingMode': 'sheet', 'unitPrice': 3}
        payload = {'customer': '假客戶', 'coatingType': 'PVA', 'machineType': 'BIG',
                   'width': 26, 'height': 18, 'quantity': 1000}
        with (patch('api.service.verify_session_token', return_value={'role': 'admin'}),
              patch('api.service.read_state', return_value={}),
              patch('api.service.customer_price_rules', return_value=[rule])):
            result = pricing_quote_payload('fixture', payload)
        self.assertEqual((result['finalPrice'], result['pricingMode']), (3000, 'sheet'))

    def test_non_admin_cannot_read_capacity_payload(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}):
            with self.assertRaises(ApiError) as caught:
                capacity_payload('token')
        self.assertEqual(caught.exception.status, 403)

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_restore_backup_requires_confirmation(self):
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}):
            with self.assertRaises(ApiError) as caught:
                restore_backup_payload('token', {'confirm': 'wrong', 'backup': {'records': {}}})
        self.assertEqual(caught.exception.status, 400)

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_admin_can_restore_backup(self):
        from api import service, records
        backup = {'settings': {'appTitle': 'A'}, 'glossOptions': ['PVA'], 'records': {k:[] for k in records.ENTITY_FIELDS}}
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), patch('api.service.read_state', return_value={'syncTick': 1}), patch('api.service.write_state', return_value=(True, 10)) as write, patch('api.backup_service.restore_records', return_value={'restored': {'orders': 0}}) as restore:
            approval = service.restore_preview_payload('token', {'backup':backup})['requestId']
            result = restore_backup_payload('token', {'confirm': '還原備份', 'backup': backup,'requestId':approval})
        self.assertEqual(result['restored']['orders'], 0)
        write.assert_not_called()
        restore.assert_called_once_with(backup['records'], state_updates={'settings': {'appTitle': 'A'}, 'glossOptions': ['PVA']},
                                        request_id=approval.split('.')[0], expected_version=approval.split('.')[2])

    def test_ops_can_list_ai_corrections(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.list_records', return_value={'ok': True, 'items': [], 'total': 0}):
            result = list_entity_payload('token', 'aiCorrections')
        self.assertEqual(result['items'], [])

    @patch('api.service.require_admin_confirmation', new=lambda *args, **kwargs: None)
    def test_admin_can_change_finance_password(self):
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), patch('api.service.change_finance_module_password') as change_password:
            result = user_action_payload('token', {'action': 'change_finance_password', 'password': 'password123'})
        self.assertEqual(result, {'ok': True})
        change_password.assert_called_once_with('password123')

    def test_route_table_maps_user_actions_to_shared_service(self):
        from api.routes import resolve_post_route

        payload = {'action': 'change_finance_password', 'password': 'password123'}
        operation, args = resolve_post_route('/api/users', 'token', payload)
        self.assertIs(operation, user_action_payload)
        self.assertEqual(args, ('token', payload))

    def test_admin_can_import_customers_with_token(self):
        payload = {'username': 'admin', 'password': 'secret', 'customers': [{'name': '佳德印刷有限公司', 'role': '上游', 'taxId': '27595356', 'phone': '02-22269858', 'address': '新北市中和區'}]}
        with patch('api.service.verify_session_token', return_value={'role': 'admin'}), patch('api.service.list_records', return_value={'items': []}), patch('api.service.write_record_batch', return_value={'ok': True}) as upsert:
            result = import_customers_payload('token', payload)
        self.assertEqual(result['count'], 1)
        saved = upsert.call_args.args[0][0][2]
        self.assertEqual(saved['name'], '佳德印刷有限公司')
        self.assertEqual(saved['taxId'], '27595356')
        self.assertEqual(saved['phone'], '2226-9858')

    def test_non_admin_cannot_import_customers(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}):
            with self.assertRaises(ApiError) as caught:
                import_customers_payload('token', {'username': 'ops', 'password': 'secret', 'customers': [{'name': 'A'}]})
        self.assertEqual(caught.exception.status, 403)

    @patch('api.recognition_jobs.check')
    def test_ops_can_recognize_order_without_saving_it(self, check):
        job = {'recognitionId': 'resp_test12345678', 'status': 'queued', 'model': 'gpt-5.4-mini'}
        with patch('api.service.verify_session_token', return_value={'role': 'ops', 'id': 'fixture-ocr'}), patch('api.service.list_records', return_value={'items': []}), patch('api.service.recognize_order_image', return_value=job) as recognize:
            result = recognize_order_payload('token', {'image': 'data:image/jpeg;base64,YQ=='})
        check.assert_called_once_with(job['recognitionId'],'fixture-ocr',register=True)
        self.assertEqual(result, {'ok': True, 'pending': True, **job})
        self.assertTrue(recognize.call_args.args[5])

    @patch('api.recognition_jobs.check')
    def test_ai_recognition_passes_known_company_names(self, check):
        job = {'recognitionId': 'resp_test12345678', 'status': 'queued', 'model': 'gpt-5.4-mini'}
        customers = {'items': [{'name': '富盛', 'role': '上游'}, {'name': '成峰', 'role': '下游'}]}
        with patch('api.service.verify_session_token', return_value={'role': 'ops', 'id': 'fixture-ocr'}), patch('api.service.list_records', side_effect=[{'items': []}, customers]), patch('api.service.recognize_order_image', return_value=job) as recognize:
            result = recognize_order_payload('token', {'image': 'data:image/jpeg;base64,YQ==', 'glossOptions': ['PVA光']})
        check.assert_called_once_with(job['recognitionId'],'fixture-ocr',register=True)
        self.assertEqual(result, {'ok': True, 'pending': True, **job})
        self.assertEqual(recognize.call_args.args[3], ['富盛', '成峰'])

    @patch('api.recognition_jobs.check')
    def test_ai_recognition_status_returns_pending_job(self, check):
        pending = {'recognitionId': 'resp_test12345678', 'status': 'in_progress', 'pending': True}
        with patch('api.service.verify_session_token', return_value={'role': 'ops', 'id': 'fixture-ocr'}), patch('api.service.get_order_recognition_result', return_value=pending):
            result = recognize_order_status_payload('token', 'resp_test12345678')
        check.assert_called_once_with(pending['recognitionId'],'fixture-ocr')
        self.assertEqual(result, {'ok': True, **pending})

    def test_ai_company_names_include_all_active_roles(self):
        customers = {'items': [
            {'name': '富盛', 'role': '上游'},
            {'name': '雙向公司', 'role': '兩者'},
            {'name': '舊客人', 'role': '客人'},
            {'name': '成峰', 'role': '下游'},
            {'name': '停用廠商', 'role': '上游', 'active': False},
        ]}
        with patch('api.service.list_records', return_value=customers):
            self.assertEqual(_customer_names_for_ai(), ['富盛', '雙向公司', '舊客人', '成峰'])

    def test_ai_recognition_uses_downstream_address_from_customer_system(self):
        recognized = {'downstream': '威峰裁切有限公司', 'address': ''}
        customers = {'items': [{'name': '威峰裁切有限公司', 'address': '新北市測試路1號'}]}
        with patch('api.service.list_records', return_value=customers):
            result = _fill_recognized_customer_address(recognized)
        self.assertEqual(result['address'], '新北市測試路1號')
        self.assertEqual(result['addressSource'], 'customer-system')

    def test_ambiguous_delivery_customer_preserves_recognized_address(self):
        recognized = {'downstream': '華德', 'address': '照片地址'}
        candidates = {'items': [{'name': '華德甲', 'address': '甲址'}, {'name': '華德乙', 'address': '乙址'}]}
        with patch('api.service.list_records', return_value=candidates):
            result = _fill_recognized_customer_address(recognized)
        self.assertEqual(result['downstream'], '華德')
        self.assertEqual(result['address'], '照片地址')
        self.assertEqual(result['customerCandidates']['downstream'], ['華德甲', '華德乙'])
        self.assertIn('downstream', result['reviewFields'])

    def test_differing_photo_and_master_addresses_require_a_choice(self):
        recognized = {'downstream': '成峰', 'address': '本次指定送貨地址'}
        customers = {'items': [{'name': '成峰', 'address': '成峰送貨地址'}]}
        with patch('api.service.list_records', return_value=customers):
            result = _fill_recognized_customer_address(recognized)
        self.assertEqual(result['address'], '本次指定送貨地址')
        self.assertEqual(result['customerAddress'], '成峰送貨地址')
        self.assertEqual(result['addressSource'], 'image-downstream-destination')
        self.assertIn('address', result['reviewFields'])

    def test_visible_downstream_destination_is_fallback_when_customer_has_no_address(self):
        recognized = {'downstream': '成峰', 'address': '圖片明確標示的成峰送貨地址'}
        with patch('api.service.list_records', return_value={'items': []}):
            result = _fill_recognized_customer_address(recognized)
        self.assertEqual(result['address'], '圖片明確標示的成峰送貨地址')
        self.assertEqual(result['addressSource'], 'image-downstream-destination')

    def test_ops_can_check_ai_recognition_configuration(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.get_order_recognition_status', return_value={'configured': False, 'model': 'gpt-5.4-mini'}):
            result = recognize_order_status_payload('token')
        self.assertEqual(result, {'ok': True, 'configured': False, 'model': 'gpt-5.4-mini'})

    def test_ops_can_report_ai_correction(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops', 'username': 'ops'}), patch('api.service.upsert_record') as save:
            result = report_order_correction_payload('token', {'changes': {'address': {'wrong': 'A', 'correct': 'B'}}})
        self.assertEqual(result, {'ok': True, 'savedFields': 1})
        self.assertEqual(save.call_args.args[0], 'aiCorrections')

    def test_ai_correction_text_is_length_limited(self):
        with patch('api.service.verify_session_token', return_value={'role': 'ops'}), patch('api.service.upsert_record') as save:
            report_order_correction_payload('token', {'changes': {'address': {'wrong': 'A' * 300, 'correct': 'B' * 300}}})
        saved = save.call_args.args[2]['changes']['address']
        self.assertEqual(len(saved['wrong']), 200)
        self.assertEqual(len(saved['correct']), 200)

    def test_finance_cannot_recognize_order(self):
        with patch('api.service.verify_session_token', return_value={'role': 'finance'}):
            with self.assertRaises(ApiError) as caught:
                recognize_order_payload('token', {'image': 'data:image/jpeg;base64,YQ=='})
        self.assertEqual(caught.exception.status, 403)


if __name__ == '__main__':
    unittest.main()
