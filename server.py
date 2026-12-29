"""Local, single-operator payroll review and isolated file exchange."""
import argparse
from contextlib import ExitStack
import json
import os
import re
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

from connectors import Routes, unique
from spec_builder import design
from payroll import Bridge, Invalid, require
from transport import Pending, destination_id, exchange


class Console(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Avoid logging identifiers or authorization information.
        pass

    def reply(self, status, data, mime='application/json', filename=None):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_request(self):
        bridge = self.server.bridge
        routes = self.server.routes

        def snapshot(rid=None):
            return dict(bridge.view(rid), connectors=routes.describe() if routes else None)

        host = f'127.0.0.1:{self.server.server_port}'
        if self.headers.get('Host') != host or self.headers.get('Origin', 'http://'+host) != 'http://'+host:
            return self.reply(403, {'error': 'Local requests only.'})
        get = self.command == 'GET'
        files = {'/': ('index.html','text/html'), '/style.css': ('style.css','text/css'),
                 '/app.js': ('app.js','text/javascript')}
        if get and self.path in files:
            name, mime = files[self.path]
            return self.reply(200, Path(__file__).with_name(name).read_bytes(), mime)
        if get and self.path == '/favicon.ico':
            return self.reply(204, b'')
        if not secrets.compare_digest(self.headers.get('Authorization','').encode(),
                                      ('Bearer '+self.server.token).encode()):
            return self.reply(401, {'error': 'Open the current private URL from your terminal.'})
        if get and self.path == '/api':
            return self.reply(200, snapshot())
        download = re.fullmatch(r'/api/(\d+)/(export|audit|receipt)', self.path)
        if get and download:
            rid, kind = download.groups()
            extension = 'md' if kind == 'audit' else 'csv'
            return self.reply(200, bridge.download(int(rid),kind).encode(),
                              'text/plain' if kind == 'audit' else 'text/csv',
                              f'run-{rid}-{kind}.{extension}')
        match = re.fullmatch('/api/(demo|import|map|correct|approve|deliver|ack|reconcile|restore|pull|sync|design|prove)', self.path)
        if get or not match:
            return self.reply(404, {'error': 'Unknown request.'})
        length = int(self.headers.get('Content-Length', '0'))
        # JSON wraps two escaped specifications. Bound each decoded document separately.
        limit = 2_100_000 if match[1]=='design' else 1_500_000
        require(0 <= length <= limit, 'Invalid request size.')
        payload = json.loads(self.rfile.read(length) or b'{}', object_pairs_hook=unique)
        require(isinstance(payload, dict), 'Expected a JSON object.')
        action = match[1]
        if action == 'design':
            return self.reply(200,design(payload,bridge.tenant))
        if action == 'prove':
            from prove import prove
            require(not payload, 'The lab only accepts built-in fixtures.')
            require(self.server.lab_lock.acquire(blocking=False), 'Lab check already in progress.')
            try:
                return self.reply(200,prove())
            except OSError:
                return self.reply(503,{'error':'Local fixtures unavailable. Retry the check.'})
            finally:
                self.server.lab_lock.release()
        if action in ('pull','sync'):
            require(routes, 'Start with --api-lab or register local endpoints using --connectors.')
            if action == 'pull':
                require(set(payload) == {'source','target','period'}, 'Supply only source, target and period.')
                rid = routes.pull(bridge,payload['source'],payload['target'],payload['period'])
            else:
                require(set(payload) == {'id','version'}, 'Use the original route for delivery.')
                rid = routes.sync(bridge,payload['id'],payload['version'])
        elif action in ('demo', 'import'):
            if action == 'demo':
                require(bridge.demo, 'The guided example requires a demo workspace.')
                rid = bridge.ingest(bridge.view()['sample'], demo=True)
            else:
                rid = bridge.ingest(payload.get('csv'))
        else:
            rid = bridge.change(payload.get('id'), payload.get('version'), action,
                                **{k:payload[k] for k in ('csv','group','source','target','current','currentVersion','previous') if k in payload})
        return self.reply(200, snapshot(rid))

    def dispatch(self):
        try:
            self.handle_request()
        except Invalid as exc:
            self.reply(400, {'error': str(exc)})
        except (ValueError, OverflowError, RecursionError):
            self.reply(400, {'error': 'Invalid request.'})
        except sqlite3.Error:
            self.reply(503, {'error': 'Storage unavailable. Refresh and verify before retrying.'})

    do_GET = do_POST = dispatch


def serve(bridge, port=0, routes=None):
    http = ThreadingHTTPServer(('127.0.0.1', port), Console)
    http.bridge = bridge
    http.routes = routes
    http.lab_lock = Lock()
    http.token = secrets.token_urlsafe(32)
    return http


def send(bridge, rid, config):
    with bridge.tx() as c:
        run = bridge.load(c, rid)
    require(run['state'] == 'delivered', 'First approve and stage a local export.')
    destination = destination_id(config)
    data = bridge.download(rid, 'outbox').encode()
    bridge.change(rid, run['version'], 'sftp', destination=destination)
    version = run['version'] + 1
    try:
        receipt = exchange(data, run['batch']+'.csv', config, destination=destination)
        text = receipt.decode('utf-8-sig')
    except (OSError, ValueError) as exc:
        bridge.change(rid, version, 'sftp_hold', pending=isinstance(exc, Pending))
        raise
    bridge.change(rid, version, 'sftp_receipt', csv=text)


def read_profile(path):
    def unique(items):
        require(len(dict(items)) == len(items), 'Duplicate keys in profile.')
        return dict(items)
    profile = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)
    require(isinstance(profile,dict) and set(profile) <= {'mapping','aliases'}
            and isinstance(profile.get('mapping'),dict), 'Supply a complete mapping for the profile.')
    return profile


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default='runtime/flow.sqlite3')
    parser.add_argument('--tenant', default='Orchard')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--profile', type=Path, help='Frozen JSON crosswalk and source aliases')
    parser.add_argument('--send', type=int, help='Staged run ID for local SFTP')
    parser.add_argument('--config', type=Path, help='Private loopback SFTP JSON settings')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--api-lab', action='store_true', help='Start four synthetic loopback APIs')
    modes.add_argument('--connectors', type=Path, help='Named local HTTP connection settings')
    args = parser.parse_args()
    try:
        profile = read_profile(args.profile) if args.profile else {}
        bridge = Bridge(args.db, args.tenant, **profile)
        if args.send is not None:
            require(args.config, 'Supply --config for local SFTP.')
            send(bridge, args.send, json.loads(args.config.read_text()))
            print('Verified SFTP receipt and reconciled every line.')
            return
        with ExitStack() as stack:
            routes = None
            if args.api_lab:
                from api_lab import lab
                config = stack.enter_context(lab(str(bridge.db)+'.providers.sqlite3'))
                routes = Routes(config)
            elif args.connectors:
                routes = Routes.from_file(args.connectors, bridge.tenant)
            http = stack.enter_context(serve(bridge, args.port, routes))
            print(f'http://127.0.0.1:{http.server_port}/#{http.token}', flush=True)
            http.serve_forever()
    except Pending as exc:
        print(str(exc))
        raise SystemExit(2)
    except (ValueError, OSError, sqlite3.Error) as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
