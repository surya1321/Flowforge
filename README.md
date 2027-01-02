# FlowForge · Time to payroll

A local console for engineers who move weekly approved time into payroll staging. Configure customer-specific identifiers, stop on missing mappings, review corrections, lock one export and check the receipt line by line. A change to an employee or earning code fails reconciliation even when totals still match.

**Synthetic data only.** This is a working local prototype. It does not calculate pay, authorize time in the source system, submit payroll, or connect to a vendor. The optional field classifier runs locally. No external model, API account or cloud service is needed.

## Start with the payment check

Run `python server.py --practice --port 0` on Linux with Python 3.12 and open the private link. Choose **Workflows**, drag UKG_demo to the source and ADP_demo or Paycor_demo to the destination, choose a week and import. Select **Try wrong account** to see a payment hold. Select **Try corrected file** to review a correction. These free local examples use fictional contracts. No vendor account or bank is connected.

| Guide | What to try |
| --- | --- |
| [Named accounts](ACCOUNTS.md) | Enroll a preparer and reviewer, sign in separately and verify who approved the batch |
| [Reviewer assignments](ACCOUNTS.md#limit-review-to-specific-assignments) | Hold a whole batch when any source, department or location falls outside the reviewer’s authority |
| [Separate review](REVIEW.md) | Try the preparer and reviewer links with `python server.py --practice --dual-review --port 0` |
| [Payment details](PAYMENT_CHECKS.md) | Stop incorrect references, replace the client file and verify a correction |
| [Workflow designer](WORKFLOWS.md) | Save a route and reopen a held batch on desktop or mobile |
| [Mapping suggestions](MAPPING.md) | Try the local classifier and review uncertain fields |
| [Access tokens](AUTH.md) | Test expiry, renewal, throttling and recovery |
| [Operations](OPERATIONS.md) | Run the supervised private console and review release blockers |

## Build a connector and check automation

Run `python server.py --port 0` and select **Connector builder**. Load the sample OpenAPI documents, check the field suggestions and download the proposed registry. Choose **Run lab checks** or run `python prove.py` for a no-input exercise of all four synthetic API pairs. The separate weekly command stops for human review and can release an approved test batch on a later invocation.

[Builder, unattended tests and weekly job](BUILDER.md)

## Try API-to-API delivery

Run `python server.py --api-lab --port 0` and open the printed private address. Choose a time source and a payroll destination independently. Review, approve, stage and send the batch. Four synthetic HTTP services use distinct endpoints, credentials and JSON formats. They run locally in the server process with an independent receiver database.

[API guide and route matrix](API.md) · [Example endpoint registry](examples/connectors.json)

## Start the guided file example

Use Linux, Python 3.12 and a modern browser. The console itself needs only the Python standard library.

```sh
python server.py --port 0
```

Open the private loopback link printed in the terminal. Treat that URL as a password. The fragment is removed by the browser and kept in this tab's session storage. The process generates a new token on restart. The database persists in the ignored runtime directory. Use Ctrl+C to stop.

1. Click **Load demo batch** in an empty workspace. A fictional distributor has 12 time entries totaling 89.75 hours. The source indicates approval and sign-off. One entry needs an earning code.
2. Filter for **Exceptions**. Check T012, 7.25 hours in Dispatch. For this example only, map NIGHT to SHIFT. Review all 12 rows. Use **Correct a mapping** if a value is wrong. Saving a correction changes matching file drafts and future file imports in this workspace. API pairs have independent mappings.
3. Choose **Approve payroll file** after review. The week locks and a fixed CSV becomes available. **Stage in local outbox** stores a local copy. The internal state named delivered means staged.
4. Choose one receipt path. **Simulate acceptance** is a guided example in default mode. To test independent evidence, add a final column named `status` with `accepted` on every exported line and choose **Import receipt**. Try an incorrect earning first. A mismatch leaves the batch open and requires a corrected manual file. The [local SFTP exercise](SFTP.md) is the third option.
5. Download **Audit log** for a Markdown record. Reimporting the same sample returns the same run. Start a separate demo with `python server.py --tenant Orchard2 --port 0`. Never create a second workspace to bypass a real-world delivery decision.

## Reuse across clients

Follow [Onboarding](ONBOARDING.md) to check a second file layout and generate a frozen client profile. The example has four records, two employees, 23.00 hours and ten alternate headings. The profile command checks explicit matches and blocks missing codes. It does not guess how a client pays people. Custom workspaces disable guided acceptance and the example loader.

| Input | Contract |
| --- | --- |
| Time CSV | UTF-8, exact set of ten columns, 1–2,000 entries, ≤500,000 characters. Download **Sample CSV** in the default workspace. |
| Dates and time | One seven-day period ending on period, inclusive. ISO dates, decimal hours in (0,24] with up to two decimal places. No inferred overtime or rounding. |
| Identifiers | Unique entry per file. Exact worker, code, department and location crosswalks. One worker per destination employee. |
| Approval | Y required in both approved and signed_off. These fields are synthetic assertions. |
| Output | batch, period, entry, employee, date, earning, cost_center, site, hours. Decimal hours use two places. |
| Receipt | Same fields plus status. Accepted lines may be reordered. All values must match the locked strings exactly. Maximum 1,000,000 characters. |

A changed import replaces the open draft for that week. Select a replaced draft and use the explicit restore control to revalidate it. Approval closes overlapping drafts. Post-approval adjustments, partial reissue and reversal require a separate reviewed process outside this prototype.

## Verify from a clean checkout

Use Python 3.12, Node 24, npm, OpenSSH client, and installed Chromium or Chrome. Run in the repository root.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-test.txt
npm ci --ignore-scripts
export CHROMIUM_PATH="$(command -v chromium || command -v google-chrome)"
npm test
```

The Python tests check HTTP access, per-workspace data separation, input limits, retries, correction, overlap races, restarts, rejected receipts, CLI onboarding and real loopback SSH file transfers. Chromium tests on desktop and mobile drive import, mapping, correction, approval, export, reload, an invalid receipt, corrected receipt, audit and replay. Use `python -m unittest -v test_payroll.LocalExchange` to isolate the transfer and receipt exercise. The workflow runs for pushes and pull requests. Its scheduled daily job applies once the workflow is on the default branch.

## Design and deployment boundary

- `onboard.py` reads two local files. `payroll.py` applies deterministic rules and stores configuration, source, exports, receipts, period locks and event records in SQLite. A write transaction and a reviewed version protect each transition. [Decisions and failure cases](DECISIONS.md) document the controls.
- `server.py` binds one tenant to 127.0.0.1, checks Host, Origin when present, and a random bearer token. `app.js` renders the operator console. `transport.py` uses the OpenSSH client only with a trusted loopback fixture. No third-party page scripts, external model calls or telemetry.
- The default console has one operator. Optional separate review enforces two roles locally. In link mode the launcher sees both links. Named mode prints a plain loopback URL and requires account sign-in. Independent identity verification, tamper-proof audit, encryption at rest, retention automation and authoritative vendor verification remain open. Keep it off public interfaces. Treat the local database, terminal output, tokens and downloads as private. The browser loads the workspace history in memory. Keep sessions small.
- Production requires an agreed file or API contract, independently verified totals, permission and credential controls, current source sign-off, destination idempotency, cutoff and correction policies, recovery drills, performance tests, monitoring and an authorized sandbox. A matched test receipt does not establish that payroll ran.

The archived issue-routing example in `legacy/` is separate from this application.
