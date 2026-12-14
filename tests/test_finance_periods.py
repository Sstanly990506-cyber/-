from datetime import date
import unittest

from api.finance_payments import actual_cashflow, apply_payment, payment_request
from api.finance_periods import accounting_month, closure_record_errors, period_change, validate_month


class FinancePeriodTests(unittest.TestCase):
    today = date(2026, 12, 14)
    closed = {'2026-11'}
    row = {'id': 'r1', 'date': '2026-11-20', 'amount': '100.00', 'received': '10.00'}

    def post(self, row, tx='12345678-1234-4234-8234-123456789abc', day='2026-12-02', value='20.00'):
        request = payment_request({'transactionId': tx, 'paymentDate': day, 'amount': value}, self.today)
        return apply_payment('receivables', row, request, 'tester', '2026-12-14T10:00:00+08:00')[0]

    def test_closed_invoice_cannot_edit_move_or_delete(self):
        for next_row in [{**self.row, 'amount': '90'}, {**self.row, 'date': '2026-12-01'}, None]:
            with self.subTest(next_row=next_row), self.assertRaises(ValueError):
                period_change('receivables', self.row, next_row, self.closed)
        with self.assertRaises(ValueError):
            period_change('receivables', None, self.row, self.closed)
        period_change('receivables', self.row, {**self.row, '_updatedAt': 1}, self.closed)

    def test_cross_month_payment_and_backdating(self):
        period_change('receivables', self.row, self.post(self.row), self.closed, payment=True)
        with self.assertRaises(ValueError):
            period_change('receivables', self.row, self.post(self.row, day='2026-11-30'), self.closed, payment=True)
        with self.assertRaises(ValueError):
            period_change('receivables', self.row, {**self.post(self.row), 'amount': '200'}, self.closed, payment=True)

    def test_order_old_and_new_month(self):
        old = {'id': 'o1', 'orderDate': '2026-12-02', 'totalPrice': '100'}
        with self.assertRaises(ValueError):
            period_change('orders', old, {**old, 'orderDate': '2026-11-30'}, self.closed)
        self.assertEqual(accounting_month('2026-11-30T16:00:00Z'), '2026-12')
        for invalid in ('2026-13', '2026-1', '2026-12-01', None):
            with self.assertRaises(ValueError):
                validate_month(invalid)

    def test_actual_cashflow_and_legacy(self):
        first = self.post(self.row, day='2026-11-30')
        second = self.post(first, tx='22345678-1234-4234-8234-123456789abc', value='30.00')
        rows = {'receivables': [second], 'payables': [{'id': 'p1', 'paid': '7'}]}
        report = actual_cashflow(rows, date(2026, 12, 1), date(2026, 12, 31))
        self.assertEqual(report['months'], [{'month': '2026-12', 'income': '30.00', 'expense': '0.00', 'net': '30.00'}])
        self.assertEqual(report['undatedOpening'], {'income': '10.00', 'expense': '7.00'})
        self.assertEqual(report['unreconciledCount'], 0)

    def test_exclude_duplicate_and_unreconciled_accounts(self):
        posted = self.post(self.row)
        rows = {'receivables': [posted, {**posted, 'id': 'r2'}], 'payables': []}
        report = actual_cashflow(rows, date(2026, 12, 1), self.today)
        self.assertEqual(report['months'], [])
        self.assertEqual(report['unreconciledCount'], 2)
        rows['receivables'] = [{**posted, 'received': 99}]
        self.assertEqual(actual_cashflow(rows, date(2026, 12, 1), self.today)['unreconciledCount'], 1)

    def test_closure_record_accepts_close_and_reopen_history(self):
        event = {'closed': True, 'actor': 'fixture', 'reason': 'close', 'recordedAt': '2026-12-01T09:00:00+08:00'}
        row = {'id': '2026-11', 'closed': True, 'history': [event]}
        self.assertEqual(closure_record_errors(row), [])
        reopened = {**event, 'closed': False, 'reason': 'reopen'}
        self.assertEqual(closure_record_errors({**row, 'closed': False, 'history': [event, reopened]}), [])

    def test_closure_record_rejects_malformed_state_and_history(self):
        event = {'closed': True, 'actor': 'fixture', 'reason': 'close', 'recordedAt': '2026-12-01T09:00:00+08:00'}
        row = {'id': '2026-11', 'closed': True, 'history': [event]}
        for patch in ({'id': '2026-13'}, {'closed': 1}, {'closed': False}, {'history': []},
                      {'history': [None]}, {'history': [{**event, 'actor': ''}]},
                      {'history': [{**event, 'recordedAt': '2026-12-01'}]},
                      {'history': [{**event, 'closed': 'true'}]}):
            with self.subTest(patch=patch):
                self.assertTrue(closure_record_errors({**row, **patch}))


if __name__ == '__main__':
    unittest.main()
