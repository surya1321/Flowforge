"""Run four fixed, synthetic OpenAPI handoffs in a disposable local environment."""
import json
import sqlite3
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from api_lab import count_batches, lab
from connectors import Routes
from payroll import Bridge, Invalid, TARGET, check_receipt, parse, require
from spec_builder import design, example_document

WEEK = '2027-01-03'
TENANT = 'Orchard'
TOTALS = {'TimeDesk': '27.75', 'ShiftGrid': '25.50'}
TARGETS = ('PayDesk', 'WageHub')

# Independent fixtures. Do not derive expected values from the adapter, the
# current crosswalk or the imported data. One mismatch stops test approval.
# entry, worker, day, code, department, location, hours, employee, earning, cost center, site
EXPECTED = {
    'TimeDesk': [
        ('TD001', 'W001', '2026-12-31', 'Regular', 'Cold', 'East', '8.00', 'E1001', 'REG', 'D10', 'WH1'),
        ('TD002', 'W002', '2027-01-01', 'Regular', 'Dispatch', 'West', '7.50', 'E1002', 'REG', 'D30', 'WH2'),
        ('TD003', 'W003', '2027-01-02', 'Leave', 'Fresh', 'East', '8.00', 'E1003', 'PTO', 'D20', 'WH1'),
        ('TD004', 'W004', '2027-01-03', 'Overtime', 'Cold', 'West', '4.25', 'E1004', 'OT', 'D10', 'WH2'),
    ],
    'ShiftGrid': [
        ('SG001', 'W005', '2026-12-31', 'Regular', 'Fresh', 'West', '8.00', 'E1005', 'REG', 'D20', 'WH2'),
        ('SG002', 'W006', '2027-01-01', 'Regular', 'Cold', 'East', '6.50', 'E1006', 'REG', 'D10', 'WH1'),
        ('SG003', 'W007', '2027-01-02', 'Regular', 'Dispatch', 'West', '5.50', 'E1007', 'REG', 'D30', 'WH2'),
        ('SG004', 'W008', '2027-01-03', 'Leave', 'Dispatch', 'East', '5.50', 'E1008', 'PTO', 'D30', 'WH1'),
    ],
}


def _build(fixtures, source, target):
    documents = {}
    expected = {'tenant': TENANT}
    names = {'sources': source, 'targets': target}
    for group, name in names.items():
        server = fixtures[group][name]
        documents[group[:-1]] = json.dumps(example_document(server['adapter'], server['port']))
        endpoint = {k: server[k] for k in ('adapter', 'path', 'port', 'auth')}
        endpoint.update(token_env='FLOWFORGE_' + name.upper(), account='Lab')
        expected[group] = {name: endpoint}

    result = design(documents, TENANT)
    require(not result['issues'] and result['registry'] == expected, 'Unexpected lab registry.')
    # Only after the entire registry matches the four lab contract definitions
    # may it use a temporary key. Never resolve environment variables here.
    registry = result['registry']
    for group, name in names.items():
        spec = registry[group][name]
        del spec['token_env']
        spec['token'] = fixtures[group][name]['token']
    return Routes(registry)


def _verify_draft(run, source):
    require(run['state'] == 'ready' and run['period'] == WEEK and run['hours'] == TOTALS[source],
            'Unexpected fixture state, week or total.')
    observed = []
    for row in run['rows']:
        require(row['approved'] == row['signed_off'] == 'Y' and row['period'] == WEEK,
                'Missing fixture approval or sign-off.')
        mapped = row['mapped']
        observed.append((row['entry'], row['worker'], row['day'], row['code'], row['department'],
                         row['location'], row['hours'], mapped['worker'], mapped['code'],
                         mapped['department'], mapped['location']))
    require(sorted(observed) == EXPECTED[source], 'Time entries or crosswalk changed.')


class Held(Invalid):
    """A fixed phase name that can be displayed without disclosing provider errors."""


@contextmanager
def _stage(label):
    try:
        yield
    except (Invalid, OSError, sqlite3.Error):
        raise Held(label) from None


def _exercise(root, provider, fixtures, source, target):
    with _stage('configuration'):
        routes = _build(fixtures, source, target)
        store = Bridge(root / f'{source}-{target}.db', TENANT)
        before = count_batches(provider, target)
    with _stage('import'):
        rid = routes.pull(store, source, target, WEEK)
        run = store.view()['runs'][0]
    with _stage('approval'):
        _verify_draft(run, source)
        store.change(rid, run['version'], 'approve')
    with _stage('export'):
        artifact = store.download(rid, 'export')
        expected = [(run['batch'], WEEK, row[0], row[7], row[2], *row[8:], row[6])
                    for row in EXPECTED[source]]
        actual = [tuple(row[k] for k in TARGET) for row in parse(artifact, TARGET)]
        require(sorted(actual) == expected, 'Unexpected export allocation.')
    with _stage('delivery'):
        store.change(rid, store.view()['runs'][0]['version'], 'deliver')
        routes.sync(store, rid, store.view()['runs'][0]['version'])
        check_receipt(artifact, store.download(rid, 'receipt'))
    with _stage('replay'):
        replay = routes.pull(store, source, target, WEEK)
        runs = store.view()['runs']
        require(replay == rid and len(runs) == 1 and runs[0]['state'] == 'reconciled'
                and count_batches(provider, target) == before + 1, 'Reconciliation or replay failed.')


def prove():
    """Exercise only the built-in fixtures. Never accept operator data or endpoints."""
    cases = []
    with TemporaryDirectory(prefix='flowforge-proof-') as temp:
        root = Path(temp)
        provider = root / 'providers.db'
        with lab(provider) as fixtures:
            for source, hours in TOTALS.items():
                for target in TARGETS:
                    case = dict(source=source, target=target, hours='0.00', state='held')
                    try:
                        _exercise(root, provider, fixtures, source, target)
                    except Held as exc:
                        case['stage'] = str(exc)
                    except (Invalid, OSError, sqlite3.Error):
                        case['stage'] = 'check'
                    else:
                        case.update(hours=hours, state='reconciled')
                    cases.append(case)
    return dict(passed=sum(c['state'] == 'reconciled' for c in cases), total=len(cases), cases=cases)


def main(argv=()):
    if argv:
        if len(argv) == 1 and argv[0] in ('-h', '--help'):
            print(__doc__)
            return 0
        print('This lab accepts no inputs. Only the four built-in fixtures are tested.', file=sys.stderr)
        return 2
    result = prove()
    print(json.dumps(result, indent=2))
    return 0 if result['passed'] == result['total'] == 4 else 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
