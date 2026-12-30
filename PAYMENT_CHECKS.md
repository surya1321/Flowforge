# What happens when a client sends wrong payment details?

**Stop the batch.** An account that looks valid may still belong to someone else. Compare the client's file with a separately maintained list, call a known contact using a number already on record, and get corrected instructions. Never use contact details from the change request itself.

FlowForge demonstrates this control for payroll recipients. It compares invented references. It cannot verify bank ownership, authorize a bank change, calculate the amount due, recall an export, or move money. A wrong trusted list can produce a wrong match.

## Try an incorrect account

Start with Python 3.12 on Linux in a fresh copy of the project.

```sh
python server.py --practice --port 0
```

1. Open the private URL from the terminal. Select **Workflows**. Drag UKG_demo to the source and ADP_demo to the destination, or tap them. The names illustrate roles using fictional local services. They do not use vendor APIs.
2. Choose 10 January 2027 and select **Import for review**. Four synthetic entries total 25.50 hours. Human approval is unavailable until the client references match.
3. Select **Try wrong account**. Record 2 carries the wrong account reference. The batch stays on hold. Download **Audit log** to see a reason without exposing the submitted reference.
4. Select **Try corrected file** to simulate receiving a correction from a verified contact. Inspect the four employees, pay codes, sign-off, locations, total and pay period.
5. Select **Approve payroll file** and **Stage in local outbox**. To practice a last-minute change before sending, select **Pause for changed instructions**, test the error and correction again, and choose **Reconfirm original payees**. The original approved time file remains locked.
6. Choose **Send and verify**. Check the receipt line by line and download the final Markdown audit. A repeated import of the same batch retains the original result. Use a different week for Paycor_demo.
7. Once a send was attempted, stop further release if there is doubt. Verify the destination receipt and contact the responsible operator. A hold cannot retract a downloaded file, interrupt an in-flight request or reverse a completed payment. The lab has no automatic recall.

The training buttons exercise fixed examples only. They are absent from a separate register setup. Do not use a sample correction as evidence of consent.

## Check a separate synthetic client file

Create a new test workspace. Supply a trusted JSON register at startup, independently of the client file. Keep private copies outside Git. Use only test references.

```sh
python server.py --api-lab --payees examples/practice-payees.json --db runtime/payment-test.sqlite3 --port 0
```

Import ShiftGrid to PayDesk for 10 January 2027. Save the following content to a local CSV and use **Check client CSV**. Deliberately change ACCT-005 to ACCT-999 for the negative test. Then restore the original file and repeat. Do not upload real bank numbers, names or payment documents.

```csv
tenant,period,worker,employee,beneficiary,bank_ref,account_ref,currency
Orchard,2027-01-10,W005,E1005,PAY-005,BANK-005,ACCT-005,USD
Orchard,2027-01-10,W006,E1006,PAY-006,BANK-006,ACCT-006,USD
Orchard,2027-01-10,W007,E1007,PAY-007,BANK-007,ACCT-007,USD
Orchard,2027-01-10,W008,E1008,PAY-008,BANK-008,ACCT-008,USD
```

- Use UTF-8, up to 500,000 bytes in the console and 2,000 rows. Include one row per distinct worker. Extra, duplicate, missing, wrong-period and wrong-workspace entries stop the check. The register requires unique employee, beneficiary and account references. Shared accounts need independent handling.
- Compare each employee with both the payroll mapping and the register. Compare beneficiary, bank reference, account reference and currency exactly. The three-letter currency comparison does not validate an exchange rate or amount. A real identity, payment amount and entitlement check needs separate evidence.
- Store the register fingerprint in the workspace. A changed or missing register prevents new release. Existing unprotected databases retain their behavior. Use a new protected database instead of trying to switch the guard on or off in an existing one. The time-only examples without `--practice` or `--payees` do not check payees.
- Record fixed reasons, record numbers and issue counts. Up to 20 problem records are shown and the event summary includes the first three. Submitted client rows stay out of SQLite, the export and the audit. The separate time file and local trusted JSON remain sensitive.
- The browser begins a new review before reading a replacement. If the app cannot confirm that request, stop and reload. Authenticated API clients must call `POST /api/begin_payees` with id and version, then `POST /api/verify_payees` with the returned version, id and csv. The API rejects stale versions. A held or interrupted check blocks approval. Mapping changes and draft restoration also invalidate the match.
- An already locked batch needs explicit reconfirmation after a replacement. Only the original references are acceptable. A legitimate permanent change requires an independently governed register change outside this pilot. In a real implementation the preparer and approver must have distinct identities.
- `run_week.py` accepts the same practice or payee settings. It exposes payment hold or payee review in state and separates payee_issues from time exceptions. It never grants approval or reconfirmation. A second invocation with `--release-approved` may send an approved synthetic batch.

## Verification

Run `python -m unittest -v test_payees test_service` and the full suite in [README](README.md). Test interruptions before and after receiver acceptance. A previously accepted write must be reconciled against the original receiver, even when the register becomes unavailable. Never reroute a held batch to another endpoint.
