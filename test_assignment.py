"""Local enrollment, authority boundaries and source assignment matching."""
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import accounts

from accounts import Accounts, enroll
from payees import EXAMPLE, exercise
from payroll import Bridge, Invalid, SessionEnded, SOURCE, render


class AssignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.template = root / 'accounts.json'
        cls.prep = secrets.token_urlsafe(24)
        cls.review = secrets.token_urlsafe(24)
        enroll(cls.template, 'Orchard', 'preparer', 'casey', cls.prep)
        enroll(cls.template, 'Orchard', 'reviewer', 'robin', cls.review,
               assignments=[('@file', 'Fresh', 'West'), ('@file', 'Cold', 'East'),
                            ('TimeDesk', 'Cold', 'West')])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / 'accounts.json'
        self.path.write_bytes(self.template.read_bytes())
        self.path.chmod(0o600)

    def connect(self):
        self.accounts = Accounts(self.path, 'Orchard')
        self.base = Bridge(self.root / 'pay.db', payees=EXAMPLE, dual_review=True,
                           accounts=self.accounts)
        def login(name, password):
            token = self.accounts.login(name, password)['token']
            return self.base.signed_in('Bearer ' + token)
        self.preparer = login('casey', self.prep)
        self.reviewer = login('robin', self.review)

    def batch(self, second_location):
        def row(entry, location):
            return [entry, 'W001', '2027-01-07', 'Regular', 'Cold', location,
                    '4.00', 'Y', '2027-01-10', 'Y']
        self.rid = self.preparer.ingest(render([SOURCE, row('A', 'East'), row('B', second_location)]))
        run = self.current()
        self.act(self.preparer, 'verify_payees', csv=exercise(run, 'Orchard'))

    def current(self):
        return self.preparer.view()['runs'][0]

    def act(self, who, action, **fields):
        who.change(self.rid, self.current()['version'], action, **fields)

    def test_no_cross_product_for_a_worker_at_two_locations(self):
        self.connect()
        self.batch('West')
        run = self.current()
        self.assertEqual((run['valid'], run['hours'], run['payee_check']['status']), (2, '8.00', 'matched'))
        self.assertFalse(run['review_covered'])
        self.assertEqual(run['review_status'], 'review hold')
        self.assertIn('review hold · 8.00 hours', self.preparer.download(self.rid, 'audit'))
        self.assertEqual(run['uncovered_assignments'], [['Cold', 'West']])
        with self.assertRaisesRegex(Invalid, 'coverage'):
            self.act(self.preparer, 'submit_review')
        self.assertEqual(self.current(), run)
        self.assertEqual(self.reviewer.view()['runs'], [])
        self.assertIsNone(self.reviewer.view(self.rid)['selected'])
        self.assertIn('coverage', self.preparer.download(self.rid, 'audit'))
        # Changing a payroll code must not grant rights over a source location.
        self.act(self.preparer, 'correct', group='locations', source='West',
                 previous='WH2', target='WH1')
        self.assertFalse(self.current()['review_covered'])

    def test_scope_change_revokes_sessions_and_cannot_reopen_database(self):
        self.connect()
        self.batch('East')
        self.act(self.preparer, 'submit_review')
        self.act(self.reviewer, 'approve')
        self.act(self.preparer, 'deliver')
        self.assertTrue(self.preparer.download(self.rid, 'outbox'))
        doc = json.loads(self.path.read_text())
        del doc['accounts']['reviewer']['assignments']
        self.path.write_text(json.dumps(doc))
        with self.assertRaises(SessionEnded):
            self.preparer.download(self.rid, 'outbox')
        with self.assertRaises(SessionEnded):
            self.reviewer.download(self.rid, 'audit')
        with self.assertRaisesRegex(Invalid, 'configuration'):
            self.connect()

    def test_invalid_scope_never_becomes_unrestricted(self):
        cases = [[], ['Cold'], [['Cold']], [['Cold', 'East']], [['*', 'Cold', 'East']],
                 [['TimeDesk', True, 'West']], [['@file', 'Cold', '*']], [['@file', 'Cold', 'West']] * 2,
                 [['TimeDesk', 'Cold', str(i)] for i in range(25)]]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(Invalid):
                enroll(self.root / 'invalid', 'Orchard', 'reviewer', 'robin', self.review, assignments=value)
        self.assertFalse((self.root / 'invalid').exists())
        with self.assertRaises(Invalid):
            enroll(self.root / 'prep', 'Orchard', 'preparer', 'casey', self.prep,
                   assignments=[('@file', 'Cold', 'East')])
        doc = json.loads(self.path.read_text())
        for value in [None, *cases]:
            doc['accounts']['reviewer']['assignments'] = value
            self.path.write_text(json.dumps(doc))
            with self.assertRaises(Invalid):
                Accounts(self.path, 'Orchard')

    def test_cli_enrolls_distinct_apis_and_file_grants_at_the_limit(self):
        path = self.root / 'enrolled'
        grants = [('@file', 'Cold', 'East'), ('TimeDesk', 'Cold', 'East')]
        grants.extend((str(n).zfill(40), 'D' * 40, 'L' * 40) for n in range(22))
        args = ['accounts.py', str(path), 'reviewer', 'robin']
        for grant in grants:
            args.extend(['--assignment', *grant])
        with patch('sys.argv', args), patch('sys.stdin.isatty', return_value=True), \
             patch('accounts.getpass', return_value=self.review), patch('builtins.print'):
            accounts.main()
        enroll(path, 'Orchard', 'preparer', 'casey', self.prep)
        self.assertEqual(Accounts(path, 'Orchard').review_scope, frozenset(grants))
        self.assertLessEqual(path.stat().st_size, 4096)
