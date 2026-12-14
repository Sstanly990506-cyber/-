from datetime import date
from decimal import Decimal
import unittest

from api.finance_payments import (
    amount, payment_request, apply_payment, protect_payment_fields, protect_payment_delete,
)


class FinancePaymentTests(unittest.TestCase):
    today = date(2026, 12, 14)
    tx = '12345678-1234-4234-8234-123456789abc'
    row = {'id': 'r1', 'amount': '100.00', 'received': '10.00'}

    def request(self, **overrides):
        return payment_request({'transactionId': self.tx, 'paymentDate': '2026-11-30',
                                'amount': '20.005', **overrides}, self.today)

    def apply(self, row, request=None, entity='receivables'):
        return apply_payment(entity, row, request or self.request(), 'tester', '2026-12-14T10:00:00+08:00')

    def test_precision(self):
        self.assertEqual(amount('1.005'), Decimal('1.01'))
        for bad in ['NaN', 'Infinity', '-1', '1000000000000', True]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                amount(bad)
        with self.assertRaises(ValueError):
            amount('1.005', exact=True)

    def test_post_and_replay(self):
        posted, replay = self.apply(self.row)
        self.assertFalse(replay)
        self.assertEqual(posted['received'], 30.01)
        self.assertEqual(posted['paymentLedger']['opening'], '10.00')
        self.assertEqual(posted['paymentLedger']['entries'][0]['date'], '2026-11-30')
        self.assertEqual(posted['paymentLedger']['entries'][0]['actor'], 'tester')
        self.assertEqual(self.apply(posted), (posted, True))
        self.assertNotIn('paymentLedger', self.row)
        with self.assertRaises(ValueError):
            self.apply(posted, self.request(amount='21'))

    def test_reject_overpay_and_bad_dates(self):
        with self.assertRaises(ValueError):
            self.apply(self.row, self.request(amount='90.01'))
        for day in ['2026-12-15', '2026-02-30', '20261214']:
            with self.subTest(day=day), self.assertRaises(ValueError):
                self.request(paymentDate=day)
        with self.assertRaises(ValueError):
            self.request(amount='0.001')
        with self.assertRaises(ValueError):
            self.request(transactionId='invalid')

    def test_payable_and_legacy_precision(self):
        row = {'id': 'p1', 'amount': '100', 'paid': '0'}
        self.assertEqual(self.apply(row, entity='payables')[0]['paid'], 20.01)
        with self.assertRaises(ValueError):
            self.apply({**self.row, 'received': '10.001'})

    def test_protect_ledger(self):
        posted, _ = self.apply(self.row)
        protect_payment_fields('receivables', posted, {**posted, 'note': 'checked'})
        for change in [{'received': 0}, {'paymentLedger': {}}, {'amount': 1}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                protect_payment_fields('receivables', posted, {**posted, **change})
        with self.assertRaises(ValueError):
            protect_payment_fields('receivables', self.row, posted)
        with self.assertRaises(ValueError):
            protect_payment_delete(posted)

    def test_detect_balance_drift(self):
        posted, _ = self.apply(self.row)
        with self.assertRaises(ValueError):
            self.apply({**posted, 'received': 31}, self.request(transactionId='22345678-1234-4234-8234-123456789abc'))


if __name__ == '__main__':
    unittest.main()
