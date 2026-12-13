"""Shared quote fixtures also executed by the JavaScript test runner."""
import json
import unittest
from pathlib import Path

from api.pricing import _rule_size_tai, calculate_customer_quote


class PricingParityTests(unittest.TestCase):
    def test_shared_quote_fixtures(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures' / 'pricing_parity.json').read_text(encoding='utf-8'))
        for case in fixtures:
            with self.subTest(case=case['name']):
                order = case['order']
                payload = {'width': _rule_size_tai(order, 'sizeWidth'),
                           'height': _rule_size_tai(order, 'sizeLength'),
                           'quantity': order['sheetCount'], 'coatingType': order['glossType'],
                           'machineType': order.get('machineType')}
                args = (payload, case.get('rules', {}), order.get('billingCustomer', '').strip().lower(),
                        case.get('priceRules', []))
                if case['expected'] is None:
                    with self.assertRaises(ValueError):
                        calculate_customer_quote(*args)
                else:
                    self.assertEqual(calculate_customer_quote(*args), case['expected'])

    def test_customer_quote_rejects_malformed_dimensions(self):
        for width in ([], {}, True, 10**400, 'not-a-number', float('inf')):
            with self.subTest(width=width), self.assertRaises(ValueError):
                calculate_customer_quote({'width': width, 'height': 20, 'quantity': 100, 'coatingType': 'PVA'},
                                         {}, 'fixture', [])
