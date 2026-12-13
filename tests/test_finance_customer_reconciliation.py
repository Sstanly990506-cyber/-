"""Regression tests for account ownership and duplicate receivables."""
import unittest
from datetime import date
from unittest.mock import patch

from api import finance_reports, finance_overview, records, storage
import tempfile
from pathlib import Path
from api.errors import ApiError


class ReceivableReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.order = {'id': 'order', 'status': '已完成', 'billingCustomer': '甲公司',
                      'billingCustomerId': 'customer-a', 'orderNumber': 'W1',
                      'orderDate': '2026-11-01', 'totalPrice': 900}
        self.receipt = {'id': 'receipt', 'orderId': 'order', 'orderNumber': 'W1',
                        'customer': '乙公司', 'date': '2026-11-05', 'amount': 900, 'received': 300}
        self.rows = {'orders': [self.order], 'receivables': [self.receipt], 'payables': []}
        self.day = date(2026, 11, 30)
        self.args = (date(2026, 11, 1), self.day, self.day, '2026-11', [1, 1, 1])

    def test_changed_customer_does_not_inherit_order_customer_id(self):
        with patch.object(finance_reports, 'finance_overview_rows', return_value=self.rows):
            a = finance_reports.reports(*self.args, 'statement', '甲公司', 'customer-a')
            b = finance_reports.reports(*self.args, 'statement', '乙公司', 'customer-b')
        self.assertEqual(a['items'], [])
        self.assertEqual([row['receivableId'] for row in b['items']], ['receipt'])

    def test_duplicate_receipts_are_visible_and_excluded_from_totals(self):
        self.rows['receivables'].append({**self.receipt, 'id': 'receipt2', 'received': 200})
        with patch.object(finance_reports, 'finance_overview_rows', return_value=self.rows), \
             patch.object(finance_reports, 'list_records', return_value={'items': []}):
            report = finance_reports.reports(*self.args)
            concerns = finance_reports.concerns(self.args[0], self.args[1], self.day, 30, 30)
            with self.assertRaises(ApiError):
                finance_reports.reports(*self.args, 'statement', '乙公司', 'customer-b')
        self.assertEqual({row['receivableId'] for row in report['a']['items']}, {'receipt', 'receipt2'})
        self.assertTrue(all(row['needsReview'] for row in report['a']['items']))
        self.assertEqual(report['summary']['receivableUnpaid'], 0)
        self.assertEqual(report['summary']['duplicateReceivables'], 2)
        self.assertEqual(len(concerns['reviewReceivables']), 2)
        self.assertEqual(concerns['remaining'], 0)

    def test_cross_month_duplicates_are_visible_and_excluded_in_each_month(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(storage, 'DATABASE_URL', ''), \
             patch.object(records, 'RECORDS_PATH', Path(directory) / 'records.json'), \
             patch.object(records, 'RECORD_STORAGE_READY', True):
            records.write_record_batch([
                ('orders', 'order', self.order),
                ('receivables', 'receipt', self.receipt),
                ('receivables', 'receipt2', {**self.receipt, 'date':'2026-12-04', 'received':200}),
            ])
            for month, last in [(11, 30), (12, 31)]:
                start, end = date(2026, month, 1), date(2026, month, last)
                data = finance_reports.reports(start, end, end, f'2026-{month:02}', [1, 1, 1])
                self.assertEqual(data['a']['total'], 1)
                self.assertTrue(data['a']['items'][0]['needsReview'])
                self.assertEqual(data['summary']['duplicateReceivables'], 1)
                self.assertEqual(data['summary']['receivableTotal'], 0)

    def test_same_name_never_inherits_customer_id_from_order(self):
        self.receipt['customer'] = '甲公司'
        with patch.object(finance_reports, 'finance_overview_rows', return_value=self.rows):
            result = finance_reports.reports(*self.args, 'statement', '', 'customer-a')
        self.assertEqual(result['items'], [])


    def test_missing_billing_customer_uses_upstream_across_reports(self):
        self.order.pop('billingCustomer')
        self.order.pop('billingCustomerId')
        self.order.update(upstream='上游甲', downstream='下游乙')
        self.rows['receivables'] = []
        self.assertEqual(finance_overview.linked_receivables(self.rows)[0]['customer'], '上游甲')
        with patch.object(finance_reports, 'finance_overview_rows', return_value=self.rows):
            self.assertEqual(finance_reports.reports(*self.args, 'b')['items'][0]['customer'], '上游甲')
            self.assertEqual(len(finance_reports.reports(*self.args, 'statement', '上游甲', 'up')['items']), 1)
            self.assertEqual(finance_reports.reports(*self.args, 'statement', '下游乙', 'down')['items'], [])
        self.order['upstream'] = ''
        self.assertEqual(finance_overview.linked_receivables(self.rows)[0]['customer'], '-')

    def test_manual_receipt_customer_and_amount_remain_authoritative(self):
        self.order.pop('billingCustomer')
        self.order.pop('billingCustomerId')
        self.order.update(upstream='上游甲', downstream='下游乙')
        row = finance_overview.linked_receivables(self.rows)[0]
        self.assertEqual(row['customer'], '乙公司')
        self.assertEqual(row['received'], 300)
        self.assertEqual(row['amount'], 900)


if __name__ == '__main__':
    unittest.main()
