"""Run independent synthetic API contracts through the operator workflow."""
import http.client
import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

import connectors
from api_lab import count_batches, lab
from connectors import Routes
from payroll import Bridge, Invalid, check_receipt, simulated_receipt
from server import serve


WEEK = '2027-01-03'

# Independent expected allocations, so inverse mistakes in the writer and
# receipt decoder cannot cancel one another in a round trip.
EXPECTED = {
    'TimeDesk': [
        ('TD001', 'E1001', '2026-12-31', 'REG', 'D10', 'WH1', '8.00'),
        ('TD002', 'E1002', '2027-01-01', 'REG', 'D30', 'WH2', '7.50'),
        ('TD003', 'E1003', '2027-01-02', 'PTO', 'D20', 'WH1', '8.00'),
        ('TD004', 'E1004', '2027-01-03', 'OT', 'D10', 'WH2', '4.25'),
    ],
    'ShiftGrid': [
        ('SG001', 'E1005', '2026-12-31', 'REG', 'D20', 'WH2', '8.00'),
        ('SG002', 'E1006', '2027-01-01', 'REG', 'D10', 'WH1', '6.50'),
        ('SG003', 'E1007', '2027-01-02', 'REG', 'D30', 'WH2', '5.50'),
        ('SG004', 'E1008', '2027-01-03', 'PTO', 'D30', 'WH1', '5.50'),
    ],
}


def read_receiver(endpoint, batch):
    client = http.client.HTTPConnection('127.0.0.1', endpoint['port'], timeout=4)
    try:
        headers = ({'Authorization': 'Bearer ' + endpoint['token']} if endpoint['auth'] == 'bearer'
                   else {'X-API-Key': endpoint['token']})
        client.request('GET', endpoint['path'] + '/' + batch, headers=headers)
        return json.loads(client.getresponse().read())
    finally:
        client.close()



def current(store):
    return store.view()['runs'][0]


def stage(store, rid):
    for action in ('approve', 'deliver'):
        store.change(rid, current(store)['version'], action)
    return current(store)['version']


class RouteTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.provider = Path(scratch.name) / 'receiver.db'
        self.db = Path(scratch.name) / 'payroll.db'

    def assert_wire_values(self, endpoint, batch, source):
        receipt = read_receiver(endpoint, batch)
        expected = EXPECTED[source]
        if endpoint['adapter'] == 'ledger':
            self.assertEqual((receipt['reference'], receipt['weekEnding']), (batch, WEEK))
            columns = ('ref', 'person', 'workDate', 'payCode', 'department', 'location', 'hundredths')
            actual = receipt['earnings']
            expected = [(*line[:-1], int(line[-1].replace('.', ''))) for line in expected]
        else:
            self.assertEqual((receipt['batch'], receipt['period']), (batch, WEEK))
            columns = ('entry', 'employee', 'date', 'earning', 'cost_center', 'site', 'hours')
            actual = receipt['lines']
        self.assertCountEqual([tuple(row[k] for k in columns) for row in actual], expected)

    def test_each_source_can_feed_each_destination(self):
        with lab(self.provider) as config:
            routes = Routes(config)
            for source, hours in [('TimeDesk', '27.75'), ('ShiftGrid', '25.50')]:
                for target in ('PayDesk', 'WageHub'):
                    with self.subTest(source=source, target=target):
                        store = Bridge(self.db, source + target)
                        before = count_batches(self.provider, target)
                        rid = routes.pull(store, source, target, WEEK)
                        run = current(store)
                        self.assertEqual((run['state'], run['valid'], run['hours']),
                                         ('ready', 4, hours))
                        self.assertEqual(run['route']['source'], source)
                        self.assertEqual(run['route']['target'], target)
                        version = stage(store, rid)
                        self.assertEqual(routes.sync(store, rid, version), rid)
                        self.assertEqual(current(store)['state'], 'reconciled')
                        self.assertEqual(routes.pull(store, source, target, WEEK), rid)
                        self.assertEqual(len(store.view()['runs']), 1)
                        self.assertEqual(count_batches(self.provider, target), before + 1)
                        check_receipt(store.download(rid, 'export'), store.download(rid, 'receipt'))
                        self.assert_wire_values(config['targets'][target], run['batch'], source)
                        audit = store.download(rid, 'audit')
                        self.assertIn('API', audit)
                        for endpoint in (config['sources'][source], config['targets'][target]):
                            self.assertNotIn(endpoint['token'], audit + json.dumps(store.view()))

    def test_no_bypass_or_delivery_before_review(self):
        store = Bridge(self.db)
        with lab(self.provider) as config:
            routes = Routes(config)
            rid = routes.pull(store, 'TimeDesk', 'PayDesk', WEEK)
            draft = current(store)['version']
            with self.assertRaises(Invalid):
                routes.sync(store, rid, draft)
            version = stage(store, rid)
            with self.assertRaises(Invalid):
                routes.sync(store, rid, draft)
            acceptance = simulated_receipt(store.download(rid, 'export'))
            for action in ('ack', 'reconcile', 'sftp'):
                with self.subTest(action=action), self.assertRaises(Invalid):
                    store.change(rid, version, action, csv=acceptance, destination='a' * 64)
            self.assertEqual(current(store)['state'], 'delivered')
            self.assertEqual(count_batches(self.provider), 0)
            self.assertEqual(routes.sync(store, rid, version), rid)

    def test_endpoint_identity_cannot_change_after_approval(self):
        store = Bridge(self.db)
        with lab(self.provider) as config:
            routes = Routes(config)
            rid = routes.pull(store, 'ShiftGrid', 'WageHub', WEEK)
            version = stage(store, rid)
            altered = deepcopy(config)
            altered['targets']['WageHub']['path'] = '/v3/replacement'
            with patch('connectors.request') as network:
                with self.assertRaises(Invalid):
                    Routes(altered).sync(store, rid, version)
                network.assert_not_called()
            self.assertEqual(count_batches(self.provider), 0)

    def test_lost_response_and_restart_do_not_resend(self):
        store = Bridge(self.db)
        original = connectors.request
        writes = []

        def lose_reply(endpoint, method, path, body=None, key=None):
            response = original(endpoint, method, path, body, key)
            if method == 'POST':
                self.assertEqual(response[0], 202)
                writes.append(path)
                raise Invalid('Lost response after acceptance.')
            return response

        with lab(self.provider) as config:
            routes = Routes(config)
            rid = routes.pull(store, 'TimeDesk', 'PayDesk', WEEK)
            version = stage(store, rid)
            with patch('connectors.request', side_effect=lose_reply), self.assertRaises(Invalid):
                routes.sync(store, rid, version)
            self.assertEqual(len(writes), 1)
            self.assertEqual(count_batches(self.provider, 'PayDesk'), 1)
            self.assertEqual(current(store)['state'], 'delivered')

        resumed = Bridge(self.db)
        with lab(self.provider) as restarted:
            routes = Routes(restarted)
            with patch('connectors.request', side_effect=lose_reply):
                routes.sync(resumed, rid, current(resumed)['version'])
            self.assertEqual(len(writes), 1)
            self.assertEqual(count_batches(self.provider, 'PayDesk'), 1)
            self.assertEqual(current(resumed)['state'], 'reconciled')

    def test_incomplete_pages_and_bad_credentials_create_no_draft(self):
        store = Bridge(self.db)
        original = connectors.request

        def truncate(endpoint, method, path, body=None, key=None):
            status, data = original(endpoint, method, path, body, key)
            self.assertTrue(data['next'])
            data['next'] = None
            return status, data

        with lab(self.provider) as config:
            routes = Routes(config)
            with patch('connectors.request', side_effect=truncate), self.assertRaises(Invalid):
                routes.pull(store, 'TimeDesk', 'PayDesk', WEEK)
            wrong = deepcopy(config)
            wrong['sources']['ShiftGrid']['token'] = 'incorrect-test-token'
            with self.assertRaises(Invalid):
                Routes(wrong).pull(store, 'ShiftGrid', 'WageHub', WEEK)
            self.assertEqual(store.view()['runs'], [])
            self.assertEqual(count_batches(self.provider), 0)

    def test_receipt_with_same_hours_but_different_employee_stays_open(self):
        store = Bridge(self.db)
        original = connectors.request

        def corrupt(endpoint, method, path, body=None, key=None):
            status, data = original(endpoint, method, path, body, key)
            if method == 'GET' and status == 200:
                data['earnings'][0]['person'] = 'Different'
            return status, data

        with lab(self.provider) as config:
            routes = Routes(config)
            rid = routes.pull(store, 'ShiftGrid', 'WageHub', WEEK)
            version = stage(store, rid)
            with patch('connectors.request', side_effect=corrupt), self.assertRaises(Invalid):
                routes.sync(store, rid, version)
            self.assertEqual(current(store)['state'], 'delivered')
            self.assertEqual(count_batches(self.provider, 'WageHub'), 1)
            # A previously observed receipt vanishes. We must not post another batch.
            with patch('connectors.request', return_value=(404, {})) as network:
                with self.assertRaises(Invalid):
                    routes.sync(store, rid, current(store)['version'])
                self.assertEqual(network.call_count, 1)
            routes.sync(store, rid, current(store)['version'])
            self.assertEqual(current(store)['state'], 'reconciled')
            self.assertEqual(count_batches(self.provider, 'WageHub'), 1)

    def test_signoff_revoked_after_review_blocks_the_write(self):
        store = Bridge(self.db)
        original = connectors.request

        def revoke(endpoint, method, path, body=None, key=None):
            status, data = original(endpoint, method, path, body, key)
            if endpoint['adapter'] == 'shifts':
                data['results'][0]['signed'] = False
            return status, data

        with lab(self.provider) as config:
            routes = Routes(config)
            rid = routes.pull(store, 'ShiftGrid', 'WageHub', WEEK)
            version = stage(store, rid)
            with patch('connectors.request', side_effect=revoke), self.assertRaises(Invalid):
                routes.sync(store, rid, version)
            self.assertEqual(count_batches(self.provider), 0)
            self.assertEqual(current(store)['state'], 'delivered')
            self.assertIn('sign-off', store.download(rid, 'audit'))

    def test_registered_configuration_rejects_another_tenant_and_changed_destination(self):
        store = Bridge(self.db, 'Client')
        registry = self.db.parent / 'connections.json'
        with lab(self.provider) as config:
            config.pop('lab_id')
            config['tenant'] = store.tenant
            credentials = {}
            for group in ('sources', 'targets'):
                for name, spec in config[group].items():
                    spec['account'] = 'Company1'
                    spec['token_env'] = 'FLOWFORGE_' + name.upper()
                    credentials[spec['token_env']] = spec.pop('token')
            registry.write_text(json.dumps(config))
            with patch.dict('os.environ', credentials):
                with self.assertRaises(Invalid):
                    Routes.from_file(registry, 'Other')
                routes = Routes.from_file(registry, store.tenant)
                rid = routes.pull(store, 'TimeDesk', 'WageHub', WEEK)
                version = stage(store, rid)
                for change in ({'account': 'Company2'}, {'port': config['targets']['PayDesk']['port']}):
                    altered = deepcopy(config)
                    altered['targets']['WageHub'].update(change)
                    registry.write_text(json.dumps(altered))
                    with patch('connectors.request') as network, self.assertRaises(Invalid):
                        Routes.from_file(registry, store.tenant).sync(store, rid, version)
                    network.assert_not_called()
                self.assertEqual(count_batches(self.provider), 0)
                routes.sync(store, rid, version)
                self.assertEqual(count_batches(self.provider, 'WageHub'), 1)

    def test_console_rejects_anonymous_pulls_and_route_overrides(self):
        store = Bridge(self.db)
        with lab(self.provider) as config, serve(store, routes=Routes(config)) as console:
            worker = Thread(target=console.serve_forever, args=(0.03,), daemon=True)
            worker.start()

            def submit(action, payload, authorized=True):
                client = http.client.HTTPConnection('127.0.0.1', console.server_port, timeout=5)
                try:
                    headers = {'Authorization': 'Bearer ' + console.token} if authorized else {}
                    client.request('POST', '/api/' + action, json.dumps(payload), headers)
                    response = client.getresponse()
                    text = response.read().decode()
                    for group in ('sources', 'targets'):
                        for endpoint in config[group].values():
                            self.assertNotIn(endpoint['token'], text)
                    return response.status
                finally:
                    client.close()

            try:
                args = dict(source='TimeDesk', target='PayDesk', period=WEEK)
                self.assertEqual(submit('pull', args, authorized=False), 401)
                self.assertEqual(submit('pull', dict(args, port=9000)), 400)
                self.assertEqual(store.view()['runs'], [])
                self.assertEqual(submit('pull', args), 200)
                rid = current(store)['id']
                sync = dict(id=rid, version=stage(store, rid))
                self.assertEqual(submit('sync', sync, authorized=False), 401)
                self.assertEqual(submit('sync', dict(sync, target='WageHub')), 400)
                self.assertEqual(count_batches(self.provider), 0)
                self.assertEqual(submit('sync', sync), 200)
                self.assertEqual(count_batches(self.provider, 'PayDesk'), 1)
                self.assertEqual(count_batches(self.provider, 'WageHub'), 0)
            finally:
                console.shutdown()
                worker.join()
