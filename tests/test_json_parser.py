import unittest

from api._common import parse_json_body, parse_record_version


class JsonParserTests(unittest.TestCase):
    def test_exact_record_versions(self):
        for value in (True, False, 1.0, 1.5, '1.0', '1e3', '', None, -1, 2**63, 10**400, [], {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_record_version(value)
        for value, expected in ((0,0),(1,1),('123',123),(' 123 ',123),(2**63-1,2**63-1)):
            self.assertEqual(parse_record_version(value),expected)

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
