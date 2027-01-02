"""Vendor-neutral time-to-earnings bridge. All quantities are decimal hours."""
from copy import copy
import csv
import hashlib
import io
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

SOURCE = 'entry worker day code department location hours approved period signed_off'.split()
TARGET = 'batch period entry employee date earning cost_center site hours'.split()
GROUPS = {'worker': 'workers', 'code': 'codes', 'department': 'departments', 'location': 'locations'}
DEFAULT = {
    'workers': {f'W{i:03}': f'E{1000+i}' for i in range(1, 9)},
    'codes': {'Regular': 'REG', 'Overtime': 'OT', 'Leave': 'PTO'},
    'departments': {'Cold': 'D10', 'Fresh': 'D20', 'Dispatch': 'D30'},
    'locations': {'East': 'WH1', 'West': 'WH2'},
}


class Invalid(ValueError):
    pass


class SessionEnded(Invalid):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def identifier(s):
    return isinstance(s, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,39}', s)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def render(rows):
    f = io.StringIO(newline='')
    csv.writer(f, lineterminator='\r\n').writerows(rows)
    return f.getvalue()


def sample():
    rows = [SOURCE]
    for i in range(12):
        rows.append([f'T{i+1:03}', f'W{i%8+1:03}', f'2026-12-{21+i//4}',
                     'NIGHT' if i == 11 else 'Overtime' if i == 9 else 'Regular',
                     ['Cold', 'Fresh', 'Dispatch'][i % 3], ['East', 'West'][i % 2],
                     '2.50' if i == 9 else '7.25' if i == 11 else '8.00', 'Y', '2026-12-27', 'Y'])
    return render(rows)


def parse(text, fields, *, limit=1000000):
    require(isinstance(text, str) and 0 < len(text) <= limit, f'Expected a CSV up to {limit:,} characters.')
    try:
        reader = csv.reader(io.StringIO(text.removeprefix('\ufeff'), newline=''), strict=True)
        header = next(reader, [])
        require(sorted(header) == sorted(fields), 'Required columns: ' + ', '.join(fields))
        rows = []
        for i, values in enumerate(reader, 2):
            require(len(values) == len(fields), f'Incorrect column count at record {i}.')
            require(i <= 2001, 'At most 2,000 records per batch.')
            rows.append(dict(zip(header, values)))
        require(rows, 'The file has no entries.')
        return rows
    except csv.Error as exc:
        raise Invalid('Malformed CSV.') from exc


def iso(value):
    require(isinstance(value,str), 'Use a date in YYYY-MM-DD format.')
    try:
        result = date.fromisoformat(value)
    except ValueError:
        raise Invalid('Use valid dates in YYYY-MM-DD format.') from None
    require(result.isoformat() == value, 'Use YYYY-MM-DD dates.')
    return result


def read_source(text, aliases):
    names = [aliases.get(k, k) for k in SOURCE]
    require(len(set(names)) == len(names), 'Ambiguous source headings.')
    raw = parse(text, names, limit=500000)
    rows = [{key: r[name] for key, name in zip(SOURCE, names)} for r in raw]
    end = iso(rows[0]['period'])
    total = Decimal(0)
    daily = Counter()
    for line, row in enumerate(rows, 2):
        for key in ['entry', *GROUPS]:
            require(identifier(row[key]), f'Invalid {key} identifier at record {line}.')
        require(row['period'] == end.isoformat(), 'Split mixed payroll periods before importing.')
        require(re.fullmatch(r'[0-9]{1,2}(?:\.[0-9]{1,2})?', row['hours']),
                f'Use decimal hours at record {line}, with at most two decimal places.')
        hours = Decimal(row['hours'])
        require(0 < hours <= 24, f'Hours out of range at record {line}.')
        total += hours
        daily[row['worker'], row['day']] += hours
        row.update(line=line, hours=f'{hours:.2f}', errors=[])
        if not 0 <= (end - iso(row['day'])).days < 7:
            row['errors'].append('Outside the seven-day pay period')
        for flag in ['approved', 'signed_off']:
            require(row[flag] in ('Y','N'), f'Expected Y or N for {flag} at record {line}.')
            if row[flag] != 'Y':
                row['errors'].append('Missing approval' if flag == 'approved' else 'Missing payroll sign-off')
    counts = Counter(row['entry'] for row in rows)
    for row in rows:
        if counts[row['entry']] > 1:
            row['errors'].append('Duplicate time entry')
        if daily[row['worker'], row['day']] > 24:
            row['errors'].append('Worker exceeds 24 hours in one day')
        row['source_errors'] = row['errors'].copy()
    return rows, f'{total:.2f}'


def reset_review(run):
    # A prior handoff cannot authorize an edited, retired or restored file.
    if 'review' in run:
        run.update(review='draft', review_reason=None)
        run.pop('submitted_by', None)
        run.pop('approved_by', None)


def transform(run, mapping):
    reset_review(run)
    if 'payee_check' in run:
        run['payee_check'] = {'status':'pending', 'issues':[]}
    for row in run['rows']:
        row['mapped'] = {}
        row['errors'] = row['source_errors'].copy()
        for field, group in GROUPS.items():
            value = mapping[group].get(row[field])
            row['mapped'][field] = value
            if not value:
                row['errors'].append('Unmapped ' + field)
    run['valid'] = sum(not r['errors'] for r in run['rows'])
    run['state'] = 'ready' if run['valid'] == len(run['rows']) else 'blocked'


def export(run):
    records = [TARGET]
    for r in run['rows']:
        m = r['mapped']
        records.append([run['batch'], run['period'], r['entry'], m['worker'], r['day'],
                        m['code'], m['department'], m['location'], r['hours']])
    return render(records)


def simulated_receipt(artifact):
    records = parse(artifact, TARGET)
    return render([TARGET + ['status']] + [[r[k] for k in TARGET] + ['accepted'] for r in records])


def check_receipt(artifact, receipt):
    expected = parse(artifact, TARGET)
    actual = parse(receipt, TARGET + ['status'])
    # Only include trusted identifiers and known column names in diagnostics.
    indexed = {r['entry']:r for r in expected}
    seen = set()
    for line, row in enumerate(actual, 2):
        key = row['entry']
        require(key in indexed, f'Receipt mismatch. Unknown entry at record {line}.')
        require(key not in seen, f'Receipt mismatch. Duplicate entry {key}.')
        seen.add(key)
        require(row['status'] == 'accepted', f'Destination did not accept {key}. Batch remains open.')
        changed = [k for k in TARGET if indexed[key][k] != row[k]]
        require(not changed, f"Receipt mismatch. Check {key} ({', '.join(changed)}).")
    missing = sorted(indexed.keys() - seen)
    if missing:
        raise Invalid(f'Receipt mismatch. Missing {len(missing)} entries starting with {missing[0]}.')


def review_status(run, *, covered=True):
    if not covered and not run.get('superseded'):
        return 'review hold'
    if run.get('review') == 'submitted':
        return 'awaiting review'
    if run.get('review') == 'returned':
        return 'returned'
    if run['state'] in ('ready','approved','delivered'):
        status = run.get('payee_check',{}).get('status')
        if status in ('pending','recheck','held'):
            return 'payment hold' if status == 'held' else 'payee review'
    return run['state']


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


REVIEWER_ACTIONS = frozenset(('return_review','approve','confirm_payees'))
RETURN_REASONS = ('hours','mapping','payees','signoff')


class Bridge:
    def __init__(self, db, tenant='Orchard', mapping=None, aliases=None, *, payees=None, dual_review=False, accounts=None):
        self.db, self.tenant = Path(db), tenant
        require(identifier(tenant), 'Invalid workspace ID.')
        self.demo = mapping is None
        mapping = DEFAULT if self.demo else mapping
        aliases = {} if aliases is None else aliases
        require(isinstance(mapping, dict) and set(mapping) == set(GROUPS.values()), 'Invalid crosswalk groups.')
        for group, values in mapping.items():
            require(isinstance(values, dict) and all(identifier(k) and identifier(v) for k,v in values.items()),
                    'Invalid mapping identifier.')
            if group == 'workers':
                require(len(set(values.values())) == len(values), 'Employee targets must be unique.')
        require(isinstance(aliases, dict) and set(aliases) <= set(SOURCE)
                and all(identifier(v) for v in aliases.values()), 'Invalid column map.')
        require(len({aliases.get(k,k) for k in SOURCE}) == len(SOURCE), 'Ambiguous source headings.')
        require(not dual_review or payees, 'Separate review requires practice mode or a trusted payee register.')
        require(accounts is None or (dual_review and accounts.tenant == tenant),
                'Named access requires the matching review workspace.')
        self.accounts, self.actor, self._session = accounts, None, None
        self.review_scope = accounts.review_scope if accounts else None
        self.role = 'preparer' if dual_review else None
        self.register_path = Path(payees).resolve() if payees else None
        if self.register_path:
            from payees import load_register
            _, self.register_id = load_register(self.register_path, tenant)
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with self.tx() as c:
            c.execute('CREATE TABLE IF NOT EXISTS tenants(name TEXT PRIMARY KEY, mapping TEXT, config TEXT)')
            c.execute('CREATE TABLE IF NOT EXISTS api_mappings(tenant TEXT, route TEXT, mapping TEXT, '
                      'PRIMARY KEY(tenant,route))')
            c.execute('CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, tenant TEXT, fingerprint TEXT, data TEXT, UNIQUE(tenant,fingerprint))')
            c.execute('CREATE TABLE IF NOT EXISTS locks(tenant TEXT, period TEXT, run INTEGER, PRIMARY KEY(tenant,period))')
            c.execute('CREATE TABLE IF NOT EXISTS files(run INTEGER, kind TEXT, data TEXT, PRIMARY KEY(run,kind))')
            # Keep unguarded workspaces compatible. Once enabled, the register is mandatory.
            settings = [mapping, aliases, self.demo]
            if self.register_path:
                settings.append(self.register_id)
            if dual_review:
                settings.append({'dual_review':True})
            if accounts:
                settings.append({'accounts': accounts.pin})
            config = json.dumps(settings, sort_keys=True)
            c.execute('INSERT OR IGNORE INTO tenants VALUES (?,?,?)', (tenant, json.dumps(mapping), config))
            require(c.execute('SELECT config FROM tenants WHERE name=?',(tenant,)).fetchone()[0] == config,
                    'Workspace configuration has changed. Restore original profile.')
        self.aliases = aliases
        self.initial_mapping = json.dumps(mapping)

    def signed_in(self, bearer):
        identity = self.accounts.resolve(bearer) if self.accounts else None
        if not identity:
            raise SessionEnded('Sign in again to continue.')
        other = copy(self)
        other.role, other.actor = identity
        other._session = bearer
        return other

    def check_session(self):
        if self.accounts and (not self._session or
                              self.accounts.resolve(self._session) != (self.role, self.actor)):
            raise SessionEnded('Sign in again to continue.')

    def reviewer(self):
        # Each request uses a distinct role-bound view. Never mutate the role
        # on a bridge shared by the threaded HTTP server.
        require(not self.accounts and self.role == 'preparer', 'Start the workspace in separate review mode.')
        other = copy(self)
        other.role = 'reviewer'
        return other

    def permits(self, action):
        if self.accounts and not self.actor:
            return False
        if self.role is None:
            return action not in ('submit_review','return_review')
        if self.role == 'reviewer':
            return action in REVIEWER_ACTIONS or action in ('audit','receipt')
        return self.role == 'preparer' and action not in REVIEWER_ACTIONS

    @property
    def restricted_reviewer(self):
        return self.role == 'reviewer' and self.review_scope is not None

    def uncovered(self, run):
        if self.review_scope is None:
            return []
        # Authorize every source assignment before considering payroll mappings.
        require(run['rows'], 'Missing source assignments.')
        source = run['route']['source'] if 'route' in run else '@file'
        missing = {(row['department'], row['location']) for row in run['rows']
                   if (source, row['department'], row['location']) not in self.review_scope}
        return [list(pair) for pair in sorted(missing)]

    def require_coverage(self, run):
        require(not self.uncovered(run), 'Incomplete reviewer coverage. Hold the entire batch.')

    def record(self, run, text):
        if self.role:
            who = self.role.title() + (f' ({self.actor})' if self.actor else '')
            text = who + ' · ' + text
        run['events'].append({'time': now(), 'text': text})
        run['version'] += 1

    def handoff(self, run, action, body):
        if action == 'submit_review':
            require(run['review'] in ('draft','returned'), 'This review has already been submitted.')
            self.require_coverage(run)
            status = run['payee_check']['status']
            require((run['state']=='ready' and status=='matched') or
                    (run['state'] in ('approved','delivered') and status=='recheck'),
                    'Resolve time and payee checks before submitting.')
            self.trusted_payees()
            run.update(review='submitted', review_reason=None)
            if self.accounts:
                run['submitted_by'] = self.actor
            self.record(run, 'Submitted for independent review')
        else:
            require(run['review']=='submitted', 'Wait for the preparer to submit this version.')
            reason = body.get('reason')
            require(reason in RETURN_REASONS, 'Select a valid return reason.')
            run.update(review='returned', review_reason=reason)
            if reason == 'payees':
                run['payee_check'] = dict(status='pending', issues=[])
            self.record(run, 'Returned to preparer · ' + reason)

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.db, timeout=10)) as c, c:
            c.execute('BEGIN IMMEDIATE')
            yield c

    def trusted_payees(self):
        from payees import load_register
        rows, register_id = load_register(self.register_path, self.tenant)
        require(self.register_id == register_id, 'Trusted payee register changed. Stop and investigate.')
        return rows

    def mapping(self, c, route=None):
        if route:
            scope = (self.tenant,route['fingerprint'])
            c.execute('INSERT OR IGNORE INTO api_mappings VALUES (?,?,?)',(*scope,self.initial_mapping))
            return json.loads(c.execute('SELECT mapping FROM api_mappings WHERE tenant=? AND route=?',
                                        scope).fetchone()[0])
        return json.loads(c.execute('SELECT mapping FROM tenants WHERE name=?',(self.tenant,)).fetchone()[0])

    def load(self, c, rid):
        require(type(rid) is int and 0 < rid < 2**63, 'Invalid run ID.')
        row = c.execute('SELECT data FROM runs WHERE tenant=? AND id=?',(self.tenant,rid)).fetchone()
        require(row, 'Run unavailable.')
        run = json.loads(row[0])
        if self.restricted_reviewer:
            require(not self.uncovered(run), 'Run unavailable.')
        return run

    def view(self, selected=None):
        with self.tx() as c:
            self.check_session()
            runs = []
            for data, in c.execute('SELECT data FROM runs WHERE tenant=? ORDER BY id DESC',(self.tenant,)):
                run = json.loads(data)
                if self.review_scope is not None:
                    missing = self.uncovered(run)
                    if self.restricted_reviewer and missing:
                        continue
                    run.update(review_covered=not missing, uncovered_assignments=missing)
                run['review_status'] = review_status(run, covered=run.get('review_covered', True))
                runs.append(run)
            result = dict(tenant=self.tenant, role=self.role, actor=self.actor, demo=self.demo,
                          selected=selected, runs=runs)
            if self.review_scope is not None:
                result['review_scope'] = [list(grant) for grant in sorted(self.review_scope)]
            if self.restricted_reviewer:
                # Only the mapped values in visible runs belong in this response.
                if not any(r['id'] == selected for r in runs):
                    result['selected'] = None
                return dict(result, mapping=None, routeMappings={}, sample='')
            demo = sample().split('\r\n',1)[1]
            maps = {key:json.loads(value) for key,value in c.execute(
                'SELECT route,mapping FROM api_mappings WHERE tenant=?',(self.tenant,))}
            return dict(result, mapping=self.mapping(c), routeMappings=maps,
                        sample=render([[self.aliases.get(k,k) for k in SOURCE]]) + demo)

    def save(self, c, run):
        c.execute('UPDATE runs SET data=? WHERE id=? AND tenant=?',(json.dumps(run),run['id'],self.tenant))

    def open_week(self, c, period):
        for (closed,) in c.execute('SELECT period FROM locks WHERE tenant=?', (self.tenant,)):
            require(abs((iso(period)-iso(closed)).days) >= 7,
                    'Period overlaps an approved week. Adjustments require separate review.')

    def retire(self, c, period, *, overlap=False):
        for (data,) in c.execute('SELECT data FROM runs WHERE tenant=?', (self.tenant,)).fetchall():
            draft = json.loads(data)
            if draft.get('superseded') or draft['state'] not in ('ready', 'blocked'):
                continue
            days = abs((iso(draft['period'])-iso(period)).days)
            if days >= (7 if overlap else 1):
                continue
            reason = 'Overlaps an approved week' if overlap else 'Replaced by another import'
            reset_review(draft)
            draft.update(state='blocked', superseded=True, reason=reason, valid=0)
            for row in draft['rows']:
                row['errors'].append(reason)
            self.record(draft, reason)
            self.save(c, draft)

    def ingest(self, text, *, demo=False, route=None, replace_open=True, signoff=None):
        require(self.permits('import'), 'Only a preparer can import.')
        rows, hours = read_source(text, self.aliases)
        canonical = sorted([r[k] for k in SOURCE] for r in rows)
        if self.role and route:
            require(signoff, 'Missing independent sign-off evidence.')
        if signoff is not None:
            require(route and isinstance(signoff,str) and re.fullmatch('[0-9a-f]{64}',signoff),
                    'Invalid sign-off evidence.')
            canonical = [canonical,signoff]
        fingerprint = digest(json.dumps(canonical).encode())
        with self.tx() as c:
            self.check_session()
            prior = c.execute('SELECT id FROM runs WHERE tenant=? AND fingerprint=?',(self.tenant,fingerprint)).fetchone()
            if prior:
                original = self.load(c,prior[0])
                require(original.get('route') == route, 'Same input already exists on a different route.')
                require(not original.get('superseded'), 'Previously replaced file. Review the latest run.')
                return prior[0]
            period = rows[0]['period']
            self.open_week(c, period)
            if demo:
                require(self.demo and not c.execute('SELECT 1 FROM runs WHERE tenant=?',(self.tenant,)).fetchone(),
                        'Use an empty demo workspace for the guided example.')
            if not replace_open:
                for data, in c.execute('SELECT data FROM runs WHERE tenant=?',(self.tenant,)):
                    existing = json.loads(data)
                    require(existing.get('superseded') or abs((iso(period)-iso(existing['period'])).days)>=7,
                            'Another run covers this week. Review it in the console.')
            self.retire(c, period)
            rid = c.execute('INSERT INTO runs(tenant,fingerprint) VALUES (?,?)',(self.tenant,fingerprint)).lastrowid
            run = dict(id=rid, period=period, hours=hours, rows=rows, version=0, events=[], created=now(),
                       batch=self.tenant+'-'+period+'-'+fingerprint[:12], digest=None)
            if self.role:
                run['review'] = 'draft'
            if self.register_path:
                run['payee_check'] = {}
            transform(run, self.mapping(c,route))
            channel = ''
            if route:
                run.update(route=route, attempts=0)
                channel = f"API {route['source']} → {route['target']} · "
            if signoff:
                run['signoff'] = signoff
                channel += 'Final source sign-off verified · ' + signoff[:12] + ' · '
            self.record(run, channel + f"Imported {len(rows)} entries · {hours} hours · {run['valid']} valid")
            if self.review_scope is not None:
                missing = self.uncovered(run)
                if missing:
                    self.record(run, f'Reviewer coverage incomplete · assignments missing for {len(missing)}'
                                     ' department and location combinations · batch held')
                else:
                    self.record(run, 'Reviewer coverage verified for all source assignments')
            c.execute('INSERT INTO files VALUES (?,?,?)',(rid,'source',text))
            self.save(c,run)
            return rid

    def change(self, rid, version, action, **body):
        require(self.permits(action), 'Action unavailable for this role.')
        with self.tx() as c:
            # A remote side effect may already exist. Keep the receipt or hold
            # even if the operator logged out while the receiver was responding.
            if action not in ('api_hold','api_receipt','sftp_hold','sftp_receipt'):
                self.check_session()
            run = self.load(c,rid)
            require(type(version) is int and version == run['version'], 'Stale review. Refresh before continuing.')
            if action == 'restore':
                require(run.get('superseded'), 'Only replaced drafts can be restored.')
                self.open_week(c,run['period'])
                active = [json.loads(row[0]) for row in c.execute(
                    'SELECT data FROM runs WHERE tenant=?',(self.tenant,))]
                require(any(r['id'] == body.get('current') and r['period'] == run['period']
                            and not r.get('superseded') and r['version'] == body.get('currentVersion')
                            for r in active), 'Draft changed. Refresh before restoring.')
                self.retire(c,run['period'])
                run.update(superseded=False, reason=None)
                transform(run,self.mapping(c,run.get('route')))
                self.record(run,'Draft restored and revalidated with current mappings')
                self.save(c,run)
                return rid
            require(not run.get('superseded'), 'This batch was replaced. Review the latest import.')
            if action in ('submit_review','return_review'):
                self.handoff(run,action,body)
                self.save(c,run)
                return rid
            if self.role and action in ('approve','confirm_payees'):
                require(run['review']=='submitted','Wait for the preparer to submit this version.')
                if self.accounts:
                    require(run.get('submitted_by') == self.accounts.records['preparer']['username']
                            and run['submitted_by'] != self.actor, 'Separate submission required.')
                    run['approved_by'] = self.actor
                run['review'] = 'approved'
            if self.role and action in ('deliver','api_attempt','sftp','ack','reconcile'):
                self.require_coverage(run)
                require(run['review']=='approved', 'This file needs independent approval.')
            if action in ('begin_payees','verify_payees'):
                reset_review(run)
            if action in ('begin_payees', 'verify_payees', 'confirm_payees'):
                from payees import inspect_manifest
                locked = run['state'] in ('approved','delivered')
                require(self.register_path and (run['state']=='ready' or locked)
                        and not run.get('attempts') and run.get('channel') not in ('sftp','manual'),
                        'Check a valid batch before its first transfer attempt.')
                # Save a hold before the browser reads a replacement file. If reading,
                # uploading or validation fails, the previous match stays invalid.
                if action == 'begin_payees':
                    run['payee_check'] = dict(status='pending',issues=[])
                    self.record(run,'Payee review reopened · release paused until rechecked')
                    self.save(c,run)
                    return rid
                if action == 'confirm_payees':
                    require(locked and run['payee_check']['status']=='recheck','Recheck the corrected file first.')
                    self.trusted_payees()
                    run['payee_check']['status'] = 'matched'
                    self.record(run,'Operator reconfirmed payee references for the original locked file')
                    self.save(c,run)
                    return rid
                require(not locked or run['payee_check']['status']!='matched',
                        'Pause release before replacing the client file.')
                issues = inspect_manifest(body.get('csv'), run, self.tenant, self.trusted_payees())
                status = 'held' if issues else ('recheck' if locked else 'matched')
                run['payee_check'] = dict(status=status, issues=issues[:20], count=len(issues))
                message = (f'Payee check held · {len(issues)} problem record(s) · ' + ' / '.join(issues[:3])
                           if issues else 'Payee references matched the trusted register · human approval required')
                self.record(run, message)
                self.save(c,run)
                return rid
            stage = {'map':'blocked','approve':'ready','deliver':'approved','ack':'delivered',
                     'reconcile':'delivered','sftp_receipt':'delivered','sftp':'delivered','sftp_hold':'delivered'}
            if run.get('route'):
                require(action not in ('sftp','sftp_hold','sftp_receipt','ack','reconcile'),
                        'Use the assigned API receipt channel.')
            if action in ('api_attempt','api_hold','api_receipt'):
                require(run.get('route') and run['state']=='delivered' and run['channel']=='api',
                        'Stage the approved API file before sending.')
            elif action == 'correct':
                require(run['state'] in ('ready','blocked'), 'Only draft mappings can be corrected.')
            else:
                require(stage.get(action) == run['state'], 'Action unavailable in this state.')
            if action in ('map', 'correct'):
                group, key, value = body.get('group'), body.get('source'), body.get('target')
                field = next((k for k,v in GROUPS.items() if v == group), None)
                route = run.get('route')
                mapping = self.mapping(c,route)
                require(field and identifier(key) and identifier(value)
                        and any(row[field]==key for row in run['rows']), 'Choose a source and valid target code.')
                old = mapping[group].get(key)
                if action == 'correct':
                    require(old and old == body.get('previous') and old != value,
                            'Verify the existing mapping and supply a different target.')
                else:
                    require(not old, 'Use the correction form to change an existing mapping.')
                require(group != 'workers' or value not in mapping[group].values(), 'Employee already mapped.')
                mapping[group][key] = value
                scope = route['fingerprint'] if route else None
                if scope:
                    c.execute('UPDATE api_mappings SET mapping=? WHERE tenant=? AND route=?',
                              (json.dumps(mapping),self.tenant,scope))
                else:
                    c.execute('UPDATE tenants SET mapping=? WHERE name=?',(json.dumps(mapping),self.tenant))
                for (data,) in c.execute('SELECT data FROM runs WHERE tenant=?',(self.tenant,)).fetchall():
                    other = json.loads(data)
                    if other.get('route',{}).get('fingerprint') != scope:
                        continue
                    if (other['state'] in ('blocked','ready') and not other.get('superseded')
                            and any(r[field]==key for r in other['rows'])):
                        transform(other,mapping)
                        self.record(other, f'Corrected {field} {key} from {old} to {value}' if old else
                               f'Mapped {field} {key} to {value}')
                        self.save(c,other)
                return rid
            if self.register_path and action in ('approve','deliver','api_attempt','sftp','ack','reconcile'):
                self.trusted_payees()
                require(run.get('payee_check',{}).get('status') == 'matched',
                        'Verify the client payee references before approval or release.')
            if action == 'approve':
                self.open_week(c,run['period'])
                try:
                    c.execute('INSERT INTO locks VALUES (?,?,?)',(self.tenant,run['period'],rid))
                except sqlite3.IntegrityError:
                    raise Invalid('Another batch is approved for this period.') from None
                self.retire(c, run['period'], overlap=True)
                artifact = export(run)
                run.update(state='approved',digest=digest(artifact.encode()))
                c.execute('INSERT INTO files VALUES (?,?,?)',(rid,'export',artifact))
                self.record(run,'Approved and locked payroll file · '+run['digest'][:12])
            else:
                # Incoming receipts and holds must be recorded even when the local
                # register goes offline after a write. Always check the export digest.
                artifact = self.file(c,run,'export',release=False)
                if action == 'deliver':
                    c.execute('INSERT INTO files VALUES (?,?,?)',(rid,'outbox',artifact))
                    run.update(state='delivered',channel='api' if run.get('route') else 'local')
                    self.record(run,'Staged in local outbox · awaiting receipt')
                elif action == 'api_attempt':
                    run['attempts'] += 1
                    self.record(run, f"API attempt {run['attempts']} · check {run['route']['target']} for receipt")
                elif action == 'api_hold':
                    run['api_confirmed'] = body['confirmed']
                    self.record(run, 'API held · '+body['reason'])
                elif action == 'sftp':
                    destination = body.get('destination')
                    require(isinstance(destination, str) and re.fullmatch('[0-9a-f]{64}', destination),
                            'Invalid destination.')
                    require(run['channel'] in ('local','sftp'), 'Use the assigned receipt channel.')
                    require(run['channel'] == 'local' or run.get('destination') == destination,
                            'SFTP destination changed. Restore the original endpoint before retrying.')
                    run.update(channel='sftp', destination=destination)
                    self.record(run, 'SFTP attempt · pinned endpoint ' + destination[:12])
                elif action == 'sftp_hold':
                    require(run['channel'] == 'sftp', 'SFTP is not assigned.')
                    self.record(run, 'SFTP export verified · awaiting receipt' if body.get('pending')
                           else 'SFTP result unconfirmed · inspect the transfer before retrying')
                else:
                    if action == 'api_receipt':
                        run['api_confirmed'] = True
                    simulated = action == 'ack'
                    require((action == 'sftp_receipt') == (run['channel'] == 'sftp'),
                            'Use the assigned receipt channel.')
                    if simulated:
                        require(self.demo and run['channel'] == 'local', 'Use the assigned receipt channel.')
                        run.update(channel='simulated')
                    elif action == 'reconcile':
                        run.update(channel='manual')
                    receipt = simulated_receipt(artifact) if simulated else body.get('csv')
                    try:
                        check_receipt(artifact, receipt)
                    except Invalid as exc:
                        # Keep the rejected attempt visible without trusting its contents.
                        self.record(run,'Receipt held · '+str(exc))
                        self.save(c,run)
                        c.commit()
                        raise
                    c.execute('INSERT INTO files VALUES (?,?,?)',(rid,'receipt',receipt))
                    run.update(state='reconciled')
                    label = {'ack':'Simulated','sftp_receipt':'SFTP','api_receipt':'API','reconcile':'Manual'}
                    self.record(run,label[action]+' receipt matched every entry · '+run['hours']+' hours')
            self.save(c,run)
            return rid

    def file(self,c,run,kind,*,release=True):
        row = c.execute('SELECT data FROM files WHERE run=? AND kind=?',(run['id'],kind)).fetchone()
        require(row,'File unavailable.')
        if kind in ('export','outbox'):
            if release and self.role:
                self.require_coverage(run)
                require(run.get('review')=='approved', 'This file needs independent approval.')
                if self.accounts:
                    require(run.get('approved_by') == self.accounts.records['reviewer']['username']
                            and run.get('submitted_by') == self.accounts.records['preparer']['username'],
                            'Missing account approval.')
            if release and self.register_path:
                self.trusted_payees()
                require(run.get('payee_check',{}).get('status') == 'matched', 'Payee check required.')
            require(digest(row[0].encode())==run['digest'],'Export integrity failed.')
        return row[0]

    def download(self,rid,kind):
        require(self.permits(kind), 'Download unavailable for this role.')
        with self.tx() as c:
            self.check_session()
            run = self.load(c,rid)
            if kind == 'audit':
                check = run.get('payee_check',{})
                status = review_status(run, covered=not self.uncovered(run))+' · '+run['hours']+' hours'
                if check:
                    status += (f"\n\nPayee checks {check['status']} · {check.get('count',0)} issue record(s)"
                               f" · {len(run['rows'])-run['valid']} time exception(s)")
                return '# '+run['batch']+'\n\n'+status+'\n\n'+(
                    run['digest'] or 'Draft')+'\n\n'+'\n'.join('- '+r['time']+' '+r['text'] for r in run['events'])+'\n'
            require(kind in ('export','receipt','outbox'),'Unknown file.')
            return self.file(c,run,kind)
