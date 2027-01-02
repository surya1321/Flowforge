# Practice a payroll handoff with separate sign-ins

Use this mode to demonstrate who prepared a batch, who approved it and who released it. Each person signs in with a separate local account. The server prints a plain loopback address. The sign-in screen contains no payroll data.

**Training only.** Use fictional usernames, synthetic data and unique test passphrases. Keep the host, files, browser profiles and downloads private. Never enter a real employee ID, vendor password or bank detail.

## Start a fresh local workspace

On Linux with Python 3.12 run the following in a private checkout. Each participant should take a separate turn in a private terminal. The account command prompts twice without printing the passphrase. Use 15 to 128 printable characters. Do not pass the secret on the command line.

```sh
python accounts.py runtime/review.json.local preparer casey
python accounts.py runtime/review.json.local reviewer robin
python server.py --practice --accounts runtime/review.json.local --port 0
```

For practice use the built-in Orchard workspace. Outside practice, give both enrollment commands and the server the same `--tenant`. Supply a trusted synthetic register with `--payees` for a new file, API lab or configured API workspace. Every named workspace enforces separate review. Custom API sources must implement the [final sign-off contract](API.md#final-sign-off).

The default databases are `runtime/practice-accounts.sqlite3` and `runtime/flow-accounts.sqlite3`. A named workspace pins the full roster, register and initial configuration. Starting a link-only console or the weekly command on the same tenant and database cannot authorize access. Changing settings without specifying the same database may select a different workspace.

## Demonstrate the controls

Use two private browser profiles on the same computer. Open the same local URL in each and sign in separately.

1. **Casey prepares the batch.** Import UKG_demo to ADP_demo for the week ending 2027-01-10. Verify four entries and 25.50 hours. Select **Try wrong account**. The payment hold prevents submission. Choose **Try corrected file**, inspect the result and select **Submit for review**.
2. **Robin checks the correction.** Refresh and check the worker mappings, hours, source report and payment status against independent records. Select **Check payee details** and **Return to preparer**. The match is cleared. Casey must recheck and resubmit.
3. **Robin approves the latest version.** Refresh, verify again and choose **Approve payroll file**. Casey cannot approve. Robin cannot edit, export the payroll file or send it.
4. **Casey releases once.** Refresh, select **Stage in local outbox** and **Send and verify**. Expect **reconciled** only after a line-by-line match. Download **Audit log**. Submission and delivery identify the preparer. Approval identifies the reviewer.
5. **Sign out** in both profiles. A new sign-in replaces the earlier session for that account. Refresh an old tab to confirm access has ended. Restarting the service preserves the batch and requires fresh sign-in.

## Sessions and failure handling

| Situation | Behavior and response |
| --- | --- |
| Five unsuccessful credentials within one minute | The running console throttles new sign-ins for both roles until the oldest counted failure expires. Verify the account, then retry after a minute. |
| Session reaches 15 minutes | Both browser and server enforce expiry. Log in again and refresh the batch before deciding. Tokens stay in memory. Reload discards the browser session. |
| Logout could not reach the server | The browser clears its view. A successful new sign-in for that role invalidates the old token. Stop the server to invalidate all sessions. |
| Missing, changed or insecure account file | A detected change revokes sessions and holds access. Restore only the exact verified original with owner-only permissions. Reauthenticate. Investigate unexpected changes before continuing. |
| Sign-out while the API is checking source approval | A new write requires an active preparer session at the last local release check. If the destination already accepted the batch, keep the receipt or hold. Sign-out cannot recall a transfer. Inspect the original receiver before retrying. |
| Lost passphrase or roster | Stop the exercise. Restore a verified matching backup if available. There is no account reset, migration or recovery bypass. Never create another workspace to resend a held batch. |

## Design and limits

The file holds a salted PBKDF2-HMAC-SHA256 verifier per role using 600,000 iterations. Enrollment refuses a duplicate role, case-insensitive duplicate username or the same passphrase for both roles. It uses an owner-only file and atomic replacement. Keep it inside the ignored runtime directory. Protect backups together with the corresponding database, receiver records and trusted register. Tokens expire at a fixed time and restart clears them. The server derives the role and audit actor from the session. Approval requires the submitted version from the configured preparer. The service records decisions in SQLite.

Authority in this exercise covers one whole workspace. Physical control of both accounts or the host can defeat separation. The console cannot prove two independent people acted. A real deployment needs identity verification, managed provisioning and revocation, MFA, password screening, assignment-level permissions, protected audit and monitoring, encrypted transport, independent bank verification and approved provider contracts. No compliance certification is claimed.

Named mode supports interactive file review and API staging. The weekly command, local SFTP send command and supervisor do not authenticate named users. Use separate synthetic workspaces for their [existing exercises](REVIEW.md). Never use a training mode to bypass independent approval.

## Verify

Run `python -m unittest -v test_accounts test_accounts_http test_review_evidence` and, after the [clean setup](README.md#verify-from-a-clean-checkout), `node accounts-browser.cjs`. The full suite includes all four test files. Browser tests use synthetic credentials, separate Chromium contexts, keyboard input at 1366 px and touch emulation at 375 px.
