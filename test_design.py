"""Independent acceptance checks for the contract builder and its exported registries."""
import json
import secrets
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from connectors import Routes
from payroll import Bridge, Invalid
from spec_builder import design
from test_endpoint_config import ExampleService


EXAMPLES = Path(__file__).parent / 'examples'


def document(side):
    return json.loads((EXAMPLES / f'{side}.openapi.json').read_text(encoding='utf-8'))


def analyze(source, target=None, **options):
    return design({'source': json.dumps(source),
                   'target': json.dumps(target if target is not None else document('target')),
                   **options}, 'Orchard')


class Design(unittest.TestCase):
    def test_bundled_specs_produce_expected_registry_offline(self):
        expected = json.loads((EXAMPLES / 'connectors.json').read_text())
        with patch('socket.socket.connect', side_effect=AssertionError('Unexpected network access')):
            example = design({'example': True}, 'Orchard')
            uploaded = analyze(document('source'))
        self.assertEqual(uploaded['issues'], [])
        self.assertEqual(uploaded['registry'], expected)
        self.assertEqual(example['registry'], uploaded['registry'])
        self.assertEqual(design({'example': True}, 'Second')['registry']['tenant'], 'Second')

    def test_unknown_source_and_destination_fields_require_explicit_resolution(self):
        # Rename the property and its required-list reference together.
        source = json.loads(json.dumps(document('source')).replace('"ClockNumber"', '"ExternalRef9"'))
        target = json.loads(json.dumps(document('target')).replace('"StaffID"', '"ReceiverRef7"'))
        unresolved = analyze(source, target)
        self.assertIsNone(unresolved['registry'])
        self.assertTrue(unresolved['issues'])
        edits = {'source': {'worker': 'ExternalRef9'}, 'target': {'employee': 'ReceiverRef7'}}
        result = analyze(source, target, overrides=edits)
        self.assertEqual(result['issues'], [])
        registry = result['registry']
        self.assertEqual(registry['sources']['ClockExport']['fields']['worker'], 'ExternalRef9')
        self.assertEqual(registry['targets']['PayrollImport']['fields']['employee'], 'ReceiverRef7')

    def test_conflicts_and_invented_fields_never_generate_a_registry(self):
        for edits in [
            {'source': {'worker': 'NeverDeclared'}},
            {'source': {'worker': 'WorkHours', 'hours': 'WorkHours'}},
            {'target': {'employee': 'Dept', 'cost_center': 'Dept'}},
        ]:
            with self.subTest(overrides=edits):
                try:
                    result = analyze(document('source'), overrides=edits)
                except Invalid:
                    continue
                self.assertIsNone(result['registry'])
                self.assertTrue(result['issues'])

    def test_remote_and_recursive_references_are_never_resolved(self):
        for ref in ['https://example.invalid/contracts.json', '#/components/schemas/Loop']:
            source = document('source')
            operation = source['paths']['/attendance/v3/confirmed']['get']
            operation['responses']['200']['content']['application/json']['schema'] = {'$ref': ref}
            if ref.startswith('#'):
                source['components'].setdefault('schemas', {})['Loop'] = {'$ref': ref}
            with self.subTest(ref=ref), patch('socket.socket.connect') as connection:
                with self.assertRaises(Invalid):
                    analyze(source)
                connection.assert_not_called()

    def test_malformed_or_duplicate_json_is_rejected(self):
        for raw in ['{', 'null', '[]', '{"openapi":"3.0.0","openapi":"3.0.1",' +
                    json.dumps(document('source'))[1:]]:
            with self.subTest(prefix=raw[:30]), self.assertRaises(Invalid):
                design({'source': raw, 'target': json.dumps(document('target'))}, 'Orchard')

    def test_unsupported_authentication_is_not_downgraded(self):
        source = document('source')
        schemes = source['components']['securitySchemes']
        self.assertTrue(schemes)
        for key in schemes:
            schemes[key] = {'type': 'http', 'scheme': 'basic'}
        with self.assertRaises(Invalid):
            analyze(source)

    def test_nonlocal_server_cannot_be_registered(self):
        for url in ['https://example.invalid:8081', 'http://127.0.0.1:8081@other.invalid',
                    'http://127.0.0.1:8081?mode=unsafe']:
            source = document('source')
            source['servers'][0]['url'] = url
            with self.subTest(url=url), self.assertRaises(Invalid):
                analyze(source)

    def service(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), ExampleService)
        server.secret = secrets.token_hex()
        server.writes, server.saved, server.pending = 0, None, True
        Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_generated_registry_reaches_independent_endpoints_once(self):
        source, target = document('source'), document('target')
        reader, receiver = self.service(), self.service()
        source['servers'][0]['url'] = f'http://127.0.0.1:{reader.server_port}'
        target['servers'][0]['url'] = f'http://127.0.0.1:{receiver.server_port}'
        with TemporaryDirectory() as folder:
            db = Path(folder) / 'runs.db'
            config = Path(folder) / 'registry.json'
            with patch.dict('os.environ', FLOWFORGE_CLOCK=reader.secret, FLOWFORGE_PAYROLL=receiver.secret):
                result = analyze(source, target)
                self.assertNotIn(reader.secret, json.dumps(result))
                self.assertNotIn(receiver.secret, json.dumps(result))
                config.write_text(json.dumps(result['registry']))
                routes = Routes.from_file(config, 'Orchard')
            store = Bridge(db)
            rid = routes.pull(store, 'ClockExport', 'PayrollImport', '2027-01-03')
            self.assertEqual(store.view()['runs'][0]['state'], 'ready')
            self.assertEqual(receiver.writes, 0)
            store.change(rid, 1, 'approve')
            store.change(rid, 2, 'deliver')
            with self.assertRaisesRegex(Invalid, 'pending'):
                routes.sync(store, rid, 3)
            self.assertEqual(receiver.saved['lines'], [{
                'entry': 'WORK1', 'StaffID': 'E1001', 'date': '2027-01-01', 'earning': 'REG',
                'Dept': 'D10', 'site': 'WH2', 'hours': '6.50',
            }])
            receiver.pending = False
            resumed = Bridge(db)
            routes.sync(resumed, rid, resumed.view()['runs'][0]['version'])
            self.assertEqual(receiver.writes, 1)
            self.assertEqual(resumed.view()['runs'][0]['state'], 'reconciled')

    def test_empty_receipt_base_cannot_be_rewritten_to_write_base(self):
        target = document('target')
        paths = target['paths']
        paths['/{batch}'] = paths.pop('/reports/v1/accepted/{batch}')
        with self.assertRaises(Invalid):
            analyze(document('source'),target)

    def test_sign_off_types_and_required_flags_must_match(self):
        source = document('source')
        row = source['components']['schemas']['Line']
        row['properties']['signed_off']['type'] = 'boolean'
        with self.assertRaises(Invalid):
            analyze(source)
        row['properties']['signed_off']['type'] = 'string'
        row['required'].remove('signed_off')
        with self.assertRaises(Invalid):
            analyze(source)

    def test_write_and_receipt_require_one_matching_auth_scheme(self):
        target = document('target')
        target['paths']['/reports/v1/accepted/{batch}']['get']['security'] = []
        with self.assertRaises(Invalid):
            analyze(document('source'),target)

    def test_unknown_property_types_or_ambiguous_aliases_stop_export(self):
        raw = json.dumps(document('source')).replace('"day"', '"Badge"')
        result = analyze(json.loads(raw))
        self.assertIsNone(result['registry'])
        missing = [f['key'] for f in result['source']['fields'] if not f['wire']]
        self.assertCountEqual(missing,['day','worker'])
        with self.assertRaises(Invalid):
            analyze(json.loads(raw),overrides={'source':{'worker':[]}})

    def test_local_schema_ref_and_31_nullable_cursor(self):
        source = document('source')
        source['openapi'] = '3.1.0'
        get = source['paths']['/attendance/v3/confirmed']['get']
        result = get['responses']['200']['content']['application/json']['schema']
        result['properties']['next'] = {'type':['string','null']}
        self.assertEqual(analyze(source)['registry'],json.loads((EXAMPLES/'connectors.json').read_text()))

    def test_download_does_not_overwrite_an_existing_registry(self):
        import subprocess
        import sys
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'review.json'
            args = [sys.executable,str(EXAMPLES.parent/'spec_builder.py'),str(EXAMPLES/'source.openapi.json'),
                    str(EXAMPLES/'target.openapi.json'),'--output',str(path)]
            p = subprocess.run(args,capture_output=True,timeout=10)
            self.assertEqual(p.returncode,0)
            self.assertEqual(json.loads(path.read_text()),json.loads((EXAMPLES/'connectors.json').read_text()))
            path.write_text('preserve')
            p = subprocess.run(args,capture_output=True,timeout=10)
            self.assertNotEqual(p.returncode,0)
            self.assertEqual(path.read_text(),'preserve')
