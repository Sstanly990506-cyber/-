import unittest

from api.line_commands import parse_customer_order_query
from api.line_order_messages import _customer_order_choices


class LineItemPageTests(unittest.TestCase):
    def test_button_request_keeps_keyword_status_and_page(self):
        request = parse_customer_order_query('@三青 品名查詢 玉米１０２６０２ [已送出] 第2頁', '甲公司')
        self.assertEqual((request.action, request.term, request.status, request.page),
                         ('item_page', '玉米102602', '已送出', 2))
        all_status = parse_customer_order_query('品名查詢 玉米 [全部] 第1頁', '甲公司')
        self.assertEqual((all_status.action, all_status.status), ('item_page', ''))
        ordinary = parse_customer_order_query('已送出工單 第2頁', '甲公司')
        self.assertEqual((ordinary.action, ordinary.status, ordinary.page), ('list', '已送出', 2))

    def test_item_paging_keeps_choice_ids_and_scope_metadata(self):
        rows = [{'id': 'x', 'orderNumber': '001', 'itemName': '玉米', 'status': '已完成'}]
        reply = _customer_order_choices(rows, '品名搜尋', status='已完成', page=2, pages=3,
                                        more=True, item_keyword='玉米')
        self.assertEqual((reply.item_keyword, reply.status, reply.page, reply.pages),
                         ('玉米', '已完成', 2, 3))
        self.assertEqual(reply.order_ids, ('x',))
        self.assertIn('下一頁', reply)


if __name__ == '__main__':
    unittest.main()
