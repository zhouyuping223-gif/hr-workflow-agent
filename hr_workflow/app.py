import argparse
import json
import logging
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlsplit

from .workflow import Workflow, WorkflowError


ROOT = Path(__file__).resolve().parent
ASSETS = {
    '/': ('index.html', 'text/html'),
    '/styles.css': ('styles.css', 'text/css'),
    '/app.js': ('app.js', 'text/javascript'),
}


def make_handler(workflow):
    class Handler(BaseHTTPRequestHandler):
        def send_content(self, status, content, mime, download=None):
            self.send_response(status)
            self.send_header('Content-Type', mime if download else f'{mime}; charset=utf-8')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            if download:
                self.send_header('Content-Disposition', f"attachment; filename*=UTF-8''{quote(download, safe='')}")
            self.end_headers()
            self.wfile.write(content)

        def respond(self, status, payload):
            self.send_content(status, json.dumps(payload, ensure_ascii=False).encode(), 'application/json')

        def check_host(self):
            host = self.headers.get('Host', '')
            if not re.fullmatch(r'(localhost|127\.0\.0\.1)(:\d+)?', host):
                raise WorkflowError('请通过本机地址访问。', 403)

        def read_payload(self):
            if self.headers.get_content_type() != 'application/json':
                raise WorkflowError('请求需要使用 JSON。', 415)
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 6 * 1024 * 1024:
                    raise ValueError
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload, dict):
                    raise ValueError
                return payload
            except (ValueError, UnicodeError) as error:
                raise WorkflowError('无法读取请求内容。', 400) from error

        def route(self, method):
            try:
                self.check_host()
                path = urlsplit(self.path).path
                if method == 'GET' and path in ASSETS:
                    filename, mime = ASSETS[path]
                    self.send_content(200, (ROOT / 'static' / filename).read_bytes(), mime)
                    return
                if method == 'GET' and path == '/api/cases':
                    self.respond(200, workflow.snapshot())
                    return
                if method == 'POST' and path == '/api/settings':
                    workflow.configure(self.read_payload())
                    self.respond(200, {'ok': True})
                    return
                if method == 'POST' and path == '/api/cases':
                    case_id = workflow.create(self.read_payload())
                    self.respond(201, {'id': case_id})
                    return
                match = re.fullmatch(r'/api/cases/([a-z0-9-]+)/actions', path)
                if method == 'POST' and match:
                    workflow.act(match[1], self.read_payload())
                    self.respond(200, {'ok': True})
                    return
                match = re.fullmatch(r'/api/cases/([a-z0-9-]+)/attachments/([a-z0-9-]+)', path)
                if method == 'GET' and match:
                    filename, data = workflow.attachment(*match.groups())
                    self.send_content(200, data, 'application/octet-stream', download=filename)
                    return
                raise WorkflowError('找不到这个页面。', 404)
            except WorkflowError as error:
                self.respond(error.status, {'error': str(error)})
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception:
                logging.exception('Request failed')
                self.respond(500, {'error': '操作暂时失败。请刷新后重试。'})

        def do_GET(self):
            self.route('GET')

        def do_POST(self):
            self.route('POST')

        def log_message(self, *_args):
            pass

    return Handler


def options(description, port, database):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--port', type=int, default=port)
    parser.add_argument('--db', type=Path, default=Path('data') / database)
    parser.add_argument('--ollama-model', help='使用本机已安装的 Ollama 模型初筛简历并提取可面试时间')
    return parser


def serve(workflow, port):
    with ThreadingHTTPServer(('127.0.0.1', port), make_handler(workflow)) as server:
        print(f'招聘工作台 http://127.0.0.1:{server.server_address[1]}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = options('运行本地招聘工作区', 8765, 'production.sqlite3')
    args = parser.parse_args()
    try:
        workflow = Workflow(args.db, model=args.ollama_model)
    except RuntimeError as error:
        parser.error(str(error))
    serve(workflow, args.port)
