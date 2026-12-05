"""Customer-bound LINE search tests against a disposable PostgreSQL database."""
import os
import unittest
import uuid
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from unittest.mock import patch

from api import line_bot, records, storage


@unittest.skipUnless(os.environ.get('AUDIT_TEST_DATABASE_URL'), 'disposable PostgreSQL not configured')
class LineCustomerSearchTests(unittest.TestCase):
    def setUp(self):
        source = os.environ['AUDIT_TEST_DATABASE_URL']
        schema = 'line_search_' + uuid.uuid4().hex
        with storage.connect(source) as conn:
            conn.execute(f'CREATE SCHEMA {schema}')
        def cleanup():
            with storage.connect(source) as conn:
                conn.execute(f'DROP SCHEMA {schema} CASCADE')
        self.addCleanup(cleanup)
        parsed = urlparse(source)
        params = dict(parse_qsl(parsed.query))
        params['options'] = f'-csearch_path={schema}'
        database_url = urlunparse(parsed._replace(query=urlencode(params)))
        for target, name, value in ((storage, 'DATABASE_URL', database_url),
                                    (storage, 'STORAGE_READY', True),
                                    (records, 'RECORD_STORAGE_READY', False)):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        with storage.get_db_connection() as conn:
            conn.execute('CREATE TABLE app_state(id INTEGER PRIMARY KEY, state_json JSONB NOT NULL, updated_at BIGINT NOT NULL)')
            conn.execute('INSERT INTO app_state VALUES (1, %s, 1)', (storage.Jsonb({'settings': {}}),))
        records.ensure_record_storage()

    def test_results_are_bounded_sorted_and_scoped_to_customer_id(self):
        data = []
        for i in range(12):
            data.append(('orders', f'own-{i}', {
                'billingCustomer': '甲公司', 'billingCustomerId': 'customer-a',
                'orderNumber': f'NO-{i:02}', 'itemName': '玉米 １０２６０２',
                'status': '未完成' if i % 2 == 0 else '已完成',
                'createdAt': f'2026-11-{i + 1:02}T10:00:00Z',
            }))
        data += [('orders', 'other', {'billingCustomer': '甲公司', 'billingCustomerId': 'customer-b',
                                     'orderNumber': 'SECRET', 'itemName': '玉米102602',
                                     'status': '未完成', 'createdAt': '2026-12-01T10:00:00Z'}),
                 ('orders', 'legacy', {'billingCustomer': '甲公司', 'orderNumber': 'LEGACY',
                                      'itemName': '玉米102602', 'status': '未完成'})]
        records.write_record_batch(data)
        rows = records.line_customer_search('甲公司', customer_id='customer-a', item_key='玉米102602')
        self.assertEqual([row['id'] for row in rows], [f'own-{i}' for i in range(11, 2, -1)])
        self.assertEqual(len(rows), 9)
        second = records.line_customer_search('甲公司', customer_id='customer-a', item_key='玉米102602', page=2)
        self.assertEqual([row['id'] for row in second], [f'own-{i}' for i in range(3, -1, -1)])
        with self.assertRaises(ValueError):
            records.line_customer_search('甲公司', customer_id='customer-a', item_key='玉米', page=100001)
        pending = records.line_customer_search('甲公司', customer_id='customer-a', item_key='玉米102602', statuses={'未完成'})
        self.assertEqual([row['id'] for row in pending], [f'own-{i}' for i in range(10, -1, -2)])
        numeric = records.line_customer_search('甲公司', customer_id='customer-a', numeric_key='no-10')
        self.assertEqual([row['id'] for row in numeric], ['own-10'])
        self.assertNotIn('totalPrice', rows[0])
        first = line_bot._build_customer_portal_reply('玉米102602的工單好了嗎？', '甲公司',
                                                      'G1', 'group', customer_id='customer-a')
        self.assertEqual(first.order_ids, tuple(f'own-{i}' for i in range(11, 3, -1)))
        actions = line_bot._quick_reply_items('customer', True, first)
        next_page = next(action['action']['text'] for action in actions
                         if action['action']['label'] == '下一頁')
        second_reply = line_bot._build_customer_portal_reply(next_page, '甲公司',
                                                             'G1', 'group', customer_id='customer-a')
        self.assertEqual(second_reply.order_ids, tuple(f'own-{i}' for i in range(3, -1, -1)))
        self.assertNotIn('SECRET', str(first) + str(second_reply))
        self.assertTrue(any(action['action']['label'] == '上一頁'
                            for action in line_bot._quick_reply_items('customer', True, second_reply)))
        with self.assertRaises(ValueError):
            records.line_customer_search('甲公司', customer_id='', item_key='玉米')


if __name__ == '__main__':
    unittest.main()
