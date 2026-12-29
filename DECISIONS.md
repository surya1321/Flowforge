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
