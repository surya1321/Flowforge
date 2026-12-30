"""Short-lived client-credentials grants for isolated loopback services only."""
from base64 import b64encode
import http.client
import json
import re
from threading import Lock
from time import monotonic
from urllib.parse import quote_plus

from payroll import Invalid, require


def _unique(items):
    if len(dict(items)) != len(items):
        raise ValueError
    return dict(items)


class ClientCredentials:
    """Each endpoint has an independent in-memory grant and renewal lock."""

    def __init__(self, port, path, client_id, secret):
        self._port, self._path = port, path
        pair = f'{quote_plus(client_id)}:{quote_plus(secret)}'.encode('ascii')
        self._authorization = 'Basic ' + b64encode(pair).decode('ascii')
        self._access = None
        self._renew_at = 0
        self._lock = Lock()

    def get(self):
        with self._lock:
            started = monotonic()
            if self._access and started < self._renew_at:
                return self._access
            self._access = None
            token, lifetime = self._grant()
            renew_at = started + lifetime - min(15, lifetime / 10)
            require(monotonic() < renew_at, 'Token expired in transit. Check the local issuer.')
            self._access, self._renew_at = token, renew_at
            return token

    def reject(self, token):
        with self._lock:
            # A concurrent request may already have obtained a replacement.
            if self._access == token:
                self._access = None

    def _grant(self):
        conn = http.client.HTTPConnection('127.0.0.1', self._port, timeout=4)
        try:
            conn.request('POST', self._path, b'grant_type=client_credentials', {
                'Accept': 'application/json',
                'Authorization': self._authorization,
                'Content-Type': 'application/x-www-form-urlencoded',
            })
            response = conn.getresponse()
            if response.status != 200 or response.headers.get_content_type() != 'application/json':
                raise ValueError
            raw = response.read(16385)
            if len(raw) > 16384:
                raise ValueError
            result = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique)
            if not isinstance(result, dict):
                raise ValueError
            token, lifetime = result.get('access_token'), result.get('expires_in')
            if not (isinstance(token, str) and len(token) <= 4096
                    and re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', token)
                    and isinstance(result.get('token_type'), str)
                    and result['token_type'].lower() == 'bearer'
                    and type(lifetime) is int and 1 <= lifetime <= 86400):
                raise ValueError
            return token, lifetime
        except (ValueError, RecursionError, OSError, http.client.HTTPException):
            # Never forward response content, Basic authorization or tokens to audit.
            raise Invalid('Local token grant failed. Verify client credentials and issuer.') from None
        finally:
            conn.close()
