"""Legacy entry point delegates to the same guarded operation as the router."""
from http.server import BaseHTTPRequestHandler

from api._common import accept_body, get_bearer_token, json_response, read_json_body, run_service_operation
from api.service import ApiError, optimize_trip_payload


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if not accept_body(self):
            return
        data, status, timing = run_service_operation(
            optimize_trip_payload, ApiError, get_bearer_token(self.headers), read_json_body(self))
        json_response(self, status, data, server_timing=timing)
