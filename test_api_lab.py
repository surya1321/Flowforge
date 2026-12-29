"""Black-box contract tests for the four independent synthetic HTTP services."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api_lab import count_batches, lab


def request(endpoint, method, suffix='', payload=None, key=None, token=None):
    secret = token if token is not None else endpoint['token']
    headers = ({'Authorization': 'Bearer ' + secret} if endpoint['auth'] == 'bearer'
               else {'X-API-Key': secret})
    if key:
        headers['Idempotency-Key'] = key
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode() if payload else None
    if data:
        headers['Content-Type'] = 'application/json'
    connection = HTTPConnection('127.0.0.1', endpoint['port'], timeout=3)
    try:
        connection.request(method, endpoint['path'] + suffix, body=data, headers=headers)
        result = connection.getresponse()
        return result.status, json.loads(result.read())
    finally:
        connection.close()


def batch(hours='7.25'):
    line = dict(entry='TD001', employee='E1001', date='2026-12-24', earning='REG',
                cost_center='D10', site='WH1', hours=hours)
    return dict(batch='run-1', period='2026-12-27', lines=[line])


def ledger(amount=725):
    entry = dict(ref='TD001', person='E1001', workDate='2026-12-24', payCode='REG',
                 department='D10', location='WH1', hundredths=amount)
    return dict(reference='run-1', weekEnding='2026-12-27', earnings=[entry])


class LocalProviders(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / 'fixtures.db'

    def test_independent_services_and_credentials(self):
        with lab(self.db) as cfg:
            providers = [*cfg['sources'].values(), *cfg['targets'].values()]
            self.assertEqual(len({p['port'] for p in providers}), 4)
            self.assertEqual(len({p['token'] for p in providers}), 4)
            for i, endpoint in enumerate(providers):
                self.assertEqual(request(endpoint, 'GET', token=providers[i-1]['token']), (401, {}))
        for endpoint in providers:
            self.assertNotIn(endpoint['token'].encode(), self.db.read_bytes())

    def test_source_contracts_and_page_chain(self):
        with lab(self.db) as cfg:
            time = cfg['sources']['TimeDesk']
            shifts = cfg['sources']['ShiftGrid']
            query = '?period=2026-12-27'
            status, first = request(time, 'GET', query)
            self.assertEqual(status, 200)
            status, second = request(time, 'GET', query + '&cursor=' + first['next'])
            self.assertEqual(status, 200)
            self.assertIsNone(second['next'])
            entries = first['items'] + second['items']
            self.assertEqual(len({e['entry'] for e in entries}), 4)
            self.assertEqual(first['total'], second['total'])
            self.assertEqual(first['total'], len(entries))
            self.assertEqual(sum(Decimal(e['hours']) for e in entries), Decimal('27.75'))
            self.assertEqual(request(time, 'GET', query + '&cursor=unknown')[0], 400)
            self.assertEqual(request(time, 'GET', '?period=2026-02-30')[0], 400)
            status, body = request(shifts, 'POST', payload={'weekEnding': '2026-12-27'})
            self.assertEqual((status, body['count']), (200, 4))
            self.assertEqual(sum(e['minutes'] for e in body['results']), 1530)
            self.assertTrue(all(e['approved'] is True and e['signed'] is True for e in body['results']))
            duplicate = b'{"weekEnding":"2026-12-20","weekEnding":"2026-12-27"}'
            self.assertEqual(request(shifts, 'POST', payload=duplicate)[0], 400)

    def test_same_reference_scoped_to_destination_and_restart(self):
        with lab(self.db) as cfg:
            pay, wage = cfg['targets']['PayDesk'], cfg['targets']['WageHub']
            self.assertEqual(request(pay, 'GET', '/run-1')[0], 404)
            self.assertEqual(request(pay, 'POST', '', batch(), 'run-1'), (202, {'reference': 'run-1'}))
            self.assertEqual(request(pay, 'POST', '', batch('8.00'), 'run-1')[0], 409)
            self.assertEqual(request(wage, 'GET', '/run-1')[0], 404)
            self.assertEqual(request(wage, 'PUT', '/run-1', ledger(), 'run-1')[0], 202)
            self.assertEqual(count_batches(self.db), 2)
        with lab(self.db) as restart:
            self.assertEqual(restart['lab_id'], cfg['lab_id'])
            pay, wage = restart['targets']['PayDesk'], restart['targets']['WageHub']
            self.assertNotEqual(pay['token'], cfg['targets']['PayDesk']['token'])
            self.assertEqual(request(pay, 'POST', '', batch(), 'run-1')[0], 202)
            self.assertEqual(request(wage, 'PUT', '/run-1', ledger(), 'run-1')[0], 202)
            self.assertEqual(request(wage, 'PUT', '/run-1', ledger(800), 'run-1')[0], 409)
            self.assertEqual(count_batches(self.db, 'PayDesk'), 1)
            self.assertEqual(count_batches(self.db, 'WageHub'), 1)
            expected = batch()
            expected['lines'][0]['status'] = 'accepted'
            self.assertEqual(request(pay, 'GET', '/run-1'), (200, expected))
            expected = ledger()
            expected['earnings'][0]['accepted'] = True
            self.assertEqual(request(wage, 'GET', '/run-1'), (200, expected))

    def test_concurrent_dispatch_one_effect(self):
        with lab(self.db) as cfg:
            pay = cfg['targets']['PayDesk']
            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(lambda _: request(pay, 'POST', '', batch(), 'run-1')[0], range(8)))
            self.assertEqual(results, [202] * 8)
            self.assertEqual(count_batches(self.db), 1)

    def test_reject_missing_keys_wrong_units_and_malformed_batches(self):
        with lab(self.db) as cfg:
            pay, wage = cfg['targets']['PayDesk'], cfg['targets']['WageHub']
            self.assertEqual(request(pay, 'POST', '', batch())[0], 400)
            self.assertEqual(request(pay, 'POST', '', batch(), 'other')[0], 400)
            self.assertEqual(request(wage, 'PUT', '/other', ledger(), 'run-1')[0], 400)
            for invalid in (True, 0, 2401, '725', 7.25):
                self.assertEqual(request(wage, 'PUT', '/run-1', ledger(invalid), 'run-1')[0], 400)
            duplicate = batch()
            duplicate['lines'] *= 2
            for invalid in (batch(7.25), batch('NaN'), batch('0.00'), duplicate, b'not JSON'):
                self.assertEqual(request(pay, 'POST', '', invalid, 'run-1')[0], 400)
            self.assertEqual(count_batches(self.db), 0)
