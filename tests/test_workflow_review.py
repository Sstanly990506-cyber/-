from datetime import date
from unittest import TestCase, mock

from api import finance_reports, line_bot


class WorkflowReviewTests(TestCase):
    def test_customer_lists_finished_but_unsent(self):
        row = dict(id='o', orderNumber='T001', billingCustomer='甲公司', status='已完成')
        with mock.patch.object(line_bot.storage, 'DATABASE_URL', ''), mock.patch.object(line_bot, 'load_line_customer_orders', return_value=[row]):
            self.assertIn('T001', line_bot._build_customer_portal_reply('還沒送出的工單有哪些', '甲公司'))
            self.assertNotIn('T001', line_bot._build_customer_portal_reply('未完成工單', '甲公司'))

    def test_unbound_private_conversation(self):
        self.assertNotIn('群組', line_bot._build_customer_portal_reply('說明', '', 'Utest', 'user'))

    def test_finance_scope_and_due_window(self):
        today = date(2026, 12, 4)
        rows = {'receivables': [
            dict(id='a', date='2026-10-01', amount=600, received=0, customer='青禾'),
            dict(id='b', date='2026-11-05', amount=900, received=0, customer='青禾設計'),
            dict(id='c', date='2026-10-01', amount=900, received=0, customer='青禾設計'),
        ], 'orders': [], 'payables': []}
        with mock.patch.object(finance_reports, 'finance_overview_rows', return_value=rows), mock.patch.object(finance_reports, 'list_records', return_value={'items': []}):
            result = finance_reports.reports(today, today, today, '2026-10', [], 'statement', '青禾', 'id')
            self.assertEqual([r['key'] for r in result['items']], ['a'])
            result = finance_reports.concerns(date(2026, 10, 1), today, today, 30, 30)
            self.assertEqual([r['key'] for r in result['dueSoon']], ['b'])
            self.assertEqual(result['overdueCount'], 2)
