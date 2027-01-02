"""Unattended checks must be limited to known, disposable synthetic fixtures."""
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import api_lab
import connectors
import payroll
import prove


class Proof(unittest.TestCase):
    def assert_complete(self, result):
        self.assertEqual((result['passed'], result['total'], len(result['cases'])), (4, 4, 4))
        self.assertEqual(
            {(case['source'], case['target'], case['hours'], case['state']) for case in result['cases']},
            {(source, target, hours, 'reconciled')
             for source, hours in [('TimeDesk', '27.75'), ('ShiftGrid', '25.50')]
             for target in ('PayDesk', 'WageHub')})

    def test_cli_is_unattended_and_preserves_working_directory(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            runtime = folder / 'runtime'
            runtime.mkdir()
            original = runtime / 'flow.sqlite3'
            marker = secrets.token_bytes(32)
            original.write_bytes(marker)
            run = subprocess.run([sys.executable, '-B', str(Path(prove.__file__).resolve())],
                                 stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                 timeout=45, cwd=folder)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assert_complete(json.loads(run.stdout))
            self.assertEqual(original.read_bytes(), marker)
            self.assertEqual(set(folder.rglob('*')), {runtime, original})

    def test_cli_rejects_operator_arguments_without_echoing_them(self):
        marker = secrets.token_hex()
        run = subprocess.run([sys.executable, '-B', str(Path(prove.__file__).resolve()),
                              '--connectors', marker], stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=20)
        self.assertEqual(run.returncode, 2)
        self.assertEqual(run.stdout, '')
        self.assertIn('no inputs', run.stderr)
        self.assertNotIn(marker, run.stderr)

    def test_isolation_and_ephemeral_credentials(self):
        connect, request = sqlite3.connect, connectors.request
        marker = secrets.token_hex(24)
        env = {'FLOWFORGE_' + name.upper(): marker for _, name, *_ in api_lab.PROVIDERS}
        observed = set()
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()

            def disposable_db(database, *args, **kwargs):
                self.assertTrue(Path(database).resolve().is_relative_to(root))
                return connect(database, *args, **kwargs)

            def synthetic_request(endpoint, *args, **kwargs):
                self.assertNotEqual(endpoint['token'], marker)
                observed.add(endpoint['token'])
                return request(endpoint, *args, **kwargs)

            with patch.dict(os.environ, env), \
                 patch('prove.TemporaryDirectory', side_effect=lambda **kw: TemporaryDirectory(dir=root, **kw)), \
                 patch('sqlite3.connect', side_effect=disposable_db), \
                 patch('connectors.request', side_effect=synthetic_request), \
                 patch.object(connectors.Routes, 'from_file', side_effect=AssertionError('Operator registry')):
                result = prove.prove()
            self.assert_complete(result)
            self.assertEqual(len(observed), 4)
            for token in observed | {marker}:
                self.assertNotIn(token, json.dumps(result))
            self.assertEqual(list(root.iterdir()), [])

    def test_changed_generated_endpoint_is_held_before_any_request(self):
        design = prove.design

        def redirected(*args, **kwargs):
            result = design(*args, **kwargs)
            target = next(iter(result['registry']['targets'].values()))
            target['path'] = '/unexpected'
            return result

        with patch('prove.design', side_effect=redirected), patch('connectors.request') as network:
            result = prove.prove()
        network.assert_not_called()
        self.assertEqual((result['passed'], result['total']), (0, 4))
        self.assertTrue(all(row['state'] == 'held' and row['stage'] == 'configuration'
                            for row in result['cases']))

    def test_unexpected_rows_and_revoked_approval_are_never_approved(self):
        times, shifts = api_lab.times, api_lab.shifts

        def swap(query):
            result = times(query)
            # Preserve total hours and a valid employee mapping, change the allocation.
            result['items'][0]['worker'] = 'W008'
            return result

        def unsigned(payload):
            result = shifts(payload)
            result['results'][0]['signed'] = False
            return result

        with patch('api_lab.times', side_effect=swap), patch('api_lab.shifts', side_effect=unsigned), \
             patch.object(payroll.Bridge, 'change') as transition, patch('api_lab.store') as write:
            result = prove.prove()
        transition.assert_not_called()
        write.assert_not_called()
        self.assertEqual(result['passed'], 0)
        self.assertEqual({r['stage'] for r in result['cases']}, {'approval'})

    def test_changed_crosswalk_blocks_before_approval(self):
        with patch.dict(payroll.DEFAULT['codes'], Regular='ANOTHER'), \
             patch.object(payroll.Bridge, 'change') as transition, patch('api_lab.store') as write:
            result = prove.prove()
        transition.assert_not_called()
        write.assert_not_called()
        self.assertEqual(result['passed'], 0)

    def test_altered_export_blocks_before_delivery(self):
        export = payroll.export
        with patch('payroll.export', side_effect=lambda run: export(run).replace(',REG,', ',OTHER,')), \
             patch('api_lab.store') as write:
            result = prove.prove()
        write.assert_not_called()
        self.assertEqual(result['passed'], 0)
        self.assertEqual({r['stage'] for r in result['cases']}, {'export'})

    def test_provider_errors_report_only_stage(self):
        marker = secrets.token_hex()
        with patch.object(connectors.Routes, 'sync', side_effect=OSError(marker)):
            result = prove.prove()
        self.assertNotIn(marker, json.dumps(result))
        self.assertEqual(result['passed'], 0)
        self.assertEqual({r['stage'] for r in result['cases']}, {'delivery'})

    def test_partial_failure_does_not_report_success_or_leak_errors(self):
        marker = secrets.token_hex()
        exercise = prove._exercise

        def fail_one(*args):
            if args[-2:] == ('ShiftGrid', 'WageHub'):
                raise payroll.Invalid(marker)
            return exercise(*args)

        with patch('prove._exercise', side_effect=fail_one), patch('builtins.print') as output:
            self.assertEqual(prove.main(), 1)
        message = output.call_args.args[0]
        self.assertNotIn(marker, message)
        result = json.loads(message)
        self.assertEqual((result['passed'], result['total']), (3, 4))
        held = [r for r in result['cases'] if r['state'] == 'held']
        self.assertEqual([(r['source'], r['target']) for r in held], [('ShiftGrid', 'WageHub')])
