# Implementation record · 29 December 2026

## Scope and evidence

Demonstrate a complete synthetic weekly time handoff in a local environment. Use configurable mappings, manual review and exact results. Keep payment instructions, employee personal details, provider credentials and model inference out of the workflow. The examples are invented. Measure hands-on setup, QA, review and support separately before discussing time savings.

## Review findings and fixes

| Finding | Decision | Verification |
| --- | --- | --- |
| Overlapping weeks could pass a lock keyed only on period end. | Atomically test seven-day coverage on import and approval. Retire competing drafts. | Concurrent overlapping approvals yield one winner. |
| A maximum export could exceed the original input limit. Aliases also changed which limit applied. | Apply the time limit explicitly and allow a larger receipt. | Exercise a 2,000-entry export and oversize aliased input. |
| An import could strand the previous valid draft. | Block demo replacement. Support explicit restoration with a check on the current version. | Restore a replaced run, lock it and reject later restoration. |
| Wrong mappings could persist across weeks. | Correct open mappings under version control and record before and after values. Never recompute an approved file. | Two open weeks change together. Approved bytes stay identical. |
| Incomplete profiles could inherit demonstration values. | Require complete groups, unique headings and unambiguous JSON. Keep custom mode separate. | Missing maps, duplicate keys and simulated acceptance fail. |
| Transfers could be repeated to a different receiver on retry. | Bind each attempt to the original loopback endpoint, user and pinned host file. Retain the remote claim. | Restart, change each identity component and confirm no second exchange. |
| A manual receipt could close an SFTP batch. Simulated acceptance could bypass rejected manual evidence. | Lock the channel on first use, retain the failure event and refresh stale UI versions. | Test all three paths plus manual correction in two browser sizes. |
| A matched grand total could hide a wrong employee or code. | Verify entry identity, multiplicity, status and exact fields. Show the first difference using trusted identifiers. | Mutate a worker, earning, entry count and status. |
| Missing optional test packages could hide transport coverage. | Require the fixture dependency and OpenSSH before the full suite. | Run from a fresh environment. |

## Operational limits

The transport fixture requires a reliable retained claim, immutable files and exact pins. A failed upload may need manual investigation. The event trail is application history in a writable local database. An approved file hash detects changes to the artifact against that database. Neither provides evidence against a privileged database rewrite. Demo approval reflects operator intent only. The program cannot validate a provider's source approval, eligibility, payroll result or reversal.

## Independent API contracts · 29 December 2026

File import alone did not demonstrate interoperability between systems with different endpoints. Add independently selectable readers and writers around the same approval and reconciliation rules. Only the local server can supply endpoint configuration or credentials. Browser requests select registered names. Operator review remains mandatory.

| Risk | Control and evidence |
| --- | --- |
| A correction for one payroll destination could corrupt another. | Keep crosswalks per tenant and route. Test that changes leave the other destination, other source and file drafts unchanged. |
| Changed employee or sign-off between import and write. | Re-read before a new write and compare normalized source records. Block delivery on change. |
| Receiver writes before its response is lost. | Require receiver idempotency, persist the batch and look up the receipt before retry. Reopen both databases and verify one write. |
| Two adapters could cancel each other's translation mistakes. | Inspect raw destination fields against independently specified expected allocations for all pairs. |
| A destination has an unrelated receipt endpoint or a distinct JSON vocabulary. | Register a receipt base and per-record aliases. The custom example uses two HTTP services and a 202 processing response before the final receipt. |
| Incomplete pagination or inexact conversions silently alter hours. | Reject repeated cursors, inconsistent counts, partial pages and unsupported fractional hundredths. |

These are local contract tests. No external identity, credential scope, vendor endpoint or commercial performance has been established.

## Specification-driven setup and unattended lab · 29 December 2026

Keep OpenAPI analysis offline. Generate a reviewed registry for existing adapters instead of executing code supplied by a specification. Use structural validation, exact matches and documented synonyms. Leave unresolved fields to the operator. Changes invalidate review. Download never starts a transfer.

- A root receipt path could silently default to the write base. Reject the empty base. A regression now requires this to fail.
- An earlier fixture runner ignored arbitrary CLI arguments, which could make the built-in results look like evidence about operator files. It now rejects all inputs and reports only the stage of a failure.
- The independent fixture checks bind expected rows and endpoints before test approval. Deliberately changed workers, crosswalks and sign-offs stop the run. This approval path has no access to arbitrary routes or uploaded files.
- The weekly job separates initial import from release. It cannot replace an open draft, decide approval or redirect a stored route. It checks the original receiver first when retrying. A local pause file blocks the next job.

## Payee checks and supervised practice · 30 December 2026

Keep payment references separate from earnings data. The trusted register is pinned to a workspace. Check one client record per worker before approval and require another review if instructions change before the first send. Retain fixed reason messages and record numbers. Never add bank data to the earnings file. Existing time-only workspaces do not gain an implicit payee list.

| Finding in development | Resolution and regression |
| --- | --- |
| An employee name or birth-date field could attract an identifier suggestion | Restrict the vocabulary and decline uncertain names. Review synthetic evaluation in MAPPING.md. |
| Payment controls loaded before their shared helpers | Attach after the application script and wait for document readiness. Browser tests fail on page errors. |
| An unreadable replacement or escaped binary file could leave a prior match usable | Clear the match in a separate transaction before reading the file. Test interruption, malformed files and a 260,000-byte NUL input. |
| Losing the register during the final source check still allowed a write attempt | Recheck the register before writing. Test zero receiver writes in this failure. Keep internal receipt and hold recording available if a send was already accepted. |
| The command and audit could report ready during a payee hold | Show the payee review state consistently and report time exceptions and reference issues separately. |
| A workflow import could replace an existing draft | Use a guarded import and reopen the original run for the same route and week. |
| Credentials can expire after a receiver has stored a batch | Refresh access for safe reads. Check the original receiver before retrying an uncertain write. Test one receiver effect with a 401 after storage. |
| A stopped worker could interrupt review | Keep the database and register outside the worker. Rotate the access link, restart with bounded delays and test that a held draft stays held. |

All examples are local and synthetic. This is a single-operator control demonstration. A separate operator identity, provider-specific sign-off verification, money calculations and real bank validation remain outside the verified scope. See [payment checks](PAYMENT_CHECKS.md) and [operations](OPERATIONS.md).

## Separate submission, approval and source sign-off · 30 December 2026

The original console let one operator prepare and approve. Add an opt-in [two-role exercise](REVIEW.md). Store the decision against the current version, pin the mode on restart and check permissions in the server. Keep a source's final approval separate from the local review. A successful import alone cannot authorize a later API write.

| Finding | Decision and regression |
| --- | --- |
| A synthetic report listed East for SG003 while the time feed listed West. All seven HTTP review tests stopped at import. | Correct the report. Keep the conflicting location as a negative case that creates no batch. Recheck coverage, period, revision and final status before a new API write. |
| A prior screen can stay open during an edit or competing decision. | Reject stale versions. Test an edited payee file, a cross-week mapping change, simultaneous decisions and a restored draft. |
| A correction after staging could be mistaken for clearance to send. | Require a new match, handoff and reviewer confirmation before the first send. Preserve the locked earnings file. |
| A phone screen needed two directions of scrolling to inspect entries. | Use compact entry cards and test viewport and row widths with touch input. |

The local launcher can see both credentials. Role labels in the audit do not establish personal identity. The practice service and default console still use one operator. Provider access, identity assurance and real bank verification remain open.

## Named accounts and release checks · 31 December 2026

Replace printed bearer links in the optional [named account mode](ACCOUNTS.md) with separate local sign-ins. Keep the existing modes available for their own workspaces. Bind account configuration to the tenant. Accept the acting account from the server session alone. Keep client payment references, passwords and tokens out of the audit.

| Observation | Decision and regression |
| --- | --- |
| Anyone who saw the two training links could use both roles. | Print one plain URL. Require distinct enrolled credentials. Block opening the same protected tenant under a weaker mode. Check actor attribution, forged identity fields and role boundaries. |
| Removing the account file stopped access with HTTP 400 but the previous payroll view stayed visible. | Revoke sessions and return HTTP 401 on the next authenticated request. Verify that restoring the file does not revive old sessions. |
| The operator may sign out during a slow source or receiver response. | Recheck access before a new write. After acceptance preserve evidence even if access ends. Test zero writes before release, one after retry and one effect after logout during receipt handling. |
| One worker can have multiple assignments in a week. | Require final coverage for each assignment. The regression holds a pending second location and a later revocation at the first location with unchanged total hours. |
| The browser fixture initially reused a variable name for a file download and setup failed. | Use separate names for the account register and downloaded audit. Exercise both desktop and mobile sign-in. |

This exercise has two fixed workspace-wide accounts. No external identity authority, bank verification or production provider was used. A local account name records the credential used. It cannot establish who was physically present.

## Recheck authorization after token renewal · 2 January 2027

A release could pass its final local checks, wait for a destination access token and then write after the preparer signed out. A synthetic test reproduced one undesired receiver batch. Run the source, sign-off, session, payee and locked-file checks after acquiring the destination token and before dispatch. The regression requires zero receiver writes during logout and exactly one after fresh sign-in and retry. Existing receipts still reconcile without another write. The final check cannot recall an in-flight request.

## Restrict reviewer authority by source assignment · 2 January 2027

A batch may span several sites and multiple entries for one person. Compare every original entry to the named reviewer's exact source, department and location. Check before handoff, when resolving a reviewer request, and before releasing a file. Preserve all rows on a hold. Hide uncovered runs and workspace-wide mapping data from a restricted reviewer. Keep existing unscoped training rosters compatible.

| Observation during verification | Decision and regression |
| --- | --- |
| A department and location were individually familiar while their combination was unauthorized. | Evaluate exact combinations across all pages. Missing combinations hold the batch even with matched payees or a corrected target mapping. |
| A department and location check alone let the same values through a different input channel. | Include the named time source in every permission. A file import needs an explicit file grant. Reject source overrides on submission. |
| A partial implementation filtered runs but returned the connector catalog to a limited account. | Withhold the catalog, global mappings and sample content. Verify both the API snapshot and direct run requests. |
| A held run still reported ready in its summary after payees matched. | Report a review hold in the API, audit and browser. Keep time validation results separate from reviewer authorization. |
| An assignment changed after staging. | Recheck the pinned roster. The local receiver sees zero writes until the exact original roster is restored and the preparer signs in again. A repeated request cannot duplicate the reconciled batch. |

See [the scoped practice walkthrough](ACCOUNTS.md#limit-review-to-specific-assignments) for the sample and remaining limits.
