import mimetypes
from functools import partial
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,unquote,urlparse
from api._common import api_response_headers,body_size_limit,get_bearer_token,json_response,read_json_body,discard_small_rejected_body,run_service_operation,unexpected_error_response
from api.line_bot import LineBotError,handle_line_webhook
from api.routes import resolve_get_route,resolve_post_route
from api.service import ApiError,delete_entity_payload,get_order_payload,list_entity_payload,upsert_entity_payload
from api.storage import BASE_DIR
from api import local_ai
from api import remember_session
import json
SENSITIVE_SUFFIXES={'.db','.sqlite','.sqlite3','.py','.bat','.ps1','.sh','.cmd','.pem','.key'};BLOCKED_PATH_PARTS={'data'};PUBLIC_ROOT=Path(BASE_DIR).resolve()
def is_sensitive_path(path):return any(path.split('?',1)[0].lower().endswith(s) for s in SENSITIVE_SUFFIXES)
def is_blocked_static_path(path):
    c=Path(path);parts=[p.lower() for p in c.parts if p not in {'','.'}];return c.is_absolute() or '..' in parts or any(p in BLOCKED_PATH_PARTS or p.startswith('.') or p in {'runtime','private','index','credentials.json','secrets.json','users.json'} for p in parts) or is_sensitive_path(path)
def resolve_public_file(rel):
    if is_blocked_static_path(rel):return None
    f=(PUBLIC_ROOT/rel).resolve()
    try:f.relative_to(PUBLIC_ROOT)
    except ValueError:return None
    return f
class AppRequestHandler(BaseHTTPRequestHandler):
    server_version='GlossApp/2.0'
    def end_headers(self):
        headers = {'X-Content-Type-Options': 'nosniff', **api_response_headers(urlparse(getattr(self, 'path', '')).path)}
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Referrer-Policy', 'no-referrer')
        if local_ai.DEMO:
            self.send_header('Content-Security-Policy', "default-src 'self'; connect-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-ancestors 'none'; form-action 'self'; base-uri 'self'")
        super().end_headers()
    def local_ai_guard(self):
        if not self.path.startswith('/api/local-ai/') and not local_ai.DEMO:return True
        try:
            local_ai.validate_request(self.client_address[0], self.headers.get('Host', ''), self.headers.get('Origin', ''), self.server.server_address[1], self.command, self.headers.get('Content-Type', ''), self.headers.get('Content-Length', '0'))
            if self.headers.get('Transfer-Encoding'):raise ApiError('不支援串流請求。',400)
            if local_ai.DEMO:
                path=urlparse(self.path).path
                if path.startswith('/api/') and not (path.startswith('/api/local-ai/') or self.command=='GET' and (path in {'/api/health','/api/bootstrap','/api/dashboard','/api/changes','/api/reports/summary'} or path.startswith('/api/data/'))):
                    raise ApiError('假資料示範只開放查詢與 AI 備註確認；其餘功能請回原網站操作。',403)
            return True
        except ApiError as err:
            self.close_connection=True
            discard_small_rejected_body(self)
            json_response(self,err.status,err.payload);return False
    def log_message(self,format,*args):return
    def send_service_response(self,op,*args):
        payload, status, timing = run_service_operation(op, ApiError, *args)
        json_response(self, status, payload, server_timing=timing)
    def session_response(self,status,payload,cookie=None):
        body=json.dumps(payload,ensure_ascii=False).encode('utf-8')
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        if cookie:self.send_header('Set-Cookie',cookie)
        self.end_headers();self.wfile.write(body)
    def do_GET(self):
        if not self.local_ai_guard():return
        p=urlparse(self.path);path=p.path or '/';q=parse_qs(p.query);token=get_bearer_token(self.headers)
        if path=='/api/session/restore':
            try:self.session_response(200,remember_session.restore(remember_session.read_cookie(self.headers.get('Cookie')), verify_only=q.get('verify') == ['1']))
            except ApiError as err:self.session_response(err.status,err.payload,remember_session.clear_cookie_header())
            except Exception:self.session_response(500,unexpected_error_response())
            return
        route=resolve_get_route(path,token,q,self.headers.get('X-Sanqing-Approval',''))
        if route:
            op,args=route;self.send_service_response(op,*args)
        elif path.startswith('/api/data/orders/') and len(path.split('/')) == 5:
            self.send_service_response(get_order_payload,token,unquote(path.split('/')[4]))
        elif path.startswith('/api/data/'):
            entity = path.split('/')[3]
            self.send_service_response(list_entity_payload, token, entity, q.get('page', ['1'])[0],
                                       q.get('pageSize', ['100'])[0], q.get('q', [''])[0],
                                       q.get('status', [''])[0], q.get('sort', [''])[0],
                                       q.get('afterTick', [''])[0], q.get('afterId', [''])[0],
                                       q.get('customerRole', [''])[0], q.get('exactName', [''])[0])
        elif path=='/':self.serve_file('index.html')
        else:
            rel=unquote(path.lstrip('/'))
            if rel.startswith('api/'):self.send_error(404)
            elif is_blocked_static_path(rel):self.send_error(403)
            else:self.serve_file(rel)
    def body_guard(self):
        lengths = self.headers.get_all('Content-Length') or ['0']
        try:
            if self.headers.get('Transfer-Encoding') or len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                raise ValueError()
            size = int(lengths[0])
        except ValueError:
            self.close_connection = True
            json_response(self, 400, {'ok': False, 'error': '無效的請求長度。'})
            return False
        if size > body_size_limit(urlparse(self.path).path):
            self.close_connection = True
            json_response(self, 413, {'ok': False, 'error': '請求資料超過大小限制。'})
            return False
        return True

    def do_POST(self):
        if not self.body_guard() or not self.local_ai_guard():return
        path=urlparse(self.path).path or '/';token=get_bearer_token(self.headers)
        if path in ('/api/session/remember','/api/session/logout'):
            body = read_json_body(self)
            try:
                remember_session.validate_same_origin(self.headers)
                if path.endswith('/remember'):
                    result, cookie = remember_session.remember_request(token, body, self.client_address[0])
                else:
                    result, cookie = remember_session.logout(token, remember_session.read_cookie(self.headers.get('Cookie')))
                self.session_response(200, result, cookie)
            except ApiError as err:self.session_response(err.status,err.payload)
            except Exception:self.session_response(500,unexpected_error_response())
            return
        if path=='/api/line/webhook':
            length=int(self.headers.get('Content-Length') or 0);body=self.rfile.read(length) if length else b''
            try:json_response(self,200,handle_line_webhook(body,self.headers.get('X-Line-Signature','')))
            except LineBotError as err:json_response(self,err.status,{'ok':False,'error':str(err)})
            except Exception:json_response(self,500,unexpected_error_response())
            return
        route=resolve_post_route(path,token,read_json_body(self),self.client_address[0],self.headers.get('X-Sanqing-Approval',''))
        if route:
            op,args=route;self.send_service_response(op,*args)
        else:self.send_error(404)
    def do_PUT(self):
        if not self.body_guard() or not self.local_ai_guard():return
        parts=urlparse(self.path).path.split('/');token=get_bearer_token(self.headers)
        if len(parts)>=5 and parts[1:3]==['api','data']:self.send_service_response(upsert_entity_payload,token,parts[3],unquote('/'.join(parts[4:])),read_json_body(self))
        else:self.send_error(404)
    def do_DELETE(self):
        if not self.local_ai_guard():return
        parts=urlparse(self.path).path.split('/');token=get_bearer_token(self.headers)
        if len(parts)>=5 and parts[1:3]==['api','data']:self.send_service_response(delete_entity_payload,token,parts[3],unquote('/'.join(parts[4:])),parse_qs(urlparse(self.path).query).get('expectedVersion',[None])[0],True)
        else:self.send_error(404)
    def serve_file(self,rel):
        f=resolve_public_file(rel)
        if f is None:self.send_error(403);return
        if not f.exists() or not f.is_file():self.send_error(404);return
        body=f.read_bytes();ctype=mimetypes.guess_type(str(f))[0] or 'application/octet-stream';self.send_response(200);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
def create_server(host,port):return ThreadingHTTPServer((host,port),partial(AppRequestHandler))
