"""Local payroll preparation, review and isolated file exchange."""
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

from accounts import Throttled
from connectors import Routes, unique
from spec_builder import design
from payroll import Invalid, SessionEnded, require
from practice import practice_routes, workspace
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

    def read_json(self, limit):
        lengths = self.headers.get_all('Content-Length', [])
        require(len(lengths) == 1 and not self.headers.get_all('Transfer-Encoding'),
                'Supply one request size.')
        length = int(lengths[0])
        require(0 <= length <= limit, 'Invalid request size.')
        data = self.rfile.read(length)
        require(len(data) == length, 'Incomplete request.')
        payload = json.loads(data or b'{}', object_pairs_hook=unique)
        require(isinstance(payload, dict), 'Expected a JSON object.')
        return payload

    def handle_request(self):
        bridge = self.server.bridge
        routes = self.server.routes

        def snapshot(rid=None):
            connectors = routes.describe() if routes and not bridge.restricted_reviewer else None
            return dict(bridge.view(rid), practice=self.server.practice, connectors=connectors)

        host = f'127.0.0.1:{self.server.server_port}'
        if self.headers.get('Host') != host or self.headers.get('Origin', 'http://'+host) != 'http://'+host:
            return self.reply(403, {'error': 'Local requests only.'})
        get = self.command == 'GET'
        pause = Path('runtime/PAUSE')
        if pause.exists() or pause.is_symlink():
            return self.reply(503, {'error': 'Local processing is paused.'})
        if get and self.path == '/healthz':
            with bridge.tx() as db:
                present = db.execute('SELECT 1 FROM tenants WHERE name=?',(bridge.tenant,)).fetchone()
            try:
                if bridge.accounts:
                    bridge.accounts.check()
                if bridge.register_path:
                    bridge.trusted_payees()
            except Invalid:
                present = None
            return self.reply(200 if present else 503, {'ready':bool(present)})
        files = {'/': ('index.html','text/html'), '/style.css': ('style.css','text/css'),
                 '/app.js': ('app.js','text/javascript'),
                 '/payments.js': ('payments.js','text/javascript'),
                 '/workflow.js': ('workflow.js','text/javascript'), '/workflow.css': ('workflow.css','text/css')}
        if get and self.path in files:
            name, mime = files[self.path]
            return self.reply(200, Path(__file__).with_name(name).read_bytes(), mime)
        if get and self.path == '/favicon.ico':
            return self.reply(204, b'')
        headers = self.headers.get_all('Authorization',[])
        accounts = bridge.accounts
        if get and self.path == '/api/access':
            return self.reply(200, {'named':accounts is not None})
        if accounts:
            if not get and self.path == '/api/login':
                require(not headers and len(self.headers.get_all('Content-Type', [])) == 1
                        and self.headers.get_content_type() == 'application/json', 'Use a JSON sign-in request.')
                body = self.read_json(4096)
                require(set(body) == {'username','password'} and all(isinstance(v,str) for v in body.values()),
                        'Enter a username and passphrase.')
                try:
                    result = accounts.login(body['username'], body['password'])
                except Throttled as exc:
                    return self.reply(429, {'error':str(exc)})
                if result is None:
                    return self.reply(401, {'error':'Check your username and passphrase.'})
                return self.reply(200, result)
            if len(headers) != 1:
                raise SessionEnded('Sign in again to continue.')
            if not get and self.path == '/api/logout':
                if not accounts.resolve(headers[0], logout=True):
                    raise SessionEnded('Sign in again to continue.')
                return self.reply(200, {'ok':True})
            bridge = bridge.signed_in(headers[0])
        else:
            bridge = next((session for token,session in self.server.sessions.items()
                           if len(headers)==1 and secrets.compare_digest(
                               headers[0].encode(),('Bearer '+token).encode())),None)
            if bridge is None:
                return self.reply(401, {'error': 'Open the current private URL from your terminal.'})
        if get and self.path == '/api':
            return self.reply(200, snapshot())
        download = re.fullmatch(r'/api/(\d+)/(export|audit|receipt)', self.path)
        if get and download:
            rid, kind = download.groups()
            if not bridge.permits(kind):
                return self.reply(403, {'error':'Download unavailable for this role.'})
            extension = 'md' if kind == 'audit' else 'csv'
            return self.reply(200, bridge.download(int(rid),kind).encode(),
                              'text/plain' if kind == 'audit' else 'text/csv',
                              f'run-{rid}-{kind}.{extension}')
        match = re.fullmatch('/api/(submit_review|return_review|demo|import|map|correct|approve|deliver|ack|reconcile|restore|pull|plan|sync|design|prove|begin_payees|confirm_payees|verify_payees|practice_error|practice_fix)', self.path)
        if get or not match:
            return self.reply(404, {'error': 'Unknown request.'})
        if not bridge.permits(match[1]):
            return self.reply(403, {'error':'Action unavailable for this role.'})
        # JSON wraps two escaped specifications. Bound each decoded document separately.
        limit = {'design':2_100_000, 'verify_payees':3_000_100}.get(match[1],1_500_000)
        payload = self.read_json(limit)
        bridge.check_session()
        action = match[1]
        if bridge.role:
            require(not {'role','actor','review','reviewer','review_reason','submitted_by','approved_by','username'} & payload.keys(),
                    'Use only the fields for this action.')
            if action in ('approve','submit_review','return_review','deliver','ack'):
                fields = {'id','version','reason'} if action=='return_review' else {'id','version'}
                require(set(payload)==fields, 'Unexpected review fields.')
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
        if action in ('begin_payees','confirm_payees'):
            require(set(payload)=={'id','version'}, 'Supply only the current review.')
        if action in ('practice_error','practice_fix'):
            from payees import exercise
            require(self.server.practice and set(payload) == {'id','version'}, 'Practice mode only.')
            with bridge.tx() as c:
                run = bridge.load(c,payload['id'])
            payload['csv'] = exercise(run, bridge.tenant, action == 'practice_error')
            action = 'verify_payees'
        if action == 'verify_payees':
            require(set(payload) == {'id','version','csv'}, 'Supply the current client references.')
        if action in ('pull','plan','sync'):
            require(routes, 'Start with --api-lab or register local endpoints using --connectors.')
            if action in ('pull','plan'):
                require(set(payload) == {'source','target','period'}, 'Supply only source, target and period.')
                rid = routes.pull(bridge,payload['source'],payload['target'],payload['period'],replace_open=action=='pull')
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
                                **{k:payload[k] for k in ('csv','reason','group','source','target','current','currentVersion','previous') if k in payload})
        return self.reply(200, snapshot(rid))

    def dispatch(self):
        try:
            self.handle_request()
        except SessionEnded as exc:
            self.reply(401, {'error':str(exc)})
        except Invalid as exc:
            self.reply(400, {'error': str(exc)})
        except (ValueError, OverflowError, RecursionError):
            self.reply(400, {'error': 'Invalid request.'})
        except sqlite3.Error:
            self.reply(503, {'error': 'Storage unavailable. Refresh and verify before retrying.'})

    do_GET = do_POST = dispatch


def serve(bridge, port=0, routes=None, *, practice=False):
    http = ThreadingHTTPServer(('127.0.0.1', port), Console)
    http.bridge = bridge
    http.practice = practice
    http.routes = routes
    http.lab_lock = Lock()
    if bridge.accounts:
        http.sessions = {}
        return http
    http.token = secrets.token_urlsafe(32)
    http.sessions = {http.token:bridge}
    if bridge.role:
        http.sessions[secrets.token_urlsafe(32)] = bridge.reviewer()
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
    parser.add_argument('--db', type=Path)
    parser.add_argument('--tenant', default='Orchard')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--profile', type=Path, help='Frozen JSON crosswalk and source aliases')
    parser.add_argument('--send', type=int, help='Staged run ID for local SFTP')
    parser.add_argument('--config', type=Path, help='Private loopback SFTP JSON settings')
    parser.add_argument('--dual-review',action='store_true',help='Separate local preparer and reviewer sessions')
    parser.add_argument('--accounts', type=Path, help='Private local roster for named review sessions')
    parser.add_argument('--payees',type=Path,help='Trusted synthetic payee register for a new workspace')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--practice',action='store_true',help='Local OAuth examples with mandatory payee checks')
    modes.add_argument('--api-lab', action='store_true', help='Start four synthetic loopback APIs')
    modes.add_argument('--connectors', type=Path, help='Named local HTTP connection settings')
    args = parser.parse_args()
    try:
        pause = Path('runtime/PAUSE')
        require(not pause.exists() and not pause.is_symlink(), 'Local processing is paused.')
        require(not (args.accounts and args.send is not None), 'Named workspaces require interactive sign-in.')
        profile = read_profile(args.profile) if args.profile else {}
        bridge = workspace(args, profile)
        if args.send is not None:
            require(args.config, 'Supply --config for local SFTP.')
            send(bridge, args.send, json.loads(args.config.read_text()))
            print('Verified SFTP receipt and reconciled every line.')
            return
        with ExitStack() as stack:
            routes = None
            if args.practice:
                routes = stack.enter_context(practice_routes(bridge))
            elif args.api_lab:
                from api_lab import lab
                config = stack.enter_context(lab(str(bridge.db)+'.providers.sqlite3'))
                routes = Routes(config)
            elif args.connectors:
                routes = Routes.from_file(args.connectors, bridge.tenant)
            http = stack.enter_context(serve(bridge, args.port, routes, practice=args.practice))
            if bridge.accounts:
                print(f'http://127.0.0.1:{http.server_port}/', flush=True)
            for token, session in http.sessions.items():
                label = session.role+' ' if session.role else ''
                print(f'{label}http://127.0.0.1:{http.server_port}/#{token}',flush=True)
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
