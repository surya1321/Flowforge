"""Onboarding tests use invented identifiers and isolated output directories."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from onboard import assess
from payroll import Bridge, Invalid

ROOT = Path(__file__).resolve().parent
TIME = ROOT / 'examples/synthetic-time.csv'
LOOKUP = ROOT / 'examples/synthetic-crosswalk.csv'


class Onboarding(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.source = TIME.read_text()
        self.lookup = LOOKUP.read_text()
        self.output = self.path / 'profile.json'

    def cli(self, *args, source=TIME, lookup=LOOKUP):
        return subprocess.run([sys.executable, str(ROOT / 'onboard.py'), source, lookup, *args],
                              cwd=self.path, text=True, capture_output=True, timeout=10)

    def test_read_only_by_default_and_reordered_headers(self):
        check = self.cli()
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(list(self.path.iterdir()), [])
        report = json.loads(check.stdout)
        self.assertEqual((report['valid'], report['hours']), (4, '23.00'))
        self.assertEqual(report['aliases']['hours'], 'Quantity')
        self.assertNotIn('B01', check.stdout)
        source = '\ufeff' + '\n'.join(','.join(reversed(line.split(',')))
                                    for line in self.source.splitlines())
        self.assertEqual(assess(source, self.lookup)[1], report)
        mixed = assess(self.source.replace('Badge', 'worker'), self.lookup)[0]
        self.assertNotIn('worker', mixed['aliases'])

    def test_export_and_reuse_after_restart(self):
        check = self.cli('--output', self.output)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(self.output.stat().st_mode & 0o077, 0)
        db = self.path / 'review.sqlite3'
        for month in ['2026-12', '2027-01']:
            store = Bridge(db, 'Synthetic', **json.loads(self.output.read_text()))
            rid = store.ingest(self.source.replace('2026-12', month))
            self.assertEqual(store.view()['runs'][0]['state'], 'ready')
            store.change(rid, 1, 'approve')
            self.assertIn(f'T004,E002,{month}-23,NIGHT,D102,South,6.25', store.download(rid, 'export'))
        self.assertEqual(len(store.view()['runs']), 2)

    def test_missing_mapping_and_source_issues_block_output(self):
        source = self.path / 'problem.csv'
        source.write_text(self.source.replace('Base', 'SecretCode').replace('Y,2026', 'N,2026', 1))
        check = self.cli('--output', self.output, source=source)
        self.assertEqual(check.returncode, 1)
        self.assertFalse(self.output.exists())
        report = json.loads(check.stdout)
        self.assertEqual(report['issues'], {'Missing approval': 1, 'Unmapped code': 2})
        self.assertEqual((report['blocked'], report['missing_sources']['codes']), (2, 1))
        self.assertNotIn('SecretCode', check.stdout + check.stderr)

    def test_ambiguous_or_unknown_headings(self):
        for bad in ['Badge,worker', 'Badge,Badge', 'badge', 'Badge,Extra', '']:
            with self.subTest(bad=bad), self.assertRaises(Invalid):
                assess(self.source.replace('Badge', bad), self.lookup)
        with self.assertRaisesRegex(Invalid, 'Missing time columns'):
            assess(self.source.replace('Badge,', ''), self.lookup)

    def test_crosswalk_validation_including_unused_rows(self):
        for bad in ['invalid,K,T', 'workers,B01,E200', 'workers,B99,E001', 'codes,Base,REG',
                    'codes,Future,=REG', 'departments,HQ,', 'locations,One', 'codes,"A,B']:
            with self.subTest(bad=bad), self.assertRaises(Invalid):
                assess(self.source, self.lookup + bad + '\n')
        malformed = self.path / 'lookup.csv'
        malformed.write_text(self.lookup.replace('source', 'target'))
        check = self.cli('--output', self.output, lookup=malformed)
        self.assertEqual(check.returncode, 2)
        self.assertFalse(self.output.exists())

    def test_never_overwrite_or_follow_output_symlink(self):
        self.output.write_text('preserve')
        alias = self.path / 'alias.json'
        alias.symlink_to(self.output)
        for path in [self.output, alias]:
            check = self.cli('--output', path)
            self.assertEqual(check.returncode, 2)
            self.assertIn('already exists', check.stderr)
            self.assertEqual(self.output.read_text(), 'preserve')
        self.assertEqual(set(self.path.iterdir()), {self.output, alias})
