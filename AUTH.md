# Renewable credentials in the local lab

FlowForge can request short-lived access tokens from a test service on the same computer. A source and a destination each have their own client ID, client secret, token and renewal lock. The four built-in services can act as separate issuers. They use randomly generated test secrets, listen on loopback and make no vendor calls. **Never use real credentials or employee records here.**

## Try it

For a browser exercise, run `python server.py --practice --port 0` and open the private link from the terminal. Choose UKG_demo and ADP_demo or Paycor_demo. These are fictional scenarios backed by ShiftGrid, PayDesk and WageHub. They use local short-lived grants and the built-in payee register. The console never needs a client ID or secret pasted into the browser.

Run `python -m unittest -v test_oauth` from the project directory on Python 3.12. The tests start disposable HTTP listeners, verify token renewal and check the destination database. No account, key or network subscription is needed.

To run an interactive Python example, enter `python` in the project directory and paste the following. It reads four time entries. The test database is removed at the end of the block.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from api_lab import lab
from connectors import Routes
from payroll import Bridge

with TemporaryDirectory() as folder, lab(Path(folder)/"provider.db", oauth=True) as config:
    routes = Routes(config)
    bridge = Bridge(Path(folder)/"review.db")
    rid = routes.pull(bridge, "ShiftGrid", "PayDesk", "2027-01-03")
    draft = bridge.view()["runs"][0]
    print(rid, draft["hours"], draft["state"])

```

The expected result is a new draft with 25.50 hours, ready for review. Authentication does not approve payroll.

## Use a separate local simulator

The existing [registry](API.md) accepts an optional OAuth client credentials mode. A source entry for a trusted synthetic simulator could look like this.

```json
{
  "adapter": "time",
  "port": 32101,
  "path": "/v1/time",
  "account": "Lab",
  "auth": "oauth2",
  "client_id": "demo-time",
  "token_path": "/oauth/token",
  "token_env": "FLOWFORGE_LOCAL_TIME_SECRET"
}
```

Use this structure inside the registry's sources or targets with the appropriate adapter. The test issuer must listen on the same loopback port as the API. Set the named environment variable to the simulator's disposable client secret before startup. Each endpoint should have its own credentials. Restart the console after changing a secret. The registry only contains the environment variable name. Client ID, account, authentication type and token path are part of the approved route identity. Secret values and short-lived tokens are excluded. The OpenAPI importer does not infer an issuer or choose credentials.

## Renewal and failure rules

1. On first use, the connector requests an access token using HTTP Basic client authentication and a form body with `grant_type=client_credentials`. See [RFC 6749 §4.4](https://www.rfc-editor.org/rfc/rfc6749#section-4.4). Requests stay on 127.0.0.1. The test issuer grants a 60-second token. Its maximum is 256 unexpired tokens per fixture.
2. A valid response is a JSON object containing a bearer token and an integer `expires_in` between 1 and 86,400 seconds. Oversized, duplicate-key, malformed or already expired grants are rejected. The access token is held in memory only. The client requests a new grant on the next use once 90% of the lifetime has passed or 15 seconds remain, whichever comes later. A monotonic clock starts before the network call. Parallel requests share one renewal.
3. After an HTTP 401, discard the rejected token. Retry a read once with a new token. After an HTTP 429, retry a read once only if the server specifies a delay of 0, 1 or 2 seconds in Retry-After. Eligible reads are GET requests and the supported read-only shift search POST. Missing, invalid or longer delays require a later attempt. Token requests themselves have no automatic retry.
4. Never retry a payroll write inside the HTTP client. A failed send leaves the batch open. Check the original receipt before another write. The synthetic contract defines a missing receipt as 404 and enforces a unique batch key. Other providers may require different recovery steps.
5. If authentication fails, check the simulator, issuer path, client ID and secret source. Keep the account and approved route unchanged. After fixing configuration, resume the same run. Do not print tokens, copy secret values into the console or substitute an unrelated account.

## Evidence and remaining checks

Regression tests simulate invalid credentials, a revoked token, concurrent renewal, malformed responses, expired grants, throttling and a receiver that stores a batch but replies with 401. That last scenario checks the receipt on the next attempt and leaves exactly one stored batch. Other tests check that access tokens and secrets stay out of the review state, audit and database files.

This is an isolated HTTP test harness. A live client needs TLS, confirmed token and resource hosts, verified tenant and scope, secure secret rotation, the issuer's actual grant and any required mutual TLS or certificate renewal. The lab does not renew client secrets, certificates, personal refresh tokens or provider subscriptions. It does not establish access to any vendor.
