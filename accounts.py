"""Local, synthetic two-account enrollment and short-lived console sessions."""
import argparse
import fcntl
from getpass import getpass
from hashlib import pbkdf2_hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic
import unicodedata

from payroll import Invalid, digest, identifier, require

ROLES = ('preparer', 'reviewer')
LIFETIME = 900
WINDOW = 60
MAX_FAILURES = 5
FORMAT = 'pbkdf2-sha256-600000-v1'


def _password(value):
    require(isinstance(value, str), 'Enter a passphrase.')
    value = unicodedata.normalize('NFC', value)
    require(15 <= len(value) <= 128 and value.strip() and value.isprintable(),
            'Use 15 to 128 printable characters.')
    return value.encode('utf-8')


def _derive(password, salt):
    return pbkdf2_hmac('sha256', password, bytes.fromhex(salt), 600_000).hex()


def _unique(items):
    require(len(items) == len(dict(items)), 'Duplicate account fields.')
    return dict(items)


def _assignments(grants):
    """Scope exact assignments to the named API source or the file importer."""
    # Leave room for two accounts even with maximum-length codes in the 4 KiB roster.
    require(isinstance(grants, list) and 1 <= len(grants) <= 24,
            'Use one to 24 reviewer assignments.')
    result = set()
    for grant in grants:
        require(isinstance(grant, (list, tuple)) and len(grant) == 3
                and (grant[0] == '@file' or identifier(grant[0]))
                and identifier(grant[1]) and identifier(grant[2]), 'Invalid source assignment.')
        require(tuple(grant) not in result, 'Duplicate source assignment.')
        result.add(tuple(grant))
    return sorted(result)


def _read(path, tenant):
    # No symlinks, pipes, shared files, extra fields or executable input.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as file:
        info = os.fstat(file.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and not info.st_mode & 0o077,
                'Keep the account file private to its owner.')
        raw = file.read(4097)
    require(len(raw) <= 4096, 'Invalid account file size.')
    data = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
    require(isinstance(data, dict) and set(data) == {'tenant','format','accounts'}
            and data['tenant'] == tenant and data['format'] == FORMAT,
            'Check the workspace and account format.')
    records = data['accounts']
    require(isinstance(records, dict) and set(records) <= set(ROLES), 'Invalid roles.')
    for role, record in records.items():
        fields = {'username','salt','verifier'}
        if role == 'reviewer' and isinstance(record, dict) and 'assignments' in record:
            _assignments(record['assignments'])
            fields.add('assignments')
        require(isinstance(record, dict) and set(record) == fields
                and identifier(record['username'])
                and isinstance(record['salt'], str) and re.fullmatch('[0-9a-f]{32}',record['salt'])
                and isinstance(record['verifier'], str) and re.fullmatch('[0-9a-f]{64}',record['verifier']),
                'Invalid account entry.')
    for key in ('username', 'salt', 'verifier'):
        require(len({r[key].lower() for r in records.values()}) == len(records),
                'Use separate accounts for the two roles.')
    return records, digest(raw)


def enroll(path, tenant, role, username, password, *, assignments=None):
    """Provision one fixed role offline. Never print a password or pass it via argv."""
    path = Path(path)
    require(identifier(tenant) and identifier(username) and role in ROLES, 'Invalid tenant, username or role.')
    if assignments is not None:
        require(role == 'reviewer', 'Only a reviewer can have assignments.')
        assignments = _assignments(assignments)
    secret = _password(password)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Serialize the read/replace pair even when the account file is new.
    directory = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        try:
            records, _ = _read(path, tenant)
        except FileNotFoundError:
            records = {}
        require(role not in records, 'This role is already enrolled.')
        for record in records.values():
            require(record['username'].lower() != username.lower()
                    and not secrets.compare_digest(_derive(secret, record['salt']), record['verifier']),
                    'Use separate usernames and passphrases for the two roles.')
        salt = secrets.token_hex(16)
        records[role] = dict(username=username, salt=salt, verifier=_derive(secret, salt))
        if assignments is not None:
            records[role]['assignments'] = assignments
        data = dict(tenant=tenant, format=FORMAT, accounts=records)
        with NamedTemporaryFile(dir=path.parent, mode='w', delete_on_close=False) as file:
            json.dump(data, file, sort_keys=True)
            file.flush()
            os.fsync(file.fileno())
            os.replace(file.name, path)
        os.fsync(directory)
    finally:
        os.close(directory)


class Throttled(Invalid):
    pass


class Accounts:
    """One private, frozen pair per workspace. New logins replace previous sessions."""
    def __init__(self, path, tenant):
        self.path, self.tenant = Path(path), tenant
        self.records, self.pin = _read(self.path, tenant)
        require(set(self.records) == set(ROLES), 'Enroll both preparer and reviewer before starting.')
        grants = self.records['reviewer'].get('assignments')
        self.review_scope = None if grants is None else frozenset(map(tuple, grants))
        self.lock = Lock()
        self.sessions = {}
        self.failures = []

    def check(self):
        try:
            _, current = _read(self.path, self.tenant)
            if current == self.pin:
                return
        except (OSError, ValueError, RecursionError):
            pass
        with self.lock:
            self.sessions.clear()
        raise Invalid('Accounts unavailable. Restore the original private file.')

    def login(self, username, password):
        self.check()
        with self.lock:
            now = monotonic()
            self.failures = [stamp for stamp in self.failures if now - stamp < WINDOW]
            if len(self.failures) >= MAX_FAILURES:
                raise Throttled('Too many unsuccessful attempts. Wait one minute.')
            role = next((key for key, value in self.records.items() if value['username'] == username), None)
            # Unknown accounts use the same password verification work and failure response.
            record = self.records[role or 'preparer']
            try:
                candidate = _password(password)
            except Invalid:
                candidate = b''
            valid = secrets.compare_digest(_derive(candidate, record['salt']), record['verifier'])
            if not (role and candidate and valid):
                self.failures.append(monotonic())
                return None
            token = secrets.token_urlsafe(32)
            self.sessions[role] = (token, monotonic() + LIFETIME)
            return {'token':token, 'expires_in':LIFETIME}

    def resolve(self, bearer, *, logout=False):
        try:
            self.check()
        except Invalid:
            # Expire the view in the browser as well as revoking the server sessions.
            return None
        with self.lock:
            for role, (token, expires) in tuple(self.sessions.items()):
                if monotonic() >= expires:
                    del self.sessions[role]
                elif secrets.compare_digest(bearer.encode(), ('Bearer ' + token).encode()):
                    if logout:
                        del self.sessions[role]
                    return role, self.records[role]['username']
        return None


def main():
    parser = argparse.ArgumentParser(description='Enroll one synthetic local payroll account.')
    parser.add_argument('path', type=Path)
    parser.add_argument('role', choices=ROLES)
    parser.add_argument('username')
    parser.add_argument('--tenant', default='Orchard')
    parser.add_argument('--assignment', action='append', nargs=3,
                        metavar=('SOURCE', 'DEPARTMENT', 'LOCATION'),
                        help='Use an API source name or @file. Repeat for each permitted assignment.')
    args = parser.parse_args()
    try:
        pause = Path('runtime/PAUSE')
        require(not pause.exists() and not pause.is_symlink(), 'Local processing is paused.')
        require(sys.stdin.isatty(), 'Enter the passphrase from a private terminal.')
        first = getpass('New passphrase (15 to 128 characters): ')
        require(first == getpass('Repeat passphrase: '), 'Passphrases did not match.')
        enroll(args.path, args.tenant, args.role, args.username, first, assignments=args.assignment)
        print('Enrolled the ' + args.role + ' account.')
    except Invalid as exc:
        raise SystemExit(str(exc)) from None
    except (ValueError, OSError, RecursionError, EOFError):
        raise SystemExit('Cannot enroll. Check private file access and format.') from None


if __name__ == '__main__':
    main()
