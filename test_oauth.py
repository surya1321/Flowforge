"""No credentials, payroll systems or external connections needed."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from api_lab import Handler, count_batches, lab
from connectors import Routes, request
from payroll import Bridge, Invalid


WEEK = '2027-01-03'


class Renewable(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.db = self.root/'ledger.db'
        self.bridge = Bridge(self.root/'demo.db')
        self.config = self.enterContext(lab(self.db, oauth=True))
        self.routes = Routes(self.config)
        self.src = self.routes.endpoints['sources']['TimeDesk']

    def stage(self):
        rid = self.routes.pull(self.bridge, 'TimeDesk', 'PayDesk', WEEK)
        for action in ('approve','deliver'):
            self.bridge.change(rid, self.run_data()['version'], action)
        return rid

    def run_data(self):
        return self.bridge.view()['runs'][0]

    def test_grants_expire_per_endpoint_and_renew_once_across_threads(self):
        source = self.src['token']
        other = self.routes.endpoints['targets']['PayDesk']['token']
        with patch('oauth_client.monotonic', return_value=1) as clock:
            first = source.get()
            clock.return_value = 54
            self.assertEqual(source.get(), first)
            self.assertNotEqual(other.get(), first)
            clock.return_value = 55
            with ThreadPoolExecutor(max_workers=6) as pool:
                new = list(pool.map(lambda _: source.get(), range(6)))
            self.assertEqual(len(set(new)), 1)
            self.assertNotEqual(new[0], first)
            source.reject(first)
            self.assertEqual(source.get(), new[0])
        self.assertEqual(request(self.src, 'GET', '/v1/time?period='+WEEK)[0], 200)

    def test_expired_issuer_grant_is_replaced_when_fetching_time(self):
        source = self.src['token']
        with patch('api_lab.monotonic',return_value=10) as clock:
            first = source.get()
            clock.return_value = 70
            self.assertEqual(request(self.src, 'GET','/v1/time?period='+WEEK)[0],200)
            self.assertNotEqual(source.get(), first)

    def test_invalid_grant_held_and_redacted(self):
        rid = self.stage()
        config = deepcopy(self.config)
        config['targets']['PayDesk']['token'] = 'deliberately-wrong-test-secret'
        with self.assertRaisesRegex(Invalid,'grant failed') as exc:
            Routes(config).sync(self.bridge, rid, self.run_data()['version'])
        self.assertNotIn('deliberately-wrong-test-secret', str(exc.exception)+self.bridge.download(rid, 'audit'))
        self.assertEqual(count_batches(self.db), 0)
        self.routes.sync(self.bridge, rid, self.run_data()['version'])
        self.assertEqual(count_batches(self.db), 1)

    def test_malformed_issuer_and_expired_grants_never_reach_api(self):
        credentials = self.src['token']
        grant = dict(token_type='Bearer', access_token='marker', expires_in=60)
        for code, fields in [(200,{'token_type':'Basic'}), (200,{'expires_in':True}),
                             (200,{'expires_in':0}), (200,{'access_token':'a\nb'}),
                             (200,{'unknown':'x'*17000}), (302,{})]:
            with self.subTest(code=code, keys=list(fields)), patch.object(
                    Handler, 'issue_token', return_value=(code,{**grant,**fields})):
                with self.assertRaisesRegex(Invalid,'grant failed') as exc:
                    credentials.get()
                self.assertNotIn('marker', str(exc.exception))
        with patch('oauth_client.monotonic',side_effect=[0,70]):
            with self.assertRaisesRegex(Invalid,'expired'):
                credentials.get()

    def test_revocation_renews_each_read_only_once(self):
        original = Handler.request_data
        for endpoint, method in [(self.src,'GET'), (self.routes.endpoints['sources']['ShiftGrid'],'POST')]:
            seen = []
            def revoke(handler):
                if handler.path != '/oauth/token':
                    seen.append(handler.headers['Authorization'])
                    if len(seen) in (1,3,4):
                        return 401, {}
                return original(handler)
            with patch.object(Handler,'request_data', revoke):
                path = endpoint['path'] + ('?period='+WEEK if method == 'GET' else '')
                data = None if method == 'GET' else {'weekEnding':WEEK}
                self.assertEqual(request(endpoint, method, path, data)[0], 200)
                self.assertEqual(request(endpoint, method, path, data)[0], 401)
            self.assertEqual(len(seen), 4)
            self.assertNotEqual(seen[0], seen[1])
            self.assertNotEqual(seen[2], seen[3])

    def test_ambiguous_write_is_recovered_through_receipt_only(self):
        original = Handler.request_data
        attempts = []
        def unauthorized_after_commit(handler):
            result = original(handler)
            if handler.path == '/v1/batches':
                attempts.append(result[0])
                return 401, {}
            return result
        rid = self.stage()
        with patch.object(Handler,'request_data', unauthorized_after_commit):
            with self.assertRaisesRegex(Invalid,'HTTP 401'):
                self.routes.sync(self.bridge, rid, self.run_data()['version'])
            self.assertEqual(count_batches(self.db), 1)
            self.routes.sync(self.bridge, rid, self.run_data()['version'])
        self.assertEqual(attempts,[202])
        self.assertEqual(self.run_data()['state'],'reconciled')
        self.assertEqual(count_batches(self.db), 1)

    def test_rate_limit_wait_is_bounded_and_never_retries_writes(self):
        original = Handler.request_data
        for delay, method, maximum in [('2','GET',2), ('3','GET',1), ('invalid','GET',1),
                                        ('0','POST',1), ('0','PUT',1)]:
            seen = []
            def throttle(handler):
                if handler.path == '/oauth/token':
                    return original(handler)
                seen.append(handler.command)
                return 429, {}
            end_headers = Handler.end_headers
            def retry_after(handler):
                handler.send_header('Retry-After', delay)
                end_headers(handler)
            target = 'PayDesk' if method == 'POST' else 'WageHub'
            endpoint = self.routes.endpoints['targets'][target]
            with self.subTest(delay=delay,method=method), patch.object(Handler,'request_data', throttle), \
                    patch.object(Handler,'end_headers',retry_after), patch('connectors.sleep') as sleep:
                self.assertEqual(request(endpoint,method,endpoint['path'])[0],429)
                self.assertEqual(len(seen),maximum)
                if maximum == 2:
                    sleep.assert_called_once_with(2)
                else:
                    sleep.assert_not_called()

    def test_throttled_shift_search_repeats_read_then_continues(self):
        original = Handler.request_data
        seen = []
        def throttle(handler):
            if handler.path == '/v2/shifts/search':
                seen.append(handler.command)
                if len(seen) == 1:
                    return 429, {}
            return original(handler)
        finish = Handler.end_headers
        def retry_after(handler):
            if handler.path == '/v2/shifts/search':
                handler.send_header('Retry-After', '0')
            finish(handler)
        with patch.object(Handler,'request_data', throttle), patch.object(Handler,'end_headers',retry_after):
            self.routes.pull(self.bridge,'ShiftGrid','WageHub',WEEK)
        self.assertEqual(seen,['POST','POST'])
        self.assertEqual(self.run_data()['hours'],'25.50')
        self.assertEqual(count_batches(self.db),0)

    def test_registry_roundtrip_secret_isolation_and_route_pinning(self):
        registry = deepcopy(self.config)
        registry.pop('lab_id')
        registry['tenant'] = self.bridge.tenant
        path = self.root/'registry.json'
        credentials = {}
        for group in ('sources','targets'):
            for name, endpoint in registry[group].items():
                key = 'FLOWFORGE_' + name.upper()
                endpoint.update(account='Lab',token_env=key)
                credentials[key] = endpoint.pop('token')
        path.write_text(json.dumps(registry))
        with patch.dict('os.environ',credentials):
            routes = Routes.from_file(path, self.bridge.tenant)
        rid = routes.pull(self.bridge,'ShiftGrid','WageHub',WEEK)
        for action in ('approve','deliver'):
            self.bridge.change(rid, self.run_data()['version'],action)
        endpoint = registry['targets']['WageHub']
        for change in [{'client_id':'other'}, {'token_path':'/another'}]:
            reg = deepcopy(registry)
            reg['targets']['WageHub'].update(change)
            path.write_text(json.dumps(reg))
            with patch.dict('os.environ',credentials), self.assertRaisesRegex(Invalid,'route changed'):
                Routes.from_file(path,self.bridge.tenant).sync(self.bridge,rid,self.run_data()['version'])
        self.assertEqual(count_batches(self.db), 0)
        routes.sync(self.bridge, rid, self.run_data()['version'])
        self.assertEqual(self.run_data()['state'],'reconciled')
        serialized = json.dumps([routes.describe(),self.bridge.view(),self.bridge.download(rid,'audit')])
        for secret in list(credentials.values()) + [routes.endpoints['targets']['WageHub']['token'].get()]:
            self.assertNotIn(secret, serialized)
            self.assertNotIn(secret.encode(), self.db.read_bytes())
            self.assertNotIn(secret.encode(), self.bridge.db.read_bytes())
        for change in [{'token_path':'https://example.invalid'}, {'token_path':'/../unsafe'},
                       {'token_path':endpoint['path']}, {'client_id':'bad id'}, {'token':'inline'}]:
            reg = deepcopy(registry)
            reg['targets']['WageHub'].update(change)
            path.write_text(json.dumps(reg))
            with self.subTest(change=change), patch.dict('os.environ',credentials), self.assertRaises(Invalid):
                Routes.from_file(path,self.bridge.tenant)
