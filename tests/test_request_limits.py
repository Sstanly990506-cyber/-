import http.client
import threading
import unittest
from http.server import HTTPServer
from unittest.mock import patch

from api._common import body_limit
from api.http_server import AppRequestHandler
from api.trips.optimize import handler
from api_server import app


class RequestTests(unittest.TestCase):
    def post(self, entry, length):
        with HTTPServer(('127.0.0.1', 0),entry) as server:
            t = threading.Thread(target=server.handle_request, daemon=True)
            t.start()
            client = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                client.request('POST','/api/trips/optimize',b'{}',{'Content-Length':str(length),'Content-Type':'application/json'})
                return client.getresponse().status
            finally:
                client.close()
                t.join(3)

    def test_limits(self):
        size = body_limit('/api/trips/optimize') + 1
        for entry in (handler, AppRequestHandler):
            self.assertEqual(self.post(entry,size),413)
        self.assertEqual(app.test_client().post('/api/trips/optimize',data=b'x'*size).status_code,413)

    @patch('api.service.verify_session_token',return_value=None)
    @patch('api.service.optimize_trip')
    def test_legacy_denied_before_routing(self, optimize, verify):
        self.assertEqual(self.post(handler,2),401)
        optimize.assert_not_called()
