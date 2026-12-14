"""Security regressions for malformed credentials and error-log privacy."""
import hashlib
import hmac
import unittest
from unittest.mock import patch

from api import storage
from api._common import unexpected_error_response


class SecurityInputTests(unittest.TestCase):
    def test_malformed_tokens_are_rejected_before_account_lookup(self):
        inputs = (None, 42, {}, '', '.', 'é.' + 'a' * 43,
                  'a.' + 'é' * 43, 'a.b.c', 'a.' + 'a' * 42,
                  'a' * 16385 + '.' + 'a' * 43)
        with patch.object(storage, '_session_user') as lookup:
            for token in inputs:
                with self.subTest(token_type=type(token).__name__):
                    self.assertIsNone(storage.verify_session_token(token))
            lookup.assert_not_called()

    def test_signed_non_object_payload_is_rejected(self):
        body = storage._b64url_encode(b'[]')
        signature = storage._b64url_encode(hmac.new(
            storage.SESSION_SECRET.encode('utf-8'), body.encode('ascii'),
            hashlib.sha256).digest())
        with patch.object(storage, '_session_user') as lookup:
            self.assertIsNone(storage.verify_session_token(body + '.' + signature))
            lookup.assert_not_called()

    def test_unexpected_error_does_not_log_exception_content(self):
        marker = 'synthetic-sensitive-value-for-test'
        with self.assertLogs('api._common', level='ERROR') as captured:
            try:
                raise RuntimeError(marker)
            except RuntimeError:
                response = unexpected_error_response()
        self.assertEqual(response['code'], 'internal_error')
        self.assertIn(response['reference'], captured.output[0])
        self.assertNotIn(marker, '\n'.join(captured.output))
        self.assertNotIn(marker, str(response))
        self.assertIsNone(captured.records[0].exc_info)

    def test_oversized_photo_request_rejected_before_processing(self):
        from api_server import app
        response = app.test_client().post('/api/orders/recognize', data=b'x' * (4 * 1024 * 1024 + 1), content_type='application/json')
        self.assertEqual(response.status_code, 413)
        self.assertFalse(response.get_json()['ok'])
