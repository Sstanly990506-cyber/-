from contextvars import ContextVar
from pathlib import Path
import json
import math
import logging
import time
import uuid
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def parse_record_version(value):
    """Accept exact integer versions and legacy decimal query strings, never coercions."""
    if type(value) is str:
        value = value.strip()
        if not value.isascii() or not value.isdecimal() or len(value) > 19:
            raise ValueError('invalid record version')
        value = int(value)
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError('invalid record version')
    return value


def _reject_json_constant(value):
    raise ValueError('Non-standard JSON constant')


def _finite_json_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('JSON number out of range')
    return number


def parse_json_body(raw, content_type):
    mimetype = (content_type or '').split(';', 1)[0].strip().lower()
    if mimetype != 'application/json' and not (mimetype.startswith('application/') and mimetype.endswith('+json')):
        return None
    try:
        return json.loads(raw, parse_constant=_reject_json_constant, parse_float=_finite_json_float)
    except (UnicodeError, ValueError, RecursionError):
        return None


def read_json_body(handler):
    try:
        length = int(handler.headers.get('Content-Length') or 0)
    except ValueError:
        return None
    raw = handler.rfile.read(length) if length > 0 else b''
    return parse_json_body(raw, handler.headers.get('Content-Type'))


def api_response_headers(path):
    if path.startswith('/api/') or path in {'/state', '/users', '/health', '/trips/optimize', '/trips/execute'}:
        return {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
    return {}


def json_response(handler, status, payload, *, server_timing=None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    if server_timing:
        handler.send_header('Server-Timing', server_timing)
    handler.end_headers()
    handler.wfile.write(body)


def get_bearer_token(headers):
    value = headers.get("Authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return ""
    return token.strip()


def discard_small_rejected_body(handler):
    """Avoid Windows TCP resets hiding 4xx responses when a small body is pending.

    Never parse, store or log rejected content. Do not drain unbounded/chunked input.
    """
    if getattr(handler, '_body_read', False) or handler.headers.get('Transfer-Encoding'):
        return
    lengths = handler.headers.get_all('Content-Length') or ['0']
    previous = handler.connection.gettimeout()
    try:
        size = int(lengths[0])
        if len(lengths) == 1 and 0 < size <= 16384:
            handler.connection.settimeout(1)
            handler.rfile.read(size)
            handler._body_read = True
    except (ValueError, OSError):
        pass
    finally:
        handler.connection.settimeout(previous)


def unexpected_error_response():
    reference = uuid.uuid4().hex[:12]
    logging.getLogger(__name__).exception('Unhandled API error [%s]', reference)
    return {'ok': False, 'error': '系統暫時無法完成操作。', 'code': 'internal_error', 'reference': reference}


_request_stages = ContextVar('request_stages', default=None)


def record_stage(name, started):
    stages = _request_stages.get()
    if stages is not None:
        stages.append(f'{name};dur={(time.perf_counter() - started) * 1000:.1f}')


def run_service_operation(operation, error_type, *args):
    started = time.perf_counter()
    status = 500
    stages = []
    context = _request_stages.set(stages)
    try:
        payload = operation(*args)
        status = 200
    except error_type as error:
        status = error.status
        payload = error.payload
    except Exception:
        payload = unexpected_error_response()
    finally:
        _request_stages.reset(context)
    elapsed = (time.perf_counter() - started) * 1000
    if elapsed >= 500:
        logging.getLogger(__name__).info('API timing operation=%s status=%d elapsed_ms=%d',
                                         getattr(operation, '__name__', 'unknown'), status, elapsed)
    return payload, status, ', '.join([f'app;dur={elapsed:.1f}', *stages])


def body_limit(path):
    if path in ('/api/admin/restore-preview', '/api/admin/restore'):
        return 64 * 1024 * 1024
    if path in ('/api/admin/import-customers', '/api/inventory/import', '/api/logs/audits/import'):
        return 8 * 1024 * 1024
    if path == '/api/orders/recognize':
        return 4 * 1024 * 1024
    return 2 * 1024 * 1024


def accept_body(handler):
    from urllib.parse import urlsplit
    lengths = handler.headers.get_all('Content-Length') or ['0']
    raw = lengths[0]
    if handler.headers.get('Transfer-Encoding') or len(lengths) != 1 or not (
            raw.isascii() and raw.isdigit() and len(raw) <= 16):
        status = 400
    elif int(raw) > body_limit(urlsplit(handler.path).path):
        status = 413
    else:
        return True
    handler.close_connection = True
    json_response(handler, status, {'ok': False, 'error': '請求內容過大' if status == 413 else '無效的請求長度'})
    return False
