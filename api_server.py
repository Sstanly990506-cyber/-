#!/usr/bin/env python3
import errno
import socket
import os

from api._common import api_response_headers, body_size_limit, get_bearer_token, parse_json_body, run_service_operation, unexpected_error_response
from api.http_server import create_server, is_blocked_static_path
from api.routes import GET_ROUTES, POST_ROUTES, resolve_get_route, resolve_post_route
from api.line_bot import LineBotError, handle_line_webhook
from api.service import ApiError, delete_entity_payload, get_order_payload, list_entity_payload, upsert_entity_payload
from api.storage import BASE_DIR, DATABASE_URL, LOCAL_STATE_PATH, ensure_storage, get_storage_mode
from api import local_ai
from api import remember_session

if os.environ.get('VERCEL') == '1':
    local_ai.configure_production()

try:
    from flask import Flask, abort, jsonify, request, send_from_directory
except ImportError:
    Flask = None
    abort = jsonify = request = send_from_directory = None


app = Flask(__name__, static_folder=None) if Flask is not None else None


def get_lan_ips():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, family=socket.AF_INET):
            if not info[4][0].startswith('127.'):
                ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ips)


if app is not None:
    @app.errorhandler(413)
    def oversized_request(_error):
        return jsonify({'ok': False, 'error': '請求資料超過大小限制。'}), 413

    @app.before_request
    def enforce_body_limit():
        if request.method in {'POST', 'PUT', 'PATCH'}:
            limit = body_size_limit(request.path)
            request.max_content_length = limit
            if request.content_length is not None and request.content_length > limit:
                return oversized_request(None)

    @app.before_request
    def protect_local_assistant():
        if request.path.startswith('/api/local-ai/'):
            try:
                local_ai.validate_request(request.remote_addr, request.host, request.headers.get('Origin', ''), int(request.environ.get('SERVER_PORT', 80)), request.method, request.content_type or '', request.content_length or 0)
            except ApiError as err:
                return jsonify(err.payload), err.status
            if request.headers.get('Transfer-Encoding'):
                return jsonify({'ok': False, 'error': '不支援串流請求。'}), 400

    @app.after_request
    def private_api_response(response):
        response.headers.update(api_response_headers(request.path))
        return response

    def bearer_token():
        return get_bearer_token(request.headers)

    def json_body():
        return parse_json_body(request.get_data(), request.content_type)

    def service_response(operation, *args):
        payload, status, timing = run_service_operation(operation, ApiError, *args)
        response = jsonify(payload)
        response.headers['Server-Timing'] = timing
        return response, status

    @app.get('/api/live')
    def live_changes():
        from api import realtime
        from api.service import require_account
        if not realtime.enabled():
            return '', 204
        try:
            require_account(bearer_token())
        except ApiError as err:
            return jsonify(err.payload), err.status
        return app.response_class(realtime.stream(), mimetype='text/event-stream',
                                  headers={'X-Accel-Buffering':'no','Cache-Control':'no-store'})

    @app.post('/api/session/remember')
    def remember_browser_session():
        try:
            remember_session.validate_same_origin(request.headers)
            result, cookie = remember_session.remember_request(bearer_token(), json_body(), request.remote_addr or 'unknown')
            response = jsonify(result)
            response.headers.add('Set-Cookie', cookie)
            response.headers['Cache-Control'] = 'no-store'
            return response
        except ApiError as err:
            return jsonify(err.payload), err.status

    @app.get('/api/session/restore')
    def restore_browser_session():
        try:
            token = request.cookies.get(remember_session.COOKIE_NAME, '')
            response = jsonify(remember_session.restore(token, verify_only=request.args.get('verify') == '1'))
            response.headers['Cache-Control'] = 'no-store'
            return response
        except ApiError as err:
            response = jsonify(err.payload)
            response.headers['Cache-Control'] = 'no-store'
            response.headers.add('Set-Cookie', remember_session.clear_cookie_header())
            return response, err.status

    @app.post('/api/session/logout')
    def clear_browser_session():
        try:
            remember_session.validate_same_origin(request.headers)
            result, cookie = remember_session.logout(bearer_token(), request.cookies.get(remember_session.COOKIE_NAME, ''))
            response = jsonify(result)
            response.headers.add('Set-Cookie', cookie)
            response.headers['Cache-Control'] = 'no-store'
            return response
        except ApiError as err:
            return jsonify(err.payload), err.status

    @app.post('/api/line/webhook')
    def line_webhook():
        try:
            payload = handle_line_webhook(
                request.get_data(cache=False),
                request.headers.get('X-Line-Signature', ''),
            )
            return jsonify(payload)
        except LineBotError as err:
            return jsonify({'ok': False, 'error': str(err)}), err.status
        except Exception:
            return jsonify(unexpected_error_response()), 500

    def route_endpoint(prefix, route_path):
        safe = route_path.strip('/').replace('/', '_').replace('-', '_') or 'root'
        return f'{prefix}_{safe}'

    def route_response(route):
        if not route:
            abort(404)
        operation, args = route
        return service_response(operation, *args)

    for route_path in GET_ROUTES:
        app.add_url_rule(
            route_path,
            route_endpoint('get', route_path),
            lambda route_path=route_path: route_response(
                resolve_get_route(route_path, bearer_token(), request.args, request.headers.get('X-Sanqing-Approval', ''))
            ),
        )

    for route_path in POST_ROUTES:
        app.add_url_rule(
            route_path,
            route_endpoint('post', route_path),
            lambda route_path=route_path: route_response(
                resolve_post_route(route_path, bearer_token(), json_body(), request.remote_addr or 'unknown', request.headers.get('X-Sanqing-Approval', ''))
            ),
            methods=['POST'],
        )

    @app.get('/api/data/<entity>')
    def list_entity(entity):
        return service_response(
            list_entity_payload,
            bearer_token(),
            entity,
            request.args.get('page', 1),
            request.args.get('pageSize', 100),
            request.args.get('q', ''),
            request.args.get('status', ''),
            request.args.get('sort', ''),
            request.args.get('afterTick', ''),
            request.args.get('afterId', ''),
            request.args.get('customerRole', ''), request.args.get('exactName', ''),
        )

    @app.get('/api/data/orders/<record_id>')
    def get_order(record_id):
        return service_response(get_order_payload, bearer_token(), record_id)

    @app.put('/api/data/<entity>/<record_id>')
    def put_entity(entity, record_id):
        return service_response(
            upsert_entity_payload,
            bearer_token(),
            entity,
            record_id,
            json_body(),
        )

    @app.delete('/api/data/<entity>/<record_id>')
    def remove_entity(entity, record_id):
        return service_response(delete_entity_payload, bearer_token(), entity, record_id, request.args.get('expectedVersion'), True)

    @app.get('/')
    def index():
        return send_from_directory(BASE_DIR, 'index.html')

    @app.get('/<path:path>')
    def static_files(path):
        if path.startswith('api/'):
            abort(404)
        if is_blocked_static_path(path):
            abort(403)
        return send_from_directory(BASE_DIR, path)


def _resolve_port(host, preferred_port, max_tries=20):
    for candidate in range(preferred_port, preferred_port + max_tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind((host, candidate))
                return candidate
            except OSError as err:
                if err.errno != errno.EADDRINUSE:
                    raise
    raise SystemExit(f'[ERROR] No free port found starting at {preferred_port}')


def run_server(host, port):
    actual_port = _resolve_port(host, port)
    ensure_storage()
    print(f'[INFO] centralized storage: {get_storage_mode()}')
    if not DATABASE_URL:
        print(f'[INFO] local data file: {LOCAL_STATE_PATH}')
    print(f'[INFO] server running: http://{host}:{actual_port}')
    if host == '0.0.0.0':
        for ip in get_lan_ips():
            print(f'       http://{ip}:{actual_port}')
    if app is not None:
        app.run(host=host, port=actual_port, use_reloader=False)
        return
    server = create_server(host, actual_port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=4173)
    args = parser.parse_args()
    run_server(args.host, args.port)
