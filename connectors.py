"""Compose independent time and payroll contracts for synthetic loopback APIs."""
import http.client
import json
import os
import re
from datetime import timedelta
from decimal import Decimal
from time import sleep
from urllib.parse import urlencode

from oauth_client import ClientCredentials
from payroll import (SOURCE, TARGET, Invalid, digest, identifier, iso, parse,
                     read_source, render, require)

METHODS = {'time': 'GET', 'shifts': 'POST', 'batch': 'POST', 'ledger': 'PUT'}
MAX_BYTES = 2_000_000
LEDGER = 'ref person workDate payCode department location'.split()


FIELDS = {
    'time': SOURCE,
    'shifts': 'id badge date payCode team site minutes approved signed'.split(),
    'batch': TARGET[2:] + ['status'],
    'ledger': LEDGER + ['hundredths','accepted'],
}


def decode_item(endpoint, row):
    fields = FIELDS[endpoint['adapter']]
    names = endpoint.get('fields', {})
    wire = [names.get(field,field) for field in fields]
    shape(row, wire)
    return {field:row[key] for field,key in zip(fields,wire)}


def encode_item(endpoint, row):
    names = endpoint.get('fields', {})
    return {names.get(k,k):v for k,v in row.items()}


def endpoint_shape(spec, group, fields):
    require(isinstance(spec,dict), 'Expected a local API configuration.')
    if spec.get('auth') == 'oauth2':
        fields = (*fields, 'client_id', 'token_path')
    optional = {'fields'}
    optional.add('receipt_path' if group == 'targets' else 'signoff_path')
    shape(spec, set(fields) | (set(spec) & optional))


def validate_translation(spec):
    fields = FIELDS[spec['adapter']]
    names = spec.get('fields',{})
    require(isinstance(names,dict) and set(names) <= set(fields)
            and all(identifier(value) for value in names.values())
            and len({names.get(k,k) for k in fields}) == len(fields),
            'Unknown or ambiguous API field mapping.')
    if 'signoff_path' in spec:
        path = spec['signoff_path']
        require(isinstance(path,str) and len(path) <= 160
                and re.fullmatch(r'(/[A-Za-z0-9_-]+)+',path)
                and path not in (spec['path'],spec.get('token_path')), 'Invalid sign-off path.')
    if 'receipt_path' in spec:
        path = spec['receipt_path']
        require(isinstance(path,str) and len(path) <= 160
                and re.fullmatch(r'(/[A-Za-z0-9_-]+)+',path), 'Invalid receipt path.')


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), 'Duplicate JSON property.')
    return dict(pairs)


def shape(value, keys):
    require(isinstance(value, dict) and set(value) == set(keys),
            'Unexpected API fields. Check the contract.')


def strings(row, fields):
    require(all(isinstance(row[k], str) for k in fields), 'Expected API text fields.')
    return [row[k] for k in fields]


def request(endpoint, method, path, body=None, key=None, before_write=None):
    """Never follow redirects, proxy environment settings or links supplied by a provider."""
    renewable = endpoint['auth'] == 'oauth2'
    # The shift search POST is a documented read in this synthetic contract.
    safe = method == 'GET' or (method == 'POST' and endpoint['adapter'] == 'shifts'
                               and path == endpoint['path'] and key is None)
    renewed = throttled = False
    while True:
        credential = endpoint['token']
        token = credential.get() if renewable else credential
        if before_write is not None:
            # Obtaining a replacement credential may have taken seconds.
            before_write()
        status, data, retry = _attempt(endpoint, method, path, body, key, token)
        if status == 401 and renewable:
            credential.reject(token)
            if safe and not renewed:
                renewed = True
                continue
        if status == 429 and safe and not throttled and retry in ('0', '1', '2'):
            throttled = True
            sleep(int(retry))
            continue
        # An uncertain write must return to receipt lookup before another attempt.
        return status, data


def _attempt(endpoint, method, path, body, key, token):
    headers = {'Accept': 'application/json'}
    if endpoint['auth'] == 'key':
        headers['X-API-Key'] = token
    else:
        headers['Authorization'] = 'Bearer ' + token
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        body = json.dumps(body, separators=(',', ':')).encode()
        headers['Content-Type'] = 'application/json'
    conn = http.client.HTTPConnection('127.0.0.1', endpoint['port'], timeout=4)
    try:
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        if response.status not in (200, 201, 202):
            return response.status, {}, response.getheader('Retry-After')
        require(response.headers.get_content_type() == 'application/json',
                'Expected a JSON response from the API.')
        raw = response.read(MAX_BYTES + 1)
        require(len(raw) <= MAX_BYTES, 'API response exceeded the size limit.')
        return response.status, json.loads(raw.decode('utf-8'), object_pairs_hook=unique), None
    except Invalid:
        raise
    except (ValueError, RecursionError, OSError, http.client.HTTPException):
        raise Invalid('API response unavailable or malformed. Check the local service.') from None
    finally:
        conn.close()


def expect(status, allowed):
    require(status in allowed, f'API returned HTTP {status}. Check credentials, availability and contract.')


def time_rows(endpoint, period):
    rows, visited = [], set()
    params = {'period':period}
    total = None
    for _ in range(50):
        status, page = request(endpoint, 'GET', endpoint['path']+'?'+urlencode(params))
        expect(status, (200,))
        shape(page, ('items','next','total'))
        if total is None:
            total = page['total']
        require(type(page['total']) is int and 0 < page['total'] == total <= 2000,
                'Source entry count is invalid or changed during pagination.')
        require(isinstance(page['items'],list) and 0 < len(page['items']) <= total - len(rows),
                'Invalid source page length.')
        for row in page['items']:
            row = decode_item(endpoint, row)
            require(row['period'] == period, 'Source returned the wrong pay period.')
            rows.append(strings(row, SOURCE))
        cursor = page['next']
        if cursor is None:
            require(len(rows) == total, 'Incomplete source page chain.')
            return rows
        require(isinstance(cursor,str) and 0 < len(cursor) <= 256 and cursor.isascii()
                and cursor not in visited, 'Invalid or repeated source cursor.')
        visited.add(cursor)
        params['cursor'] = cursor
    raise Invalid('Source exceeded the 50-page safety limit.')


def shift_rows(endpoint, period):
    status, page = request(endpoint, 'POST', endpoint['path'], {'weekEnding':period})
    expect(status, (200,))
    shape(page, ('results','weekEnding','count'))
    require(page['weekEnding'] == period and type(page['count']) is int
            and isinstance(page['results'],list) and 0 < page['count'] == len(page['results']) <= 2000,
            'Unexpected source period or entry count.')
    rows = []
    fields = 'id badge date payCode team site'.split()
    for row in page['results']:
        row = decode_item(endpoint, row)
        minutes = row['minutes']
        require(type(minutes) is int and 0 < minutes <= 1440 and minutes % 3 == 0,
                'Expected minutes convertible to exact hundredths of an hour. No rounding applied.')
        require(type(row['approved']) is bool and type(row['signed']) is bool,
                'Missing or ambiguous source approval.')
        rows.append(strings(row, fields) + [f'{Decimal(minutes)/60:.2f}',
                    'Y' if row['approved'] else 'N',period,'Y' if row['signed'] else 'N'])
    return rows


def fetch_source(endpoint, period, aliases):
    require(isinstance(period,str) and iso(period).toordinal() >= 7, 'Invalid week ending date.')
    reader = time_rows if endpoint['adapter'] == 'time' else shift_rows
    return render([[aliases.get(k,k) for k in SOURCE], *reader(endpoint,period)])


def verify_signoff(endpoint, period, rows):
    # One report covers exactly the reviewed assignments. The provider owns
    # the revision and states. Never treat a preparatory lock as final.
    status, report = request(endpoint,'GET',endpoint['signoff_path']+'?'+urlencode({'period':period}))
    expect(status,(200,))
    shape(report,('start','end','revision','entries'))
    entries = report['entries']
    require(report['end']==period and report['start']==(iso(period)-timedelta(days=6)).isoformat()
            and identifier(report['revision']), 'Sign-off period or revision is invalid.')
    require(isinstance(entries,list) and len(entries)==len(rows), 'Incomplete sign-off coverage.')
    keys = ('entry','worker','department','location')
    expected = {r['entry']: [r[k] for k in keys] for r in rows}
    require(len(expected)==len(rows), 'Duplicate time IDs cannot establish sign-off.')
    for entry in entries:
        shape(entry, (*keys,'status'))
        fields = strings(entry,keys)
        require(entry['status']=='final', 'Source sign-off is not final. Check for pending or revoked entries.')
        require(expected.pop(fields[0],None)==fields, 'Sign-off does not match the reviewed worker or assignment.')
    # The order of report rows has no business meaning.
    report['entries'] = sorted(entries,key=lambda e:e['entry'])
    return digest(json.dumps(report,sort_keys=True).encode())


def payload(endpoint, artifact):
    rows = parse(artifact,TARGET)
    batch, period = rows[0]['batch'], rows[0]['period']
    if endpoint['adapter'] == 'batch':
        return {'batch':batch, 'period':period,
                'lines':[encode_item(endpoint,{k:r[k] for k in TARGET[2:]}) for r in rows]}
    earnings = []
    for r in rows:
        item = dict(zip(LEDGER, strings(r, TARGET[2:-1])))
        item['hundredths'] = int(Decimal(r['hours'])*100)
        earnings.append(encode_item(endpoint,item))
    return {'reference':batch, 'weekEnding':period, 'earnings':earnings}


def receipt(endpoint, data, run):
    ledger = endpoint['adapter'] == 'ledger'
    key, week, items = ('reference','weekEnding','earnings') if ledger else ('batch','period','lines')
    shape(data, (key,week,items))
    require(data[key] == run['batch'] and data[week] == run['period'],
            'API receipt mismatch. Unexpected batch or period.')
    require(isinstance(data[items],list) and 0 < len(data[items]) <= 2000,
            'Invalid API receipt length.')
    rows = [TARGET + ['status']]
    for row in data[items]:
        row = decode_item(endpoint,row)
        if ledger:
            n = row['hundredths']
            require(type(n) is int and 0 < n <= 2400 and type(row['accepted']) is bool,
                    'Invalid API quantity or receipt status.')
            values = strings(row, LEDGER) + [f'{Decimal(n)/100:.2f}',
                                            'accepted' if row['accepted'] else 'rejected']
        else:
            fields = TARGET[2:] + ['status']
            values = strings(row, fields)
        rows.append([data[key],data[week],*values])
    return render(rows)


class Routes:
    """Credentials stay in memory. Operators select registered names only."""

    @classmethod
    def from_file(cls, path, tenant):
        cfg = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique)
        shape(cfg, ('tenant','sources','targets'))
        require(cfg['tenant'] == tenant, 'Connector configuration belongs to another workspace.')
        for group in ('sources','targets'):
            require(isinstance(cfg[group],dict), 'Expected named endpoints.')
            for spec in cfg[group].values():
                endpoint_shape(spec, group, ('adapter','port','path','auth','token_env','account'))
                env = spec.pop('token_env')
                require(isinstance(env,str) and re.fullmatch(r'FLOWFORGE_[A-Z0-9_]{1,64}', env)
                        and identifier(spec['account']), 'Invalid test credential reference or account.')
                spec['token'] = os.environ.get(env)
        return cls(cfg)

    def __init__(self, cfg):
        self.lab = cfg.get('lab_id')
        self.tenant = cfg.get('tenant')
        require(identifier(self.lab) if self.lab is not None else identifier(self.tenant),
                'Missing API receiver or workspace identity.')
        self.endpoints = {}
        for group, allowed in [('sources',('time','shifts')),('targets',('batch','ledger'))]:
            specs = cfg.get(group)
            require(isinstance(specs,dict) and 0 < len(specs) <= 50, 'Configure named source and target APIs.')
            self.endpoints[group] = {}
            for name, spec in specs.items():
                endpoint_shape(spec, group, ['adapter','port','path','auth','token'] + ([] if self.lab else ['account']))
                require(identifier(name) and spec['adapter'] in allowed and spec['auth'] in ('bearer','key','oauth2'),
                        'Unknown API name, authentication method or adapter.')
                require(type(spec['port']) is int and 1024 <= spec['port'] <= 65535
                        and isinstance(spec['path'],str) and len(spec['path']) <= 160
                        and re.fullmatch(r'(/[a-zA-Z0-9_-]+)+',spec['path']), 'Invalid local endpoint.')
                require(isinstance(spec['token'],str) and re.fullmatch(r'[!-~]{1,512}',spec['token']),
                        'Missing or invalid local API credential.')
                validate_translation(spec)
                endpoint = dict(spec, fields=spec.get('fields',{}).copy())
                if spec['auth'] == 'oauth2':
                    path = spec['token_path']
                    require(identifier(spec['client_id']) and isinstance(path,str) and len(path) <= 160
                            and re.fullmatch(r'(/[a-zA-Z0-9_-]+)+',path)
                            and path not in {spec['path'], spec.get('receipt_path')},
                            'Invalid local token path or client ID.')
                    endpoint['token'] = ClientCredentials(spec['port'], path, spec['client_id'], spec['token'])
                self.endpoints[group][name] = endpoint

    def describe(self):
        info = {'lab':bool(self.lab)}
        for group, specs in self.endpoints.items():
            info[group] = [dict(name=name, method=METHODS[s['adapter']],path=s['path'],auth=s['auth'],
                                receipt=s.get('receipt_path',s['path']) if group=='targets' else None)
                           for name,s in specs.items()]
        return info

    def resolve(self, bridge, source, target, period):
        require(self.lab or self.tenant == bridge.tenant, 'Incorrect API workspace.')
        require(identifier(source) and identifier(target), 'Choose two named endpoints.')
        src = self.endpoints['sources'].get(source)
        dst = self.endpoints['targets'].get(target)
        require(src and dst, 'API connection is not configured.')
        if bridge.role:
            if self.lab:
                src = dict(src,signoff_path='/v1/signoffs')
            require(src.get('signoff_path'), 'Separate review requires a source sign-off endpoint.')
        # Ephemeral lab listeners are backed by a persistent receiver identity.
        # Other configurations pin the actual port, account and endpoint path.
        exclude = {'token', 'port'} if self.lab else {'token'}
        identity = [self.lab,bridge.tenant,source,target]+[{k:v for k,v in s.items() if k not in exclude} for s in (src,dst)]
        route = dict(source=source, target=target, period=period,
                     fingerprint=digest(json.dumps(identity,sort_keys=True).encode()))
        return src, dst, route

    def pull(self, bridge, source, target, period, *, replace_open=True):
        src, _, route = self.resolve(bridge, source, target, period)
        text = fetch_source(src,period,bridge.aliases)
        signoff = None
        if src.get('signoff_path'):
            rows, _ = read_source(text,bridge.aliases)
            signoff = verify_signoff(src,period,rows)
        return bridge.ingest(text,route=route,replace_open=replace_open,signoff=signoff)

    def sync(self, bridge, rid, version):
        with bridge.tx() as c:
            run = bridge.load(c,rid)
        route = run.get('route')
        require(route, 'Select an API batch.')
        src, dst, current = self.resolve(bridge,route['source'],route['target'],run['period'])
        require(route == current, 'API route changed. Restore the original endpoints before retrying.')
        artifact = bridge.download(rid,'outbox')
        bridge.change(rid,version,'api_attempt')
        version += 1
        accepted = run.get('api_confirmed',False)
        try:
            path = dst['path']+'/'+run['batch']
            lookup = dst.get('receipt_path',dst['path'])+'/'+run['batch']
            status, data = request(dst,'GET',lookup)
            if status == 404:
                require(not accepted, 'Previously acknowledged batch is missing. Inspect the receiver.')

                def verify_release():
                    fresh, _ = read_source(fetch_source(src,run['period'],bridge.aliases),bridge.aliases)
                    def canonical(rows):
                        return sorted([r[field] for field in SOURCE] for r in rows)
                    require(canonical(fresh) == canonical(run['rows']),
                            'Source time or sign-off changed after review. Delivery held.')
                    if src.get('signoff_path'):
                        require(verify_signoff(src,run['period'],fresh)==run.get('signoff'),
                                'Source sign-off revision changed after review. Delivery held.')
                    # Recheck session, approval, payees and the locked bytes after
                    # all blocking credential, receipt and source reads.
                    require(bridge.download(rid,'outbox') == artifact,
                            'Staged export changed. Delivery held.')

                method = METHODS[dst['adapter']]
                status, ack = request(dst,method,path if method == 'PUT' else dst['path'],
                                      payload(dst,artifact),run['batch'],verify_release)
                expect(status,(200,201,202))
                accepted = True
                require(isinstance(ack,dict) and ack.get('reference') == run['batch'],
                        'Unknown API acknowledgment. Check the destination.')
                status, data = request(dst,'GET',lookup)
            if status == 202:
                accepted = True
                raise Invalid('API processing pending. Check the receipt again later.')
            expect(status,(200,))
            accepted = True
            text = receipt(dst,data,run)
        except Invalid as exc:
            bridge.change(rid,version,'api_hold',confirmed=accepted,reason=str(exc))
            raise
        return bridge.change(rid,version,'api_receipt',csv=text)
