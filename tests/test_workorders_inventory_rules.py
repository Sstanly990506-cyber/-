import unittest
from decimal import Decimal

from api.inventory_quantities import quantity, converted_quantities, replenish_quantity, difference
from api.inventory_ledger import local_movement
from api.order_status import validate_order_status


class InventoryRuleTests(unittest.TestCase):
    def test_quantity_rejects_invalid_and_unsafe_numbers(self):
        for bad in (-1, True, None, '1.25', float('inf'), float('nan'), 2**53, 1e-100):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                quantity(bad)
        self.assertEqual(quantity(0.1), Decimal('0.1'))
        self.assertEqual(quantity(2**53 - 1), Decimal(2**53 - 1))

    def test_exact_unit_conversions_and_threshold(self):
        for source, target, stock, safety, expected in (
            ('kg', 'g', 2.5, 0.25, (2500, 250)),
            ('mL', 'L', 1500, 100, (1.5, 0.1)),
            ('m', 'cm', 2, 0.3, (200, 30)),
            ('公斤', 'kg', 2, 1, (2, 1)),
        ):
            with self.subTest(source=source, target=target):
                result = converted_quantities(dict(unit=source, stock=stock, safetyStock=safety), target)
                self.assertEqual((result['stock'], result['safetyStock']), expected)

    def test_incompatible_and_lossy_conversion(self):
        for source, target, stock in (('kg', 'L', 1), ('桶', 'kg', 1), ('kg', 'g', 2**53 - 1)):
            with self.subTest(source=source, target=target), self.assertRaises(ValueError):
                converted_quantities(dict(unit=source, stock=stock, safetyStock=0), target)
        self.assertEqual(converted_quantities(dict(unit='桶', stock=0, safetyStock=0), 'kg'),
                         {'stock': 0, 'safetyStock': 0})

    def test_replenishment_decimal_difference(self):
        self.assertEqual(replenish_quantity({'stock': 0.1, 'safetyStock': 0.3}), '0.2')
        self.assertEqual(replenish_quantity({'stock': 10, 'safetyStock': 3}), '0')
        self.assertEqual(difference(Decimal('1'), Decimal('1e-99')), Decimal('0.' + '9' * 99))

    def test_local_history_keeps_old_snapshots_and_ignores_note_only(self):
        first = local_movement(None, dict(data={'stock': 1, 'unit': 'kg'}, updatedAt=1, deleted=False), 'one')
        second = local_movement(first, dict(data={'stock': 2, 'unit': 'kg'}, updatedAt=2, deleted=False), 'two')
        third = local_movement(second, dict(data={'stock': 2, 'unit': 'kg', 'note': 'a'}, updatedAt=3, deleted=False))
        fourth = local_movement(third, dict(data=third['data'], updatedAt=4, deleted=True))
        fifth = local_movement(fourth, dict(data={'stock': 1, 'unit': 'kg'}, updatedAt=5, deleted=False))
        self.assertEqual([row['movementId'] for row in fifth['inventoryHistory']], [1, 2, 4, 5])
        self.assertEqual(first['inventoryHistory'][0]['after']['stock'], 1)
        self.assertEqual(second['inventoryHistory'][-1]['actor'], 'two')
        self.assertTrue(fourth['inventoryHistory'][-1]['after']['deleted'])


class OrderStatusRuleTests(unittest.TestCase):
    def test_default_and_legacy_alias(self):
        for value, expected in ((None, '未完成'), ('完成', '已完成'), ('已出貨', '已送出')):
            row = {'status': value}
            validate_order_status(row, {})
            self.assertEqual(row['status'], expected)

    def test_allowed_transitions(self):
        for old, new in (('未完成','已送出'), ('已完成','未完成'), ('已送出','未完成'), ('已取消','未完成')):
            validate_order_status({'status': new}, {'status': old})

    def test_invalid_transitions_and_unknown_new_values(self):
        for old, new in (('已送出','已完成'), ('已取消','已送出'), ('未完成','ERROR'), ('未完成',True)):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                validate_order_status({'status': new}, {'status': old})

    def test_legacy_preservation_and_controlled_revert(self):
        validate_order_status({'status':'historic'}, {'status':'historic'})
        validate_order_status({'status':'已完成'}, {'status':'已送出'}, historical_revert=True)


if __name__ == '__main__':
    unittest.main()
