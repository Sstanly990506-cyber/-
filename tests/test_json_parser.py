import unittest

from api._common import parse_json_body


class JsonParserTests(unittest.TestCase):
    def test_rejects_nonfinite_numbers(self):
        for body in (b'{"x":NaN}', b'{"x":Infinity}', b'{"x":-Infinity}',
                     b'{"x":[1e400]}', b'{"x":-1e400}'):
            with self.subTest(body=body):
                self.assertIsNone(parse_json_body(body, 'application/json'))

    def test_preserves_valid_values_and_content_types(self):
        self.assertEqual(parse_json_body(b'{"x":1.25,"y":-1,"z":"NaN"}',
                                         'application/json; charset=utf-8'),
                         {'x': 1.25, 'y': -1, 'z': 'NaN'})
        self.assertEqual(parse_json_body(b'{"x":1e3}', 'application/vnd.sq+json'), {'x': 1000.0})

    def test_preserves_invalid_input_handling(self):
        self.assertIsNone(parse_json_body(b'{"x":1}', 'text/plain'))
        self.assertIsNone(parse_json_body(b'{', 'application/json'))
        self.assertIsNone(parse_json_body(b'\xff', 'application/json'))
