from datetime import date
import unittest

from api.finance_prices import price_snapshot, preserve_price_snapshot
from api.finance_aging import due_delta


class FinancePriceTests(unittest.TestCase):
    def test_preserve_decimal_price_precision(self):
        order = {'id': 'order-1', 'unitPrice': '0.012340', 'totalPrice': '123.40',
                 'sheetCount': 10000, 'priceUnit': '張'}
        captured = price_snapshot(order, '2026-12-14T10:00:00+00:00')
        self.assertEqual(captured['unitPrice'], '0.012340')
        self.assertEqual(captured['totalPrice'], '123.40')
        self.assertEqual(captured['sheetCount'], '10000')
        self.assertEqual(captured['orderId'], 'order-1')
        self.assertEqual(captured['priceUnit'], '張')
        order['unitPrice'] = '0.02'
        self.assertEqual(captured['unitPrice'], '0.012340')

    def test_unknown_price_is_not_invented(self):
        for value in (None, '', 'NaN', 'Infinity', '-1', True, 'invalid'):
            with self.subTest(value=value):
                self.assertIsNone(price_snapshot({'unitPrice': value}, 'now')['unitPrice'])

    def test_existing_snapshot_cannot_be_rewritten(self):
        old = {'priceSnapshot': price_snapshot({'id': 'o1', 'unitPrice': '0.1'}, 'now')}
        preserve_price_snapshot(old, {**old, 'amount': 150})
        for proposed in ({}, {'priceSnapshot': {'unitPrice': '0.2'}}):
            with self.subTest(proposed=proposed), self.assertRaises(ValueError):
                preserve_price_snapshot(old, proposed)

    def test_no_fabricated_legacy_price(self):
        with self.assertRaises(ValueError):
            preserve_price_snapshot({'amount': 10}, {'amount': 10, 'priceSnapshot': {}})
        preserve_price_snapshot({'amount': 10}, {'amount': 10})

    def test_due_delta_explicit_and_legacy(self):
        today = date(2026, 12, 14)
        self.assertEqual(due_delta({'date': '2026-01-01', 'dueDate': '2026-12-20'}, today), -6)
        self.assertEqual(due_delta({'dueDate': '2026-12-13T16:00:00Z'}, today), 0)
        self.assertEqual(due_delta({'date': '2026-11-13'}, today), 1)
        self.assertIsNone(due_delta({'date': '2026-11-13', 'dueDate': 'invalid'}, today))


if __name__ == '__main__':
    unittest.main()
