"""Local credential and session boundaries, including delayed API replies."""
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from accounts import Accounts, LIFETIME, Throttled, enroll
from api_lab import count_batches
from connectors import verify_signoff, receipt
from payees import EXAMPLE, exercise
from payroll import Bridge, Invalid, SessionEnded
from practice import practice_routes


class AccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.roster = root / 'example.json.local'
        cls.prep, cls.review = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        enroll(cls.roster, 'Orchard', 'preparer', 'casey', cls.prep)
        enroll(cls.roster, 'Orchard', 'reviewer', 'robin', cls.review)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.accounts = Accounts(self.roster, 'Orchard')

    def test_separate_credentials_required(self):
        path = self.root/'new.json.local'
        for invalid in ['short', ' '*20, 'a'*129]:
            with self.assertRaises(Invalid):
                enroll(path, 'Orchard', 'preparer', 'casey', invalid)
        enroll(path, 'Orchard', 'preparer', 'casey', self.prep)
        with self.assertRaises(Invalid):
            Accounts(path, 'Orchard')
        for role, user, phrase in [('reviewer','Casey',self.review),
                                   ('reviewer','robin',self.prep),
                                   ('preparer','another',self.review)]:
            with self.assertRaises(Invalid):
                enroll(path, 'Orchard', role, user, phrase)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.prep in path.read_text() or self.review in self.roster.read_text())

    def test_reject_shared_changed_and_malformed_files(self):
        path = self.root/'copy.json.local'
        with self.assertRaises(Invalid):
            Accounts(self.roster, 'Other')
        path.write_bytes(self.roster.read_bytes())
        path.chmod(0o640)
        with self.assertRaises(Invalid):
            Accounts(path, 'Orchard')
        path.chmod(0o600)
        accounts = Accounts(path, 'Orchard')
        auth = 'Bearer ' + accounts.login('casey',self.prep)['token']
        raw = path.read_bytes()
        path.write_bytes(raw+b' ')
        self.assertIsNone(accounts.resolve(auth))
        path.write_bytes(raw)
        self.assertIsNone(accounts.resolve(auth))
        doc = json.loads(raw)
        doc['accounts']['reviewer']['username'] = 'CASEY'
        for invalid in [json.dumps(doc), '{"tenant":"A","tenant":"A"}', 'x'*4097]:
            path.write_text(invalid)
            with self.assertRaises(Invalid):
                Accounts(path, 'Orchard')

    def test_timeout_and_throttle_use_the_server_clock(self):
        with patch('accounts.monotonic',return_value=100) as clock:
            self.accounts.failures = [100] * 5
            clock.return_value = 159
            with self.assertRaises(Throttled):
                self.accounts.login('casey',self.prep)
            clock.return_value = 160
            auth = 'Bearer ' + self.accounts.login('casey',self.prep)['token']
            clock.return_value += LIFETIME-1
            self.assertEqual(self.accounts.resolve(auth),('preparer','casey'))
            clock.return_value += 1
            self.assertIsNone(self.accounts.resolve(auth))

    def prepare(self):
        db = self.root/'review.db'
        self.ledger = Path(str(db)+'.practice.sqlite3')
        self.base = Bridge(db, payees=EXAMPLE, dual_review=True, accounts=self.accounts)
        with self.assertRaises(SessionEnded):
            self.base.view()
        with self.assertRaises(Invalid):
            self.base.reviewer()
        self.auth = 'Bearer ' + self.accounts.login('casey',self.prep)['token']
        self.preparer = self.base.signed_in(self.auth)
        self.reviewer = self.base.signed_in('Bearer ' + self.accounts.login('robin',self.review)['token'])
        self.routes = self.enterContext(practice_routes(self.base))
        self.rid = self.routes.pull(self.preparer,'UKG_demo','ADP_demo','2027-01-10')
        for who, action in [(self.preparer,'verify_payees'), (self.preparer,'submit_review'),
                            (self.reviewer,'approve'), (self.preparer,'deliver')]:
            run = self.current()
            fields = {'csv':exercise(run,'Orchard')} if action == 'verify_payees' else {}
            who.change(self.rid,run['version'],action,**fields)

    def current(self):
        return self.reviewer.view()['runs'][0]

    def test_logout_while_waiting_for_signoff_blocks_new_write(self):
        self.prepare()
        def delayed(*args):
            evidence = verify_signoff(*args)
            self.accounts.resolve(self.auth, logout=True)
            return evidence
        with patch('connectors.verify_signoff',side_effect=delayed):
            with self.assertRaises(SessionEnded):
                self.routes.sync(self.preparer,self.rid,self.current()['version'])
        self.assertEqual(count_batches(self.ledger),0)
        self.assertIn('API held',self.current()['events'][-1]['text'])
        fresh = self.base.signed_in('Bearer ' + self.accounts.login('casey',self.prep)['token'])
        self.routes.sync(fresh,self.rid,self.current()['version'])
        self.assertEqual(count_batches(self.ledger),1)
        self.assertEqual(self.current()['state'],'reconciled')

    def test_logout_during_destination_renewal_prevents_release(self):
        self.prepare()
        client = self.routes.endpoints['targets']['ADP_demo']['token']
        # Initial receipt lookup gets a token. Expire it before the write
        # and sign out while the replacement grant is being fetched.
        grant = client._grant
        issued = []
        def delayed_grant():
            if issued:
                self.accounts.resolve(self.auth, logout=True)
            issued.append(True)
            return grant()

        with patch.object(client, '_grant', side_effect=delayed_grant), \
             patch('oauth_client.monotonic', side_effect=[10,10,10000,10000,10001,10001,10002,10002]):
            with self.assertRaises(SessionEnded):
                self.routes.sync(self.preparer,self.rid,self.current()['version'])
        self.assertEqual(len(issued),2)
        self.assertEqual(count_batches(self.ledger),0)
        self.assertIn('API held', self.current()['events'][-1]['text'])
        fresh = self.base.signed_in('Bearer ' + self.accounts.login('casey',self.prep)['token'])
        self.routes.sync(fresh,self.rid,self.current()['version'])
        self.assertEqual(count_batches(self.ledger),1)
        self.assertEqual(self.current()['state'],'reconciled')

    def test_logout_after_accepted_write_keeps_receipt(self):
        self.prepare()
        def delayed(*args):
            self.accounts.resolve(self.auth, logout=True)
            return receipt(*args)
        with patch('connectors.receipt',side_effect=delayed):
            self.routes.sync(self.preparer,self.rid,self.current()['version'])
        self.assertEqual(count_batches(self.ledger),1)
        self.assertEqual(self.current()['state'],'reconciled')
        with self.assertRaises(SessionEnded):
            self.preparer.download(self.rid,'receipt')
