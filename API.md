# Connect a time API to a payroll API

This is a synthetic local integration lab. The four names below are fictional. Each service listens on its own loopback port and checks its own credential. The console makes real HTTP requests through server-side adapters. No provider credentials or internet endpoints are used.

## Try the four combinations

```sh
python server.py --api-lab --port 0
```

Open the printed private link. Select a source, a destination and a week ending date. Click **Import hours**, verify the entries and crosswalk, **Approve payroll file**, **Stage in local outbox**, then **Send and verify**. Download the audit and receipt. No CSV upload is required. Changing a selector prepares the next import. It cannot redirect a reviewed batch.

Use a different week for each pairing in the same workspace. Approval locks all overlapping weeks for the workspace, even on other routes. A repeated identical source file is bound to its original route. To test a different target for the same week, use a separate *synthetic* test workspace.

| Week ending | Source read | Destination write | Expected |
| --- | --- | --- | --- |
| 2027-01-03 | TimeDesk · GET /v1/time | PayDesk · POST /v1/batches | 4 entries, 27.75 h |
| 2027-01-10 | ShiftGrid · POST /v2/shifts/search | WageHub · PUT /v2/earnings/{batch} | 4 entries, 25.50 h |
| 2027-01-17 | TimeDesk · GET /v1/time | WageHub · PUT /v2/earnings/{batch} | 4 entries, 27.75 h |
| 2027-01-24 | ShiftGrid · POST /v2/shifts/search | PayDesk · POST /v1/batches | 4 entries, 25.50 h |

For example, ShiftGrid reports SG002 as 390 minutes for badge W006. The source adapter calculates 6.50 hours exactly. The operator checks the mapping to employee E1006, pay code REG, cost center D10 and site WH1. WageHub receives 650 hundredths as an integer. PayDesk would receive the string "6.50". Both must return the same employee, date, code, allocation and hours after decoding.

## Configure different systems

The [connector builder](BUILDER.md) can derive this configuration from supported OpenAPI JSON documents. It also includes a separate unattended fixture check and a repeatable job that waits for human approval on configured routes.

[examples/connectors.json](examples/connectors.json) shows a third layout. Supply two trusted local test services implementing those contracts before launching with `python server.py --connectors examples/connectors.json --port 0`. The automated example `python -m unittest -v test_endpoint_config` starts its own temporary services and sets disposable credentials. It exercises different endpoint prefixes, renamed fields, a separate receipt path and an initially pending response.

A registry has a tenant matching the selected workspace, a dictionary of sources and a dictionary of targets. Every source can feed every destination in the registry. Only register pairs that may interoperate. Use separate workspaces for unrelated payroll populations.

| Setting | Meaning |
| --- | --- |
| adapter | Source time or shifts, destination batch or ledger. Each defines the HTTP method, envelope, pagination, field types and units. |
| port, path | Local TCP port 1024–65535 and base path with alphanumeric, dash and underscore segments. The server fixes the host to 127.0.0.1. No redirects or proxy settings are followed. |
| receipt_path | Optional destination base for GET status. The path defaults to the write base. The connector appends /{batch} to the lookup base and to PUT writes. |
| auth, token_env | bearer adds an Authorization bearer header. key adds X-API-Key. The credential comes from a named FLOWFORGE_ environment variable, never a browser input. Use disposable test secrets only. |
| account | Stable local name of the expected account, included in the route identity. This label cannot verify the provider identity behind a credential. |
| fields | Optional dictionary from adapter line field to actual JSON property name. Unspecified fields keep their names. Reserved keys, unknown fields and collisions with unchanged fields fail validation. |

One adapter per contract avoids building a new translator for every source/destination combination. To support a different envelope, authorization flow, unit policy or acknowledgment format, implement and test an additional adapter. Changing a URL alone does not establish compatibility.

## Wire contracts

- **time** uses GET with period and an optional opaque cursor. The response has items, next and an integer total. Each item uses the ten [time fields](ONBOARDING.md) as strings. A null next closes the chain. Total count must be stable and complete within 50 pages.
- **shifts** uses POST with weekEnding. The response contains weekEnding, count and results. Row fields are id, badge, date, payCode, team, site, minutes, approved and signed. Flags must be booleans. Whole minutes must convert exactly to hundredths of an hour. For example, 61 minutes require a separately approved rounding policy and fail here.
- **batch** uses POST with batch, period and lines. String fields are entry, employee, date, earning, cost_center, site and hours. Each receipt line adds status equal to accepted.
- **ledger** uses PUT with reference, weekEnding and earnings. Fields are ref, person, workDate, payCode, department, location and integer hundredths. Each receipt line adds the boolean accepted.
- Both writers include an Idempotency-Key equal to the batch ID. A successful write returns a matching reference. GET on the receipt path returns 404 for an absent batch, 202 for processing, or 200 with the complete payload and its per-line acceptance fields. This particular interpretation of 404 is part of the fixture contract. Do not assume it for an arbitrary external provider.

Responses must be JSON within 2 MB. The local client uses a four-second socket timeout. A maximum of 2,000 rows, the canonical time file limits and one seven-day period apply. There is no automatic monetary conversion, tip allocation, overtime calculation or rounding.

## Route and recovery rules

1. The source adapter normalizes data into the same reviewed time model as the file importer. Each API pair starts with the tenant's startup mapping. Corrections affect open drafts and future imports for that pair only. The file crosswalk and other API pairs remain independent.
2. The saved route binds the workspace, adapter identities, paths, translation settings and receipt contract. Registered endpoints also pin account labels and ports. Lab listeners use a persistent provider identity and change ephemeral ports and keys on restart. Keep the adjacent .providers.sqlite3 database with the console database.
3. Approval locks the export. Before a new write the server looks up the receipt and, if absent, reads the source again. Changed time or revoked sign-off stops the write. The operator must investigate after a post-approval change. Editing closed payroll or making a substitute workspace to bypass a hold is unsupported.
4. The receiver stores one effect per batch. Identical replays are safe under this contract. A changed body with the same key produces a conflict. A lost response leaves the run staged. Choose **Retry and verify** to look up the existing receipt first. Once the receiver confirms the batch, a missing receipt requires investigation. A mismatched, rejected or partial receipt never closes the run.
5. The server checks the full set of entries against the immutable export. Manual receipts, demo acceptance and SFTP are disabled for API batches. The application audit excludes tokens and raw provider responses.

## Verification and limits

Run `python -m unittest -v test_api_lab test_routes test_endpoint_config` or the [full suite](README.md). Tests include the four pairings, independent destination field checks, changed mappings, authorization, restart after a lost response, cursor truncation, employee swaps, endpoint changes and pending receipts. The browser suite exercises every pair on desktop and mobile.

All connections use loopback HTTP with synthetic fixtures. These tests cannot prove access to a vendor sandbox or a production account. Live integration would require vendor-specific authorization and TLS, authoritative source approval, receiver identity validation, independent controls, provider retry rules, operational support and a signed-off data contract. There is no external posting or automatic approval.

## Final sign-off

In [separate review mode](REVIEW.md) each API source must provide a second read for the final sign-off report. The practice and lab sources supply it automatically. In a custom registry set the source property `"signoff_path": "/v1/signoffs"` or use the equivalent local test path. This option also enables the check in single-operator mode. The path must be distinct from the time and token paths. The adapter uses the same loopback server and credentials as the time read. Changing the report path changes the route identity.

For a fictional one-entry week, `GET /v1/signoffs?period=2027-01-10` returns HTTP 200 and this JSON.

```json
{
  "start": "2027-01-04",
  "end": "2027-01-10",
  "revision": "r1",
  "entries": [
    {"entry": "SG001", "worker": "W005", "department": "Fresh", "location": "West", "status": "final"}
  ]
}
```

The seven-day period and each source assignment must match exactly. Every entry must occur once with final status. The adapter stores a digest including the revision and ignores row order. A missing or changed report, a preparatory lock, a revocation or a new revision blocks a new write. If the receiver already accepted the file, retry checks its receipt. This is a local test contract. Confirm fields, authorization, revision behavior and finality with the actual source before designing a provider adapter.
