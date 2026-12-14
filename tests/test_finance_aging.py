from datetime import date, timedelta
from decimal import Decimal
import unittest

from api.finance_aging import aging_fields
from api.finance_amounts import outstanding_balance


class FinanceAgingTests(unittest.TestCase):
    today = date(2026, 12, 14)

    def test_due_date_boundaries(self):
        for days, expected in [
            (-1, 'not_due'), (0, 'not_due'), (1, '1_30'),
            (30, '1_30'), (31, '31_60'), (60, '31_60'),
            (61, '61_90'), (90, '61_90'), (91, 'over_90'),
        ]:
            with self.subTest(days=days):
                row = {'remain': Decimal('12.34'), 'date': '2026-01-01',
                       'dueDate': (self.today - timedelta(days=days)).isoformat()}
                self.assertEqual(aging_fields(row, self.today),
                                 {'overdueDays': max(0, days), 'agingBucket': expected})

    def test_legacy_terms(self):
        row = {'remain': Decimal('1'), 'date': '2026-10-30'}
        self.assertEqual(aging_fields(row, self.today, 30),
                         {'overdueDays': 15, 'agingBucket': '1_30'})
        self.assertEqual(aging_fields(row, self.today, 60)['agingBucket'], 'not_due')

    def test_taipei_date(self):
        row = {'remain': Decimal('1'), 'dueDate': '2026-12-13T16:00:00Z'}
        self.assertEqual(aging_fields(row, self.today)['overdueDays'], 0)

    def test_unknown_settled_and_review(self):
        row = {'remain': Decimal('1'), 'date': '2026-01-01', 'dueDate': 'invalid'}
        self.assertEqual(aging_fields(row, self.today)['agingBucket'], 'unknown')
        self.assertEqual(aging_fields({'remain': Decimal('1')}, self.today)['agingBucket'], 'unknown')
        self.assertEqual(aging_fields({**row, 'remain': Decimal('0')}, self.today)['agingBucket'], 'settled')
        self.assertEqual(aging_fields({**row, 'needsReview': True}, self.today)['agingBucket'], 'review')

    def test_decimal_summary(self):
        rows = [{'amount': '0.3', 'received': '0.1'},
                {'amount': '0.2', 'received': '0.1'},
                {'amount': '0.1', 'received': '0.2'}]
        self.assertEqual(outstanding_balance(rows, 'received'), 0.3)


if __name__ == '__main__':
    unittest.main()
