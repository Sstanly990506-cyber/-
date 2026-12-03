"""Internal LINE queries share one deadline for optional AI work."""
import io
import json
import threading
import unittest
from unittest.mock import patch

from api import line_bot


class LineAILatencyTests(unittest.TestCase):
    def test_bound_internal_greeting_skips_model_and_order_search(self):
        destination = {'id': 'fixture', 'active': True, 'accessMode': 'internal'}
        with patch.object(line_bot, '_interpret_query_with_ai') as classify, \
                patch.object(line_bot, '_search_records') as search:
            reply = line_bot._build_reply_text('嗨！', 'fixture', destination=destination)
        self.assertIn('你好', reply)
        classify.assert_not_called()
        search.assert_not_called()

    def test_short_work_order_number_skips_model(self):
        with patch.object(line_bot, '_interpret_query_with_ai') as classify, \
                patch.object(line_bot, '_reply_orders', return_value='fixture order') as lookup:
            self.assertEqual(line_bot._build_query_reply('0074'), 'fixture order')
        classify.assert_not_called()
        lookup.assert_called_once_with('0074')

    def test_obvious_status_count_and_delivery_bypass_model(self):
        with patch.object(line_bot, '_interpret_query_with_ai') as classify, \
                patch.object(line_bot, '_reply_pending_orders', return_value='fixture pending') as pending, \
                patch.object(line_bot, '_reply_delivery_orders', return_value='fixture delivery') as delivery:
            self.assertEqual(line_bot._build_query_reply('請問目前未完成的工單有幾筆？'), 'fixture pending')
            self.assertEqual(line_bot._build_query_reply('明天有哪些要送'), 'fixture delivery')
        classify.assert_not_called()
        pending.assert_called_once_with('', '')
        delivery.assert_called_once_with('', 'tomorrow')

    def test_explicit_inventory_quantity_looks_up_the_material_without_model(self):
        with patch.object(line_bot, '_interpret_query_with_ai') as classify, \
                patch.object(line_bot, '_reply_inventory', return_value='fixture inventory') as inventory:
            self.assertEqual(line_bot._build_query_reply('庫存 薄膜還有多少？'), 'fixture inventory')
        classify.assert_not_called()
        inventory.assert_called_once_with('薄膜')

    def test_failed_grounded_question_classifies_only_once_and_avoids_partial_answer(self):
        with patch.object(line_bot, '_interpret_query_with_ai', return_value=None) as classify, \
                patch.object(line_bot, '_reply_pending_orders') as partial:
            reply = line_bot._build_query_reply('哪個客戶欠最多而且還有未完成工單？')
        self.assertIn('來不及核對完整資料', reply)
        classify.assert_called_once()
        partial.assert_not_called()

    def test_vague_query_classifies_only_once(self):
        with patch.object(line_bot, '_interpret_query_with_ai', return_value={'intent': 'inventory', 'keyword': '薄膜'}) as classify, \
                patch.object(line_bot, '_reply_inventory', return_value='fixture inventory') as inventory:
            reply = line_bot._build_query_reply('幫我看看那批薄膜還有多少可用')
        self.assertEqual(reply, 'fixture inventory')
        classify.assert_called_once()
        inventory.assert_called_once_with('薄膜')

    def test_worker_wait_is_bounded_even_if_request_never_responds_promptly(self):
        release = threading.Event()
        worker_finished = threading.Event()

        def classify(_):
            try:
                release.wait(timeout=2)
                return {'intent': 'inventory', 'keyword': '薄膜'}
            finally:
                worker_finished.set()

        with patch.object(line_bot, 'LINE_AI_REPLY_SECONDS', 0.075), \
                patch.object(line_bot, '_interpret_query_with_ai', side_effect=classify), \
                patch.object(line_bot, '_execute_ai_query_plan') as execute:
            try:
                reply = line_bot._build_query_reply('哪個客戶欠最多而且還有未完成工單？')
                self.assertFalse(worker_finished.is_set())
                self.assertIn('來不及核對完整資料', reply)
            finally:
                release.set()
                worker_finished.wait(timeout=2)
            execute.assert_not_called()

    def test_model_stages_share_remaining_network_timeout(self):
        responses = [
            {'output_text': json.dumps({'intent': 'general', 'entities': ['orders']})},
            {'output_text': '已查到。'},
        ]
        timeouts = []

        def urlopen(req, timeout):
            timeouts.append(timeout)
            return io.BytesIO(json.dumps(responses.pop(0)).encode())

        reset = line_bot._line_ai_deadline.set(105)
        try:
            with patch.dict('os.environ', {'OPENAI_API_KEY': 'unit-test-placeholder'}), \
                    patch.object(line_bot.time, 'monotonic', side_effect=[100, 100.5, 104]), \
                    patch.object(line_bot.urllib.request, 'urlopen', side_effect=urlopen), \
                    patch.object(line_bot, '_collect_website_context', return_value={'orders': {'count': 1}}):
                plan = line_bot._interpret_query_with_ai('問題')
                self.assertEqual(line_bot._reply_grounded_website_question('問題', plan), '已查到。')
        finally:
            line_bot._line_ai_deadline.reset(reset)
        self.assertEqual(timeouts, [5, 1])
