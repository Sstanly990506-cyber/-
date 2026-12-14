"""Full-repository regression tests; no production database is required."""
import unittest
from unittest.mock import patch

from api import records


class FinanceSummaryTests(unittest.TestCase):
    def test_complete_summary_not_limited_to_500(self):
        rows = {
            'orders': [{'status': '未完成'}] * 600 + [{'status': '已完成'}] * 10,
            'receivables': [{'amount': '1.25', 'received': '0.25'}] * 605,
            'payables': [{'amount': '10.50', 'paid': '5.25'}, {'amount': 1, 'paid': 2}],
            'inventory': [{'stock': 1, 'safetyStock': 1}, {'stock': 2, 'safetyStock': 1}],
        }
        with patch.object(records.storage, 'DATABASE_URL', ''), patch.object(records, 'ensure_record_storage'), patch.object(records, 'snapshot_entities', return_value=rows) as snapshot:
            result = records.report_summary()
        snapshot.assert_called_once_with(('orders', 'receivables', 'payables', 'inventory'))
        self.assertEqual(result, {'ok': True, 'summary': {
            'ordersLoaded': 610, 'pendingOrders': 600, 'receivableOutstanding': 605.0,
            'payableOutstanding': 5.25, 'lowInventory': 1,
        }})


if __name__ == '__main__':
    unittest.main()
