import unittest

from api.pricing import calculate_customer_quote, calculate_quote


class PricingTests(unittest.TestCase):
    def test_positive_half_yuan_matches_order_form(self):
        quote = calculate_quote({'width': 26, 'height': 18, 'quantity': 1125,
                                 'coatingType': 'PVA', 'machineType': 'BIG'})
        self.assertEqual(quote['finalPrice'], 1013)

    def test_historical_customer_dimensions_use_original_units_and_allow_rotation(self):
        payload = {'width': 200 / 30.3, 'height': 100 / 30.3, 'quantity': 1000, 'coatingType': 'PVA'}
        any_size = {'customer': '甲', 'unitPrice': 1}
        for unit, length, width in [('mm', 200, 100), (None, 200, 100), ('cm', 20, 10),
                                    ('in', 200 / 25.4, 100 / 25.4), ('台吋', 200 / 30.3, 100 / 30.3)]:
            with self.subTest(unit=unit):
                rule = {'customer': '甲', 'unitPrice': 3, 'sizeLength': length, 'sizeWidth': width, 'sizeUnit': unit}
                self.assertEqual(calculate_customer_quote(payload, {}, '甲', [any_size, rule])['finalPrice'], 3000)

    def test_example_formula(self):
        result = calculate_quote({
            'width': 26,
            'height': 18,
            'quantity': 1000,
            'coatingType': 'PVA',
            'machineType': 'BIG',
        })
        self.assertEqual(result['unitPrice'], 900)
        self.assertEqual(result['calculatedPrice'], 900)
        self.assertEqual(result['finalPrice'], 1000)
        self.assertTrue(result['minimumApplied'])
        self.assertEqual(result['pricingTier'], 'BIG')
        self.assertEqual(result['pricingMode'], 'ream')

    def test_small_tier_uses_per_sheet_price(self):
        result = calculate_quote({
            'width': 12,
            'height': 26,
            'quantity': 10,
            'coatingType': 'PVA',
            'machineType': 'SMALL',
        }, {'tierPrices': {'SMALL': {'PVA': 2}}})
        self.assertEqual(result['unitPrice'], 2)
        self.assertEqual(result['calculatedPrice'], 20)
        self.assertEqual(result['finalPrice'], 600)
        self.assertTrue(result['minimumApplied'])
        self.assertEqual(result['pricingMode'], 'sheet')

    def test_customer_price_overrides_base_price(self):
        result = calculate_quote({
            'width': 26,
            'height': 18,
            'quantity': 1000,
            'coatingType': 'PVB',
            'machineType': 'BIG',
        }, customer_unit_price=800)
        self.assertEqual(result['unitPrice'], 800)
        self.assertEqual(result['calculatedPrice'], 800)
        self.assertEqual(result['finalPrice'], 1000)

    def test_regular_tier_has_separate_ream_price(self):
        result = calculate_quote({
            'width': 20,
            'height': 20,
            'quantity': 1000,
            'coatingType': 'PVA',
            'machineType': 'REGULAR',
        })
        self.assertEqual(result['unitPrice'], 850)
        self.assertEqual(result['pricingTier'], 'REGULAR')
        self.assertEqual(result['pricingMode'], 'ream')
        self.assertEqual(result['finalPrice'], 800)

    def test_dimension_thresholds_can_classify_small_tier(self):
        result = calculate_quote({
            'width': 26,
            'height': 18,
            'quantity': 100,
            'coatingType': 'PVB',
        })
        self.assertEqual(result['pricingTier'], 'SMALL')
        self.assertEqual(result['pricingMode'], 'sheet')

    def test_dimension_thresholds_can_classify_regular_and_big_tiers(self):
        regular = calculate_quote({
            'width': 30,
            'height': 20,
            'quantity': 100,
            'coatingType': 'PVA',
        })
        big = calculate_quote({
            'width': 36,
            'height': 26,
            'quantity': 100,
            'coatingType': 'PVA',
        })
        self.assertEqual(regular['pricingTier'], 'REGULAR')
        self.assertEqual(regular['pricingMode'], 'ream')
        self.assertEqual(big['pricingTier'], 'BIG')

    def test_custom_dimension_thresholds_are_applied(self):
        result = calculate_quote({
            'width': 22,
            'height': 16,
            'quantity': 100,
            'coatingType': 'PVA',
        }, {'dimensionThresholds': {'small': {'shortMax': 16, 'longMax': 22}}})
        self.assertEqual(result['pricingTier'], 'SMALL')

    def test_custom_settings_are_applied(self):
        result = calculate_quote({
            'width': 10,
            'height': 10,
            'quantity': 1,
            'coatingType': 'PRESS',
            'machineType': 'BIG',
        }, {'minimumCharges': {'BIG': 1500}})
        self.assertEqual(result['finalPrice'], 1500)
        self.assertTrue(result['minimumApplied'])

    def test_decimal_half_rounding_matches_sheet_prices(self):
        base = {'width': 10, 'height': 10, 'quantity': 100, 'coatingType': 'PVA', 'machineType': 'SMALL'}
        legacy = calculate_quote(base, customer_unit_price='0.145', legacy_price=True)
        formula = calculate_quote(base, customer_unit_price='1.005')
        self.assertEqual(legacy['finalPrice'], 15)
        self.assertEqual(formula['calculatedPrice'], 101)
        self.assertEqual(formula['unitPrice'], 1.01)
