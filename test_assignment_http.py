"""End-to-end assignment coverage checks against the loopback payroll console."""
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest

from accounts import enroll
from api_lab import count_batches
import test_accounts_http as named


# TimeDesk shares two assignments with UKG_demo. The same codes in a CSV
# require an explicit file grant even if both APIs are authorized.
SCOPE = [
    ('UKG_demo', 'Cold', 'East'), ('UKG_demo', 'Dispatch', 'West'),
    ('UKG_demo', 'Dispatch', 'East'), ('UKG_demo', 'Fresh', 'West'),
    ('TimeDesk', 'Cold', 'East'), ('TimeDesk', 'Dispatch', 'West'),
    ('@file', 'Cold', 'East'),
]
OTHER = dict(source='TimeDesk', target='Paycor_demo', period='2027-01-17')


def reference(run):
    return dict(id=run['id'], version=run['version'])


class AssignmentHTTP(unittest.TestCase):
    # Share the live-server fixture without inheriting the unrestricted tests.
    setUp = named.NamedHTTP.setUp
    start = named.NamedHTTP.start
    stop = named.NamedHTTP.stop
    check_private = named.NamedHTTP.check_private
    api = named.NamedHTTP.api
    login = named.NamedHTTP.login

    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.template = root / 'accounts.json'
        cls.passwords = {name: secrets.token_urlsafe(24) for name in ('casey', 'robin')}
        enroll(cls.template, 'Orchard', 'preparer', 'casey', cls.passwords['casey'])
        enroll(cls.template, 'Orchard', 'reviewer', 'robin', cls.passwords['robin'],
               assignments=SCOPE)

    def test_uncovered_second_page_holds_entire_batch_without_disclosure(self):
        prep, review = self.login('casey'), self.login('robin')
        run = self.api('/plan', OTHER, token=prep)['runs'][0]
        run = self.api('/practice_fix', reference(run), token=prep)['runs'][0]
        self.assertEqual((run['valid'], run['payee_check']['status']), (4, 'matched'))
        self.api('/submit_review', reference(run), token=prep, status=400)
        self.assertFalse(run['review_covered'])
        self.assertCountEqual(run['uncovered_assignments'], [['Fresh', 'East'], ['Cold', 'West']])
        self.assertEqual(len(run['rows']), 4)
        self.api('/submit_review', dict(reference(run), review_covered=True), token=prep, status=400)
        self.api('/deliver', reference(run), token=prep, status=400)
        self.api('/sync', reference(run), token=prep, status=400)

        visible = self.api(token=review)
        self.assertCountEqual(visible['review_scope'], [list(grant) for grant in SCOPE])
        self.assertEqual(visible['runs'], [])
        self.assertEqual(visible['sample'], '')
        self.assertIsNone(visible['mapping'])
        self.assertEqual(visible['routeMappings'], {})
        self.assertIsNone(visible['connectors'])
        self.assertNotIn(run['batch'], json.dumps(visible))
        hidden = {'error': 'Run unavailable.'}
        for kind in ('audit', 'receipt'):
            for rid in (run['id'], run['id'] + 1):
                self.assertEqual(self.api(f'/{rid}/{kind}', token=review, status=400), hidden)
        for action, extra in [('approve', {}), ('return_review', {'reason': 'hours'}),
                              ('confirm_payees', {})]:
            for version in (run['version'], 0):
                body = dict(id=run['id'], version=version, **extra)
                self.assertEqual(self.api('/' + action, body, token=review, status=400), hidden)
        self.assertEqual(self.api(token=prep)['runs'], [run])
        self.assertEqual(count_batches(str(self.db) + '.practice.sqlite3'), 0)

    def test_api_assignments_do_not_authorize_same_codes_in_file(self):
        prep, review = self.login('casey'), self.login('robin')
        source = ('entry,worker,day,code,department,location,hours,approved,period,signed_off\n'
                  'F1,W001,2027-01-04,Regular,Dispatch,West,8,Y,2027-01-10,Y\n')
        # Dispatch/West is authorized on both APIs. The actual import is a file
        # and a client-supplied source name must not change the server's decision.
        run = self.api('/import', {'csv': source}, token=prep)['runs'][0]
        run = self.api('/practice_fix', reference(run), token=prep)['runs'][0]
        self.assertEqual((run['valid'], run['payee_check']['status']), (1, 'matched'))
        self.api('/submit_review', reference(run), token=prep, status=400)
        self.api('/submit_review', dict(reference(run), source='UKG_demo'), token=prep, status=400)
        self.assertFalse(run['review_covered'])
        self.assertEqual(run['uncovered_assignments'], [['Dispatch', 'West']])
        self.assertEqual(self.api(token=review)['runs'], [])
        self.assertEqual(count_batches(str(self.db) + '.practice.sqlite3'), 0)

    def test_same_worker_multiple_sites_and_repeated_gap(self):
        prep, review = self.login('casey'), self.login('robin')
        source = ('entry,worker,day,code,department,location,hours,approved,period,signed_off\n'
                  'A1,W001,2027-01-04,Regular,Cold,East,4,Y,2027-01-10,Y\n'
                  'A2,W001,2027-01-04,Regular,Cold,West,2,Y,2027-01-10,Y\n'
                  'A3,W001,2027-01-05,Regular,Cold,West,2,Y,2027-01-10,Y\n')
        run = self.api('/import', {'csv': source}, token=prep)['runs'][0]
        run = self.api('/practice_fix', reference(run), token=prep)['runs'][0]
        self.assertEqual(run['hours'], '8.00')
        self.assertEqual(run['uncovered_assignments'], [['Cold', 'West']])
        self.api('/submit_review', reference(run), token=prep, status=400)
        self.assertEqual(self.api(token=review)['runs'], [])

    def test_covered_handoff_filtered_alongside_held_batch_after_restart(self):
        prep, review = self.login('casey'), self.login('robin')
        held = self.api('/plan', OTHER, token=prep)['runs'][0]
        run = self.api('/plan', named.PAIR, token=prep)['runs'][0]
        self.assertTrue(run['review_covered'])
        self.assertEqual(run['uncovered_assignments'], [])
        for action in ('practice_fix', 'submit_review'):
            run = self.api('/' + action, reference(run), token=prep)['runs'][0]
        self.assertEqual(self.api(token=review)['runs'], [run])

        self.stop(self.server)
        self.start()
        self.api('/approve', reference(run), token=review, status=401)
        prep, review = self.login('casey'), self.login('robin')
        approved = self.api('/approve', reference(run), token=review)
        self.assertEqual(len(approved['runs']), 1)
        self.assertNotIn(held['batch'], json.dumps(approved))
        self.assertNotIn('TD003', json.dumps(approved))
        run = approved['runs'][0]
        self.assertEqual(run['approved_by'], 'robin')
        staged = self.api('/deliver', reference(run), token=prep)['runs'][0]

        # Withdrawing an assignment while the file is staged revokes both sessions.
        roster = json.loads(self.register.read_text())
        roster['accounts']['reviewer']['assignments'].remove(['UKG_demo', 'Dispatch', 'West'])
        self.register.write_text(json.dumps(roster))
        self.api('/sync', reference(staged), token=prep, status=401)
        self.assertEqual(count_batches(str(self.db) + '.practice.sqlite3'), 0)
        self.register.write_bytes(self.template.read_bytes())
        self.api(token=review, status=401)
        self.api(token=prep, status=401)
        prep, review = self.login('casey'), self.login('robin')
        run = self.api('/sync', reference(staged), token=prep)['runs'][0]
        self.assertEqual(run['state'], 'reconciled')
        self.api('/sync', reference(staged), token=prep, status=400)
        self.assertEqual(self.api(token=review)['runs'], [run])
        self.assertEqual(self.api(token=prep)['runs'], [run, held])
        audit = self.api(f"/{run['id']}/audit", token=review)
        self.assertIn('Reviewer (robin)', audit)
        self.assertNotIn(held['batch'], audit)
        self.assertEqual(count_batches(str(self.db) + '.practice.sqlite3'), 1)
