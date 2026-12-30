"""Four independent loopback HTTP fixtures with synthetic time and a durable test ledger."""
from base64 import b64encode
import json
import re
import secrets
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from datetime import date
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from time import monotonic
from urllib.parse import parse_qs


# Different ports, secrets and request/response contracts. No vendor calls.
PROVIDERS = (
    ('sources', 'TimeDesk', 'time', '/v1/time', 'bearer'),
    ('sources', 'ShiftGrid', 'shifts', '/v2/shifts/search', 'key'),
    ('targets', 'PayDesk', 'batch', '/v1/batches', 'key'),
    ('targets', 'WageHub', 'ledger', '/v2/earnings', 'bearer'),
)


def check(condition):
    if not condition:
        raise ValueError('Invalid fixture request')


def iso(value):
    check(isinstance(value, str))
    parsed = date.fromisoformat(value)
    check(parsed.isoformat() == value)
    return parsed


def work_day(end, index):
    return date.fromordinal(max(1, end.toordinal() - 3 + index)).isoformat()


def times(query):
    params = parse_qs(query, strict_parsing=True, max_num_fields=2)
    check(set(params) <= {'period', 'cursor'} and len(params.get('period', ())) == 1)
    end = iso(params['period'][0])
    cursor = params.get('cursor')
    check(cursor in (None, ['second']))
    entries = [
        dict(entry=f'TD{i+1:03}', worker=f'W{i+1:03}', day=work_day(end, i),
             code=code, department=department, location=site, hours=hours,
             approved='Y', period=end.isoformat(), signed_off='Y')
        for i, (code, department, site, hours) in enumerate([
            ('Regular', 'Cold', 'East', '8.00'), ('Regular', 'Dispatch', 'West', '7.50'),
            ('Leave', 'Fresh', 'East', '8.00'), ('Overtime', 'Cold', 'West', '4.25'),
        ])
    ]
    return dict(items=entries[2:] if cursor else entries[:2], next=None if cursor else 'second', total=4)


def shifts(payload):
    check(set(payload) == {'weekEnding'})
    end = iso(payload['weekEnding'])
    entries = [
        dict(id=f'SG{i+1:03}', badge=f'W{i+5:03}', date=work_day(end, i), payCode=code,
             team=team, site=site, minutes=quantity, approved=True, signed=True)
        for i, (code, team, site, quantity) in enumerate([
            ('Regular', 'Fresh', 'West', 480), ('Regular', 'Cold', 'East', 390),
            ('Regular', 'Dispatch', 'West', 330), ('Leave', 'Dispatch', 'East', 330),
        ])
    ]
    return dict(results=entries, weekEnding=end.isoformat(), count=len(entries))


def signoff_report(adapter, query):
    # An independent synthetic register. Do not derive these decisions from
    # the approval flags in the time response.
    params = parse_qs(query, strict_parsing=True, max_num_fields=1)
    check(set(params)=={'period'})
    end = iso(params['period'][0])
    check(end.toordinal() >= 7)
    if adapter == 'time':
        assignments = [('TD001','W001','Cold','East'), ('TD002','W002','Dispatch','West'),
                       ('TD003','W003','Fresh','East'), ('TD004','W004','Cold','West')]
    else:
        assignments = [('SG001','W005','Fresh','West'), ('SG002','W006','Cold','East'),
                       ('SG003','W007','Dispatch','West'), ('SG004','W008','Dispatch','East')]
    return dict(start=date.fromordinal(end.toordinal()-6).isoformat(), end=end.isoformat(),
                revision='r1', entries=[
                    dict(entry=key, worker=worker, department=department, location=site, status='final')
                    for key,worker,department,site in assignments])


def validate_batch(payload, ledger):
    if ledger:
        key, period, items = 'reference', 'weekEnding', 'earnings'
        columns = ('ref', 'person', 'payCode', 'department', 'location')
        day, quantity = 'workDate', 'hundredths'
    else:
        key, period, items = 'batch', 'period', 'lines'
        columns = ('entry', 'employee', 'earning', 'cost_center', 'site')
        day, quantity = 'date', 'hours'
    check(set(payload) == {key, period, items})
    check(isinstance(payload[key], str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,119}', payload[key]))
    end = iso(payload[period])
    rows = payload[items]
    check(isinstance(rows, list) and 0 < len(rows) <= 2000)
    seen = set()
    for row in rows:
        check(isinstance(row, dict) and set(row) == {*columns, day, quantity})
        for name in columns:
            check(isinstance(row[name], str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,39}', row[name]))
        check(row[columns[0]] not in seen)
        seen.add(row[columns[0]])
        check(0 <= (end - iso(row[day])).days < 7)
        amount = row[quantity]
        if ledger:
            check(type(amount) is int and 0 < amount <= 2400)
        else:
            check(isinstance(amount, str) and re.fullmatch(r'[0-9]{1,2}\.[0-9]{2}', amount)
                  and 0 < Decimal(amount) <= 24)
    return payload[key]


def store(db, target, reference, payload):
    encoded = json.dumps(payload, sort_keys=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute('INSERT OR IGNORE INTO batches VALUES (?,?,?)', (target, reference, encoded))
        data = conn.execute('SELECT data FROM batches WHERE target=? AND reference=?',
                            (target, reference)).fetchone()[0]
        return data == encoded


def count_batches(db, target=None):
    """Inspect the number of committed effects, optionally for one receiver."""
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute('SELECT count(*) FROM batches WHERE ? IS NULL OR target=?',
                            (target, target)).fetchone()[0]


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs))
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def read_body(self):
        check(not self.headers.get_all('Transfer-Encoding'))
        lengths = self.headers.get_all('Content-Length', [])
        check(len(lengths) == 1 and 0 < int(lengths[0]) <= 1_500_000)
        body = json.loads(self.rfile.read(int(lengths[0])).decode('utf-8'), object_pairs_hook=unique)
        check(isinstance(body, dict))
        return body

    def issue_token(self):
        server = self.server
        if self.command != 'POST' or not self.matches('Authorization', server.basic):
            return 401, {'error': 'invalid_client'}
        check(not self.headers.get_all('Transfer-Encoding'))
        check(self.headers.get_all('Content-Type') == ['application/x-www-form-urlencoded'])
        body = b'grant_type=client_credentials'
        check(self.headers.get_all('Content-Length') == [str(len(body))])
        check(self.rfile.read(len(body)) == body)
        with server.lock:
            now = monotonic()
            server.grants = {k:v for k,v in server.grants.items() if v > now}
            if len(server.grants) >= 256:
                return 429, {}
            token = secrets.token_urlsafe(32)
            server.grants['Bearer '+token] = now + 60
        return 200, {'token_type':'Bearer', 'access_token':token, 'expires_in':60}

    def matches(self, name, expected):
        values = self.headers.get_all(name, [])
        return len(values) == 1 and secrets.compare_digest(values[0].encode(), expected.encode())

    def request_data(self):
        server = self.server
        check(self.headers.get_all('Host') == [f'127.0.0.1:{server.server_port}'])
        if server.oauth:
            if self.path == '/oauth/token':
                return self.issue_token()
            with server.lock:
                now = monotonic()
                if not any(expiry > now and self.matches('Authorization', key)
                           for key,expiry in server.grants.items()):
                    return 401, {}
        elif not self.matches(*server.credential):
            return 401, {}
        path, _, query = self.path.partition('?')
        base, adapter = server.base, server.adapter
        if adapter in ('time','shifts') and self.command=='GET' and path=='/v1/signoffs':
            return 200, signoff_report(adapter,query)
        if adapter == 'time' and self.command == 'GET' and path == base:
            return 200, times(query)
        check(not query)
        if adapter == 'shifts' and self.command == 'POST' and path == base:
            return 200, shifts(self.read_body())
        if adapter not in ('batch', 'ledger'):
            return 404, {}
        ledger = adapter == 'ledger'
        match = re.fullmatch(re.escape(base) + r'/([A-Za-z0-9][A-Za-z0-9_.-]{0,119})', path)
        if self.command == 'GET' and match:
            with closing(sqlite3.connect(server.db)) as conn:
                stored = conn.execute('SELECT data FROM batches WHERE target=? AND reference=?',
                                      (server.name, match[1])).fetchone()
            if stored is None:
                return 404, {}
            body = json.loads(stored[0])
            if ledger:
                for row in body['earnings']:
                    row['accepted'] = True
            else:
                for row in body['lines']:
                    row['status'] = 'accepted'
            return 200, body
        if ((ledger and self.command == 'PUT' and match) or
                (not ledger and self.command == 'POST' and path == base)):
            payload = self.read_body()
            key = validate_batch(payload, ledger)
            check(self.headers.get_all('Idempotency-Key') == [key] and (not ledger or key == match[1]))
            if not store(server.db, server.name, key, payload):
                return 409, {}
            return 202, {'reference': key}
        return 404, {}

    def respond(self):
        try:
            status, content = self.request_data()
        except (ValueError, RecursionError):
            status, content = 400, {}
        except sqlite3.Error:
            status, content = 503, {}
        data = json.dumps(content).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(data)
        except ConnectionError:
            pass

    do_GET = do_POST = do_PUT = respond


@contextmanager
def lab(db, *, oauth=False):
    """Run disposable authenticated providers. Only the identity and submitted batches persist."""
    db = Path(db)
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute('CREATE TABLE IF NOT EXISTS lab (id INTEGER PRIMARY KEY, identity TEXT)')
        conn.execute('INSERT OR IGNORE INTO lab VALUES (1,?)', (secrets.token_hex(16),))
        lab_id = conn.execute('SELECT identity FROM lab WHERE id=1').fetchone()[0]
        conn.execute('CREATE TABLE IF NOT EXISTS batches (target TEXT, reference TEXT, data TEXT, '
                     'PRIMARY KEY(target,reference))')
    config = dict(sources={}, targets={}, lab_id=lab_id)
    with ExitStack() as stack:
        for kind, name, adapter, path, auth in PROVIDERS:
            token = secrets.token_urlsafe(32)
            server = stack.enter_context(ThreadingHTTPServer(('127.0.0.1', 0), Handler))
            server.db, server.base, server.name, server.adapter = db, path, name, adapter
            server.oauth = oauth
            spec = dict(adapter=adapter, port=server.server_port, path=path, auth=auth, token=token)
            if oauth:
                client_id = 'local-' + name
                server.basic = 'Basic ' + b64encode(f'{client_id}:{token}'.encode()).decode()
                server.grants, server.lock = {}, Lock()
                spec.update(auth='oauth2', client_id=client_id, token_path='/oauth/token')
            else:
                server.credential = (('Authorization', 'Bearer '+token) if auth == 'bearer'
                                     else ('X-API-Key', token))
            config[kind][name] = spec
            thread = Thread(target=server.serve_forever, args=(0.03,), daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
        yield config
