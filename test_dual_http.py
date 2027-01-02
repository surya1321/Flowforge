"""Exercise role separation over loopback without importing the application."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import selectors
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

SERVER = Path(__file__).resolve().with_name('server.py')
PAIR = dict(source='UKG_demo', target='ADP_demo', period='2027-01-10')


class DualHTTP(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.args = [sys.executable, str(SERVER), '--port', '0', '--practice',
                     '--db', str(self.root / 'review.sqlite3')]
        self.start()

    def start(self):
        self.process = subprocess.Popen(self.args + ['--dual-review'], cwd=self.root,
                                        stdout=subprocess.PIPE, bufsize=0)
        self.addCleanup(self.stop, self.process)
        self.tokens = {}
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            for role in ('preparer', 'reviewer'):
                self.assertTrue(selector.select(10), 'No local access link')
                parts = self.process.stdout.readline().decode().split()
                self.assertEqual(len(parts), 2)
                self.assertEqual(parts[0], role)
                address = urlsplit(parts[1])
                self.assertEqual(address.hostname, '127.0.0.1')
                if self.tokens:
                    self.assertEqual(address.port, self.port)
                self.port = address.port
                self.assertTrue(address.fragment)
                self.tokens[role] = address.fragment
        self.assertTrue(len(set(self.tokens.values())) == 2)

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        process.stdout.close()

    def api(self, role, path='', payload=None, expected=200, *, token=None):
        headers = {'Content-Type': 'application/json'}
        if role:
            headers['Authorization'] = 'Bearer ' + (token or self.tokens[role])
        with closing(HTTPConnection('127.0.0.1', self.port, timeout=8)) as client:
            client.request('GET' if payload is None else 'POST', '/api' + path,
                           None if payload is None else json.dumps(payload), headers)
            response = client.getresponse()
            text = response.read().decode()
            self.assertEqual(response.status, expected, f'{role} on {path}')
            self.assertFalse(any(value in text for value in self.tokens.values()),
                             'Session secret in HTTP response')
            if response.headers.get_content_type() == 'application/json':
                return json.loads(text)
            return text

    def change(self, run, role, action, expected=200, **extra):
        data = self.api(role, '/' + action, dict(id=run['id'], version=run['version'], **extra),
                        expected)
        if expected == 200:
            return next(row for row in data['runs'] if row['id'] == run['id'])

    def prepare(self):
        draft = self.api('preparer', '/plan', PAIR)['runs'][0]
        self.assertEqual(draft['review'], 'draft')
        return self.change(draft, 'preparer', 'practice_fix')

    def submit(self):
        run = self.change(self.prepare(), 'preparer', 'submit_review')
        self.assertEqual(run['review'], 'submitted')
        return run

    def test_mixed_session_headers_do_not_pick_first_or_last_role(self):
        submitted = self.submit()
        for roles in (('preparer', 'reviewer'), ('reviewer', 'preparer')):
            with closing(HTTPConnection('127.0.0.1', self.port, timeout=8)) as client:
                body = json.dumps(dict(id=submitted['id'], version=submitted['version'])).encode()
                client.putrequest('POST', '/api/approve')
                client.putheader('Content-Type', 'application/json')
                client.putheader('Content-Length', str(len(body)))
                for role in roles:
                    client.putheader('Authorization', 'Bearer ' + self.tokens[role])
                client.endheaders(body)
                response = client.getresponse()
                response.read()
                self.assertEqual(response.status, 401)
        self.assertEqual(self.api('reviewer')['runs'], [submitted])

    def test_permissions_precede_mutations(self):
        self.api(None, expected=401)
        for role in self.tokens:
            self.assertEqual(self.api(role)['role'], role)
        submitted = self.submit()
        for action in ('approve', 'return_review', 'confirm_payees'):
            with self.subTest(action=action):
                self.change(submitted, 'preparer', action, 403)
        for action in ('demo', 'import', 'plan', 'pull', 'map', 'correct', 'restore',
                       'begin_payees', 'verify_payees', 'practice_fix', 'practice_error',
                       'submit_review', 'deliver', 'ack', 'sync', 'reconcile', 'prove', 'design'):
            with self.subTest(action=action):
                self.change(submitted, 'reviewer', action, 403)
        self.assertEqual(self.api('preparer')['runs'], [submitted])
        approved = self.change(submitted, 'reviewer', 'approve')
        self.assertEqual(approved['review'], 'approved')
        self.change(approved, 'reviewer', 'deliver', 403)
        self.api('reviewer', f"/{approved['id']}/export", expected=403)
        self.assertIn('employee', self.api('preparer', f"/{approved['id']}/export"))

    def test_return_and_forged_review(self):
        ready = self.prepare()
        self.change(ready, 'reviewer', 'approve', 400)
        body = dict(id=ready['id'], version=ready['version'], role='reviewer')
        self.api('preparer', '/approve', body, 403)
        self.api('preparer', '/submit_review', body, 400)
        submitted = self.change(ready, 'preparer', 'submit_review')
        self.change(submitted, 'reviewer', 'approve', 400, review='approved')
        for bogus in ('', 'untrusted\ninput', [], None):
            self.change(submitted, 'reviewer', 'return_review', 400, reason=bogus)
        returned = self.change(submitted, 'reviewer', 'return_review', reason='payees')
        self.assertEqual(returned['review'], 'returned')
        self.assertEqual(returned['review_reason'], 'payees')
        self.change(submitted, 'reviewer', 'approve', 400)
        self.change(returned, 'reviewer', 'approve', 400)
        self.change(returned, 'preparer', 'deliver', 400)
        audit = self.api('reviewer', f"/{returned['id']}/audit")
        self.assertNotIn('untrusted', audit)
        self.assertIn('Reviewer', audit)
        self.assertIn('Preparer', audit)
        self.change(returned, 'preparer', 'submit_review', 400)
        corrected = self.change(returned, 'preparer', 'practice_fix')
        self.change(corrected, 'reviewer', 'approve', 400)
        updated = self.change(corrected, 'preparer', 'submit_review')
        self.assertFalse(updated.get('review_reason'))
        self.assertEqual(self.change(updated, 'reviewer', 'approve')['review'], 'approved')

    def test_changed_payees_require_fresh_handoff_even_after_staging(self):
        submitted = self.submit()
        approved = self.change(submitted, 'reviewer', 'approve')
        staged = self.change(approved, 'preparer', 'deliver')
        pending = self.change(staged, 'preparer', 'begin_payees')
        held = self.change(pending, 'preparer', 'practice_error')
        self.change(held, 'preparer', 'submit_review', 400)
        fixed = self.change(held, 'preparer', 'practice_fix')
        self.change(fixed, 'reviewer', 'confirm_payees', 400)
        self.change(fixed, 'preparer', 'sync', 400)
        resubmitted = self.change(fixed, 'preparer', 'submit_review')
        self.change(resubmitted, 'preparer', 'confirm_payees', 403)
        self.change(resubmitted, 'preparer', 'sync', 400)
        self.api('preparer', f"/{approved['id']}/export", expected=400)
        confirmed = self.change(resubmitted, 'reviewer', 'confirm_payees')
        self.assertEqual(confirmed['digest'], approved['digest'])
        self.change(confirmed, 'reviewer', 'sync', 403)
        closed = self.change(confirmed, 'preparer', 'sync')
        self.assertEqual((closed['state'], closed['attempts']), ('reconciled', 1))
        self.assertIn('accepted', self.api('reviewer', f"/{closed['id']}/receipt"))
        self.change(closed, 'preparer', 'sync', 400)
        self.assertEqual(self.api('reviewer')['runs'][0]['attempts'], 1)

    def test_edit_on_another_week_invalidates_submitted_crosswalk(self):
        submitted = self.submit()
        other = self.api('preparer', '/plan', dict(PAIR, period='2027-01-17'))['runs'][0]
        self.change(other, 'preparer', 'correct', group='departments', source='Fresh',
                    previous='D20', target='D29')
        updated = next(r for r in self.api('reviewer')['runs'] if r['id'] == submitted['id'])
        self.assertGreater(updated['version'], submitted['version'])
        self.assertEqual(updated['review'], 'draft')
        self.change(submitted, 'reviewer', 'approve', 400)
        matched = self.change(updated, 'preparer', 'practice_fix')
        self.change(matched, 'reviewer', 'approve', 400)

    def test_restart_cannot_downgrade_and_old_access_expires(self):
        submitted = self.submit()
        old = dict(self.tokens)
        self.stop(self.process)
        plain = subprocess.run(self.args, cwd=self.root, capture_output=True, timeout=8)
        self.assertNotEqual(plain.returncode, 0)
        self.assertFalse(plain.stdout)
        self.start()
        for role, token in old.items():
            self.api(role, expected=401, token=token)
        self.assertEqual(self.api('reviewer')['runs'], [submitted])
        self.change(submitted, 'preparer', 'approve', 403)
        self.assertEqual(self.change(submitted, 'reviewer', 'approve')['state'], 'approved')

    def test_simultaneous_approval_and_return_have_one_winner(self):
        submitted = self.submit()

        def decide(approve):
            body = dict(id=submitted['id'], version=submitted['version'])
            if not approve:
                body['reason'] = 'signoff'
            path = '/api/approve' if approve else '/api/return_review'
            with closing(HTTPConnection('127.0.0.1', self.port, timeout=8)) as client:
                client.request('POST', path, json.dumps(body),
                               {'Authorization': 'Bearer ' + self.tokens['reviewer'],
                                'Content-Type': 'application/json'})
                response = client.getresponse()
                response.read()
                return response.status

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(decide, (True, False)))
        self.assertEqual(sorted(outcomes), [200, 400])
        final = self.api('preparer')['runs'][0]
        self.assertEqual(final['review'], 'approved' if outcomes[0] == 200 else 'returned')
