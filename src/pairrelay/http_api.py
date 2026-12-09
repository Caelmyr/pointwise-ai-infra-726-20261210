from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import parse_qs, urlsplit
from .application import PairRelay
from .judgment_wire.contracts import stable

OPERATIONS = {'open': 'open', 'feed': 'feed', 'status': 'status', 'inspect': 'inspect', 'bundle': 'bundle',
              'publish': 'publish', 'consume': 'consume', 'compare': 'compare', 'review': 'review',
              'inventory': 'inventory', 'receipt': 'receipt', 'selected-pair': 'selected_pair', 'gate': 'gate'}


def dispatch(app, method, address, payload):
    uri = urlsplit(address)
    parameters = parse_qs(uri.query)
    if method == 'GET' and uri.path == '/healthz':
        return 200, {'status': 'ok', 'streams': len(app.sessions.streams())}
    try:
        if method == 'GET' and uri.path == '/api/history':
            return 200, app.releases.history(parameters['channel'][0])
        if method == 'GET' and uri.path == '/api/sources':
            return 200, app.releases.sources(parameters['stream'][0])
        if method == 'GET' and uri.path == '/api/readback':
            selected = int(parameters['version'][0]) if 'version' in parameters else None
            return 200, app.readback(parameters['channel'][0], selected)
        if method == 'GET' and uri.path == '/api/preference':
            selected = int(parameters['version'][0]) if 'version' in parameters else None
            return 200, app.consume(parameters['channel'][0], selected)
        if method == 'POST' and uri.path.startswith('/api/'):
            action = OPERATIONS.get(uri.path[5:])
            if action:
                return 200, getattr(app, action)(**payload)
    except (TypeError, ValueError, KeyError) as exc:
        return 400, {'error': str(exc)}
    return 404, {'error': 'unknown operation'}


def serve(path, interface, port):
    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 <= size <= 400000:
                    raise ValueError('payload exceeds API limit')
                uploaded = json.loads(self.rfile.read(size)) if size else {}
            except (ValueError, UnicodeError) as exc:
                status, data = 400, {'error': str(exc)}
            else:
                app = PairRelay(path)
                try:
                    status, data = dispatch(app, self.command, self.path, uploaded)
                finally:
                    app.close()
            output = stable(data).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(output)))
            self.end_headers()
            self.wfile.write(output)

        do_GET = reply
        do_POST = reply

    portal = PairRelay(path)
    portal.close()
    with ThreadingHTTPServer((interface, port), Handler) as listener:
        listener.serve_forever()
