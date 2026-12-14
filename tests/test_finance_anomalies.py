from datetime import date
import unittest

from api.finance_anomalies import finance_anomalies


class FinanceAnomalyTests(unittest.TestCase):
    def scan(self, orders=(), receivables=(), payables=()):
        return finance_anomalies({'orders': orders, 'receivables': receivables,
                                  'payables': payables}, date(2026, 12, 1), date(2026, 12, 31))

    def test_link_and_amount_anomalies(self):
        order = {'id': 'o1', 'orderNumber': 'W-1', 'status': '已完成',
                 'totalPrice': '100', 'orderDate': '2026-12-02'}
        receipt = {'id': 'r1', 'orderId': 'o1', 'orderNumber': 'W-1',
                   'source': 'auto-order', 'amount': '90', 'received': '95', 'date': '2026-12-02'}
        second = {**receipt, 'id': 'r2', 'amount': '100', 'received': '0'}
        orphan = {**second, 'id': 'r3', 'orderId': 'unknown'}
        result = self.scan([order], [receipt, second, orphan])
        self.assertEqual(result['counts'], {'order_amount_mismatch': 1, 'orphan_receivable': 1,
                                           'duplicate_receivable_link': 2, 'overpayment': 1})

    def test_manual_adjustments_and_manual_accounts(self):
        order = {'id': 'o1', 'orderNumber': 'W-1', 'status': '已完成',
                 'totalPrice': '100', 'orderDate': '2026-12-02'}
        adjusted = {'id': 'r1', 'orderId': 'o1', 'source': 'auto-order',
                    'financeAdjustedFields': ['amount'], 'amount': '90', 'received': '0'}
        manual = {'id': 'r2', 'orderNumber': 'external', 'amount': '50', 'received': '0'}
        self.assertEqual(self.scan([order], [adjusted, manual])['total'], 0)

    def test_missing_and_invalid_amount(self):
        order = {'id': 'o1', 'orderNumber': 'W-1', 'status': '已完成',
                 'totalPrice': '100', 'orderDate': '2026-12-02'}
        invalid = {'id': 'p1', 'amount': 'NaN', 'paid': '0'}
        outside = {'id': 'p2', 'amount': '1', 'paid': '2', 'date': '2026-11-01'}
        self.assertEqual(self.scan([order], payables=[invalid, outside])['counts'],
                         {'missing_stored_receivable': 1, 'invalid_amount': 1})

    def test_sample_limit_preserves_total(self):
        payables = [{'id': str(i), 'amount': '1', 'paid': '2'} for i in range(101)]
        result = self.scan(payables=payables)
        self.assertEqual(result['total'], 101)
        self.assertEqual(result['counts']['overpayment'], 101)
        self.assertEqual(len(result['items']), 100)


if __name__ == '__main__':
    unittest.main()
