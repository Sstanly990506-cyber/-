import unittest
from tools.measure_mobile_login import percentiles


class MobileBenchmarkSummaryTests(unittest.TestCase):
    def test_percentiles_use_nearest_rank(self):
        self.assertEqual(percentiles(list(range(100,0,-1))), {'p50':50,'p95':95,'p99':99})
        self.assertEqual(percentiles([5]), {'p50':5,'p95':5,'p99':5})

    def test_empty_samples_are_rejected(self):
        with self.assertRaises(ValueError):
            percentiles([])


if __name__ == '__main__':
    unittest.main()
