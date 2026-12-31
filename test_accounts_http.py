"""Exercise named sign-in and release controls through the local HTTP server."""
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import secrets
import selectors
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

from accounts import enroll


SERVER = Path(__file__).resolve().with_name('server.py')
PAIR = dict(source='UKG_demo', target='ADP_demo', period='2027-01-10')


class NamedHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.template = root / 'accounts.json'
        cls.passwords = {}
        for role, name in [('preparer', 'casey'), ('reviewer', 'robin')]:
            cls.passwords[name] = secrets.token_urlsafe(24)
            enroll(cls.template, 'Orchard', role, name, cls.passwords[name])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.register = self.root / 'accounts.json'
        shutil.copy(self.template, self.register)
        self.db = self.root / 'named.sqlite3'
        self.args = ['--practice', '--db', str(self.db)]
        self.private = list(self.passwords.values())
        # Include any encoded verifier or salt without copying one into a failure message.
        for record in json.loads(self.register.read_text())['accounts'].values():
            self.private.extend([record['salt'], record['verifier']])
        self.start()

    def start(self):
        self.server = subprocess.Popen(
            [sys.executable, str(SERVER), *self.args, '--port', '0', '--accounts', str(self.register)],
            cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop, self.server)
        with selectors.DefaultSelector() as selector:
            selector.register(self.server.stdout, selectors.EVENT_READ)
            self.assertTrue(selector.select(12), 'Server did not start')
            url = self.server.stdout.readline().decode().strip()
        self.assertTrue(re.fullmatch(r'http://127\.0\.0\.1:\d+/?', url), 'Expected a plain local URL')
        self.port = urlsplit(url).port

    def check_private(self, text):
        self.assertFalse(any(value in text for value in self.private), 'Credential appeared in output')

    def stop(self, server):
        if server.stdout.closed:
            return
        if server.poll() is None:
            server.terminate()
        output, errors = server.communicate(timeout=10)
        self.check_private((output + errors).decode())
        self.assertFalse(output, 'Unexpected extra launcher output')

    def api(self, path='', payload=None, *, token=None, status=200, second=None):
        body = None if payload is None else json.dumps(payload).encode()
        with closing(HTTPConnection('127.0.0.1', self.port, timeout=10)) as client:
            client.putrequest('GET' if body is None else 'POST', '/api' + path)
            for value in (token, second):
                if value:
                    client.putheader('Authorization', 'Bearer ' + value)
            if body is not None:
                client.putheader('Content-Type', 'application/json')
                client.putheader('Content-Length', str(len(body)))
            client.endheaders(body)
            response = client.getresponse()
            text = response.read().decode()
            self.assertEqual(response.status, status, path)
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.check_private(str(response.headers) + text)
            if response.headers.get_content_type() == 'application/json':
                return json.loads(text)
            return text

    def login(self, name):
        data = self.api('/login', dict(username=name, password=self.passwords[name]))
        self.assertTrue(data['token'])
        self.assertGreater(data['expires_in'], 0)
        self.private.append(data['token'])
        return data['token']

    def test_credentials_and_role_are_bound_to_the_account(self):
        self.assertEqual(self.api('/access'), {'named': True})
        self.api(status=401)
        self.api('/plan', PAIR, status=401)
        mismatch = self.api('/login', dict(username='casey', password=self.passwords['robin']), status=401)
        unknown = self.api('/login', dict(username='alex', password=self.passwords['robin']), status=401)
        self.assertEqual(mismatch, unknown)
        self.api('/login', dict(username='casey', password=self.passwords['casey'],
                                role='reviewer'), status=400)
        prep, review = self.login('casey'), self.login('robin')
        self.api('/login', dict(username='robin', password=self.passwords['robin']),
                 token=prep, status=400)
        for token, actor, role in [(prep, 'casey', 'preparer'), (review, 'robin', 'reviewer')]:
            view = self.api(token=token)
            self.assertEqual((view['actor'], view['role']), (actor, role))
        for first, second in [(prep, review), (review, prep)]:
            self.api('/plan', PAIR, token=first, second=second, status=401)
        self.assertFalse(self.api(token=prep)['runs'])

    def test_sign_in_limit_applies_before_granting_a_session(self):
        for _ in range(5):
            self.api('/login', dict(username='casey', password=secrets.token_urlsafe(24)), status=401)
        self.api('/login', dict(username='casey', password=self.passwords['casey']), status=429)

    def test_logout_invalidates_only_the_selected_session(self):
        prep, review = self.login('casey'), self.login('robin')
        self.assertTrue(self.api('/logout', {}, token=prep)['ok'])
        self.api(token=prep, status=401)
        self.api('/plan', PAIR, token=prep, status=401)
        self.assertEqual(self.api(token=review)['actor'], 'robin')
        fresh = self.login('casey')
        self.assertFalse(self.api(token=fresh)['runs'])
        self.api(token=prep, status=401)
        replacement = self.login('casey')
        self.api(token=fresh, status=401)
        self.assertEqual(self.api(token=replacement)['actor'], 'casey')

    def test_missing_roster_revokes_both_sessions_until_new_login(self):
        prep, review = self.login('casey'), self.login('robin')
        self.register.unlink()
        self.api(token=prep, status=401)
        with closing(HTTPConnection('127.0.0.1', self.port, timeout=10)) as client:
            client.request('GET', '/healthz')
            response = client.getresponse()
            self.assertEqual(response.status, 503)
            self.assertFalse(json.loads(response.read())['ready'])
        shutil.copy(self.template, self.register)
        self.api(token=prep, status=401)
        self.api(token=review, status=401)
        self.assertEqual(self.api(token=self.login('casey'))['actor'], 'casey')

    def test_handoff_and_audit_use_the_authenticated_actor(self):
        prep, review = self.login('casey'), self.login('robin')
        self.api('/plan', PAIR, token=review, status=403)
        run = self.api('/plan', PAIR, token=prep)['runs'][0]

        def change(action, token, status=200, **extra):
            nonlocal run
            body = dict(id=run['id'], version=run['version'], **extra)
            result = self.api('/' + action, body, token=token, status=status)
            if status == 200:
                run = result['runs'][0]

        change('practice_fix', prep)
        change('submit_review', prep, 400, actor='robin')
        change('submit_review', prep)
        change('approve', prep, 403)
        change('approve', review, 400, actor='casey')
        change('approve', review)
        self.assertEqual((run['submitted_by'], run['approved_by']), ('casey', 'robin'))
        change('deliver', review, 403)
        change('deliver', prep)
        change('sync', review, 403)
        change('sync', prep)
        self.assertEqual((run['state'], run['attempts']), ('reconciled', 1))
        path = f"/{run['id']}/audit"
        self.api(path, status=401)
        audit = self.api(path, token=review)
        for action, actor in [('Submitted', 'casey'), ('Approved', 'robin'), ('API attempt', 'casey')]:
            lines = [line for line in audit.splitlines() if action in line]
            self.assertEqual(len(lines), 1, action)
            self.assertIn(actor, lines[0])

    def test_restart_requires_login_and_blocks_unauthenticated_downgrade(self):
        prep, review = self.login('casey'), self.login('robin')
        run = self.api('/plan', PAIR, token=prep)['runs'][0]
        for action, token in [('practice_fix', prep), ('submit_review', prep), ('approve', review)]:
            body = dict(id=run['id'], version=run['version'])
            run = self.api('/' + action, body, token=token)['runs'][0]
        self.assertEqual(run['state'], 'approved')
        self.stop(self.server)
        for mode in [[], ['--dual-review']]:
            plain = subprocess.run([sys.executable, str(SERVER), *self.args, '--port', '0', *mode],
                                   cwd=self.root, capture_output=True, timeout=10)
            self.assertNotEqual(plain.returncode, 0)
            self.assertFalse(plain.stdout)
            job = subprocess.run([sys.executable, str(SERVER.with_name('run_week.py')),
                                  *self.args, *mode, '--release-approved', *PAIR.values()],
                                 cwd=self.root, capture_output=True, timeout=10)
            self.assertEqual(job.returncode, 1)
            self.assertEqual(json.loads(job.stdout)['state'], 'held')
        # A second roster cannot inherit the original identity bindings.
        replacement = self.root / 'other.json'
        for role, name in [('preparer', 'casey'), ('reviewer', 'robin')]:
            enroll(replacement, 'Orchard', role, name, secrets.token_urlsafe(24))
        changed = subprocess.run([sys.executable, str(SERVER), *self.args, '--port', '0',
                                  '--accounts', str(replacement)],
                                 cwd=self.root, capture_output=True, timeout=10)
        self.assertNotEqual(changed.returncode, 0)
        self.assertFalse(changed.stdout)
        self.start()
        self.api(token=prep, status=401)
        self.api(token=review, status=401)
        self.assertEqual(self.api(token=self.login('robin'))['runs'], [run])
