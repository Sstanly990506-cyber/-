"""Customer-facing amounts and operational reminders use business rules."""
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from api import line_bot


class LineReplyMoneyTests(unittest.TestCase):
    def test_money_in_lists_and_search_preserves_fraction(self):
        rows = {
            'receivables': [{'id': 'r', 'customer': '甲', 'orderNumber': '001', 'amount': '100.75', 'received': '0.10'}],
            'payables': [{'vendor': '乙', 'item': '紙', 'amount': '500.55', 'paid': '0.05'}],
            'orders': [{'id': 'o1', 'totalPrice': '99.99'}],
        }
        with patch.object(line_bot, 'snapshot_entities', return_value=rows), \
                patch.object(line_bot, '_search_records', side_effect=lambda entity, *args: rows.get(entity, [])):
            self.assertIn('100.65', line_bot._reply_receivables())
            self.assertIn('500.5', line_bot._reply_payables())
            summary = line_bot._reply_smart_summary('甲')
            self.assertIn('100.65', summary)
            self.assertIn('500.5', summary)
        self.assertIn('99.99', line_bot._format_order(rows['orders'][0]))

    def test_reminder_excludes_dispatched_and_cancelled_and_formats_taipei_time(self):
        rows = {
            'orders': [{'id': 'o1', 'status': '未完成'}, {'id': 'o2', 'status': '已送出'}, {'id': 'o3', 'status': '已取消'}],
            'receivables': [{'id': 'r', 'amount': 100.75, 'received': 0}],
            'payables': [{'amount': 20.5, 'paid': 0}],
        }
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 5, 7, 42, tzinfo=timezone.utc).astimezone(tz)
        with patch.object(line_bot, 'snapshot_entities', return_value=rows), patch.object(line_bot, 'datetime', Clock):
            reply = line_bot._build_system_reminder()
        self.assertIn('時間：2026-12-05 15:42:00', reply)
        self.assertIn('未完成工單：1 筆', reply)
        self.assertIn('100.75', reply)
        self.assertIn('20.5', reply)

    def test_duplicate_receipts_excluded_and_flagged_across_staff_answers(self):
        snapshot = {
            'orders': [
                {'id': 'o', 'orderNumber': 'WO-1', 'status': '已完成', 'totalPrice': 100, 'billingCustomer': '甲'},
                {'id': 'b', 'orderNumber': 'WO-2', 'status': '已送出', 'totalPrice': '17.25', 'billingCustomer': '甲'},
            ],
            'receivables': [
                {'id': 'r1', 'orderId': 'o', 'customer': '甲', 'amount': 100, 'received': 20},
                {'id': 'r2', 'orderId': 'o', 'customer': '乙', 'amount': 100, 'received': 30},
            ],
            'payables': [],
        }
        with patch.object(line_bot, 'snapshot_entities', return_value=snapshot), patch.object(line_bot, '_search_records', return_value=[]):
            for reply in (line_bot._reply_receivables('甲'), line_bot._reply_smart_summary('甲')):
                self.assertIn('NT$ 17.25', reply)
                self.assertIn('1 筆應收資料待財務核對', reply)
                self.assertNotIn('NT$ 80', reply)
            reminder = line_bot._build_system_reminder()
            self.assertIn('2 筆應收資料待財務核對', reminder)
            self.assertIn('未收 NT$ 17.25', reminder)
            self.assertNotIn('未收 NT$ 70', reminder)
            context = line_bot._collect_website_context(['receivables'])['receivables']
        self.assertEqual(context['aggregate'], {'outstanding': 17.25, 'needsReview': 2})
        self.assertEqual([row['orderNumber'] for row in context['records']], ['WO-2'])

    def test_cancelled_order_is_not_a_delivery(self):
        self.assertFalse(line_bot._is_delivery_order({'status': '已取消', 'orderNumber': 'A'}))

    def test_empty_reminder_explicitly_says_no_pending(self):
        with patch.object(line_bot, 'snapshot_entities', return_value={'orders': [], 'receivables': [], 'payables': []}):
            reply = line_bot._build_system_reminder()
        self.assertIn('目前沒有明顯待處理事項。', reply)

    def test_reminder_read_failure_returns_a_retry_message_without_totals(self):
        destination = {'accessMode': 'internal', 'active': True}
        with patch.object(line_bot, 'snapshot_entities', side_effect=RuntimeError('fixture error')) as read:
            response = line_bot._build_reply_text('提醒', 'internal-chat', destination=destination)
        read.assert_called_once_with(('orders', 'receivables', 'payables'))
        self.assertIn('讀取未完成', response)
        self.assertNotIn('NT$', response)

class LineContextPageTests(unittest.TestCase):
    def test_broad_nonfinancial_questions_only_load_sample_and_mark_truncated(self):
        rows = [{'orderNumber': str(i)} for i in range(40)]
        with patch.object(line_bot, 'list_records', return_value={'items': rows, 'total': 250}) as search, \
                patch.object(line_bot, 'all_records') as read_all:
            result = line_bot._collect_website_context(['orders'])
        search.assert_called_once_with('orders', 1, 40)
        read_all.assert_not_called()
        self.assertEqual(result['orders']['totalMatched'], 250)
        self.assertTrue(result['orders']['truncated'])

    def test_filtered_and_financial_questions_keep_full_data_for_correct_totals(self):
        rows = {'orders': [], 'receivables': [{'id': 'r', 'amount': '100', 'received': '25'}]}
        with patch.object(line_bot, 'snapshot_entities', return_value=rows) as read_all:
            result = line_bot._collect_website_context(['receivables'])
        read_all.assert_called_once()
        self.assertEqual(result['receivables']['aggregate']['outstanding'], 75)

class BoundCustomerSearchTests(unittest.TestCase):
    def test_product_lookup_uses_bounded_scoped_query_and_limits_choices(self):
        rows = [
            {'id': str(i), 'orderNumber': f'WO-{i}', 'itemName': '亮面',
             'billingCustomer': '甲', 'billingCustomerId': 'customer-a', 'status': '未完成'}
            for i in range(9)
        ]
        with patch.object(line_bot.storage, 'DATABASE_URL', 'postgres://fixture'), \
                patch.object(line_bot, 'line_customer_search', return_value=rows) as search:
            reply = line_bot._build_customer_portal_reply('亮面工單進度如何？', '甲', customer_id='customer-a')
        search.assert_called_once_with('甲', customer_id='customer-a', item_key='亮面', statuses=None)
        self.assertEqual(len(reply.order_ids), 8)
        self.assertIn('可按下一頁', reply)
        self.assertNotIn('找到 9 張', reply)

    def test_page_buttons_preserve_keyword_status_and_customer_scope(self):
        rows = [{'id': str(i), 'orderNumber': f'WO-{i}', 'itemName': '亮面',
                 'billingCustomer': '甲', 'billingCustomerId': 'customer-a', 'status': '已完成'}
                for i in range(12)]
        def search(customer, **options):
            self.assertEqual(customer, '甲')
            self.assertEqual(options['customer_id'], 'customer-a')
            self.assertEqual(options['statuses'], {'已完成', '完成'})
            page = options.get('page', 1)
            ordered = sorted(rows, key=lambda row: row['orderNumber'], reverse=True)
            return ordered[(page - 1) * 8:page * 8 + 1]
        with patch.object(line_bot.storage, 'DATABASE_URL', 'postgres://fixture'), \
                patch.object(line_bot, 'line_customer_search', side_effect=search):
            first = line_bot._build_customer_portal_reply('品名查詢 亮面 [已完成] 第1頁', '甲', customer_id='customer-a')
            actions = line_bot._quick_reply_items('customer', True, first)
            next_message = next(item['action']['text'] for item in actions if item['action']['label'] == '下一頁')
            second = line_bot._build_customer_portal_reply(next_message, '甲', customer_id='customer-a')
        self.assertEqual(set(first.order_ids), {'9', '8', '7', '6', '5', '4', '3', '2'})
        self.assertEqual(set(second.order_ids), {'1', '11', '10', '0'})
        self.assertIn('品名查詢 亮面 [已完成] 第2頁', next_message)
        self.assertTrue(any(item['action']['label'] == '上一頁' for item in line_bot._quick_reply_items('customer', True, second)))

    def test_legacy_name_scope_retains_existing_search(self):
        with patch.object(line_bot.storage, 'DATABASE_URL', 'postgres://fixture'), \
                patch.object(line_bot, 'line_customer_search') as bounded, \
                patch.object(line_bot, 'load_line_customer_orders', return_value=[]) as legacy:
            line_bot._read_customer_orders('甲', item_key='亮面')
        bounded.assert_not_called()
        legacy.assert_called_once_with('甲', '', item_key='亮面')
