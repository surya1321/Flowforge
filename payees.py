"""Independent checks for synthetic payee references. Never move money."""
import json
import re
from pathlib import Path

from payroll import Invalid, digest, identifier, parse, render, require

DETAILS = ('employee', 'beneficiary', 'bank_ref', 'account_ref', 'currency')
COLUMNS = ('tenant', 'period', 'worker', *DETAILS)
EXAMPLE = Path(__file__).with_name('examples') / 'practice-payees.json'
MESSAGES = {
    'employee': 'employee ID differs',
    'beneficiary': 'beneficiary differs',
    'bank_ref': 'bank reference differs',
    'account_ref': 'account reference differs',
    'currency': 'currency differs',
}


def _unique(items):
    require(len(dict(items)) == len(items), 'Repeated key in trusted register.')
    return dict(items)


def load_register(path, tenant):
    try:
        raw = path.read_bytes()
        require(len(raw) <= 500_000, 'Trusted register too large.')
        doc = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError):
        raise Invalid('Trusted register unreadable. Check the local test file.') from None
    require(isinstance(doc, dict) and set(doc) == {'tenant', 'payees'} and doc['tenant'] == tenant,
            'Trusted register must belong to this workspace.')
    rows = doc['payees']
    require(isinstance(rows, dict) and 0 < len(rows) <= 2000, 'Invalid payee list.')
    for worker, row in rows.items():
        require(identifier(worker) and isinstance(row, dict) and set(row) == set(DETAILS)
                and all(identifier(row[k]) for k in DETAILS)
                and re.fullmatch('[A-Z]{3}', row['currency'])
                and all(row[k].startswith(prefix) and len(row[k]) > len(prefix)
                        for k, prefix in [('bank_ref','BANK-'),('account_ref','ACCT-'),('beneficiary','PAY-')]),
                'Use synthetic payee references and a three-letter currency.')
    for key in ('employee','beneficiary','account_ref'):
        require(len({row[key] for row in rows.values()}) == len(rows), 'Shared payee identifiers require review.')
    return rows, digest(json.dumps(doc, sort_keys=True).encode())


def inspect_manifest(text, run, tenant, trusted):
    """Return only line numbers and fixed reason codes. Discard all supplied values."""
    try:
        rows = parse(text, COLUMNS, limit=500_000)
    except (Invalid, UnicodeError):
        return ['Invalid client file. Use the exact sample headings and one row per worker.']
    required = {r['worker']:r['mapped']['worker'] for r in run['rows']}
    seen = set()
    issues = []
    for line, row in enumerate(rows, 2):
        worker = row['worker']
        reasons = []
        if worker in seen:
            reasons.append('duplicate worker')
        seen.add(worker)
        if row['tenant'] != tenant or row['period'] != run['period']:
            reasons.append('wrong workspace or pay period')
        if worker not in required or worker not in trusted:
            reasons.append('worker outside batch or register')
        else:
            expected = trusted[worker]
            if required[worker] != expected['employee']:
                reasons.append('payroll mapping differs from register')
            reasons.extend(MESSAGES[key] for key in DETAILS if row[key] != expected[key])
        if reasons:
            issues.append(f"Record {line} · " + ', '.join(reasons))
    if set(required) - seen:
        issues.append(f'{len(set(required)-seen)} missing worker(s)')
    return issues


def exercise(run, tenant, incorrect=False):
    """A second fictitious client feed, separate from the trusted fixture."""
    rows = [COLUMNS]
    for worker in sorted({row['worker'] for row in run['rows']}):
        require(re.fullmatch('W00[1-8]', worker), 'Use the practice API data for sample instructions.')
        n = int(worker[1:])
        account = 'ACCT-999' if incorrect and len(rows) == 1 else f'ACCT-{n:03}'
        rows.append([tenant,run['period'],worker,f'E{1000+n}',f'PAY-{n:03}',f'BANK-{n:03}',account,'USD'])
    return render(rows)
