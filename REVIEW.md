# Practice a payroll handoff

Use this exercise to see what happens when a client sends the wrong payment reference or a time approval changes. The practice services and people are fictional. Keep all data synthetic.

For a sign-in screen and an audit that identifies accounts, use [named review](ACCOUNTS.md). The walkthrough below uses private links.

## Try both roles

Start in a private working directory with Python 3.12 on Linux.

```sh
python server.py --practice --dual-review --port 0
```

The terminal prints separate preparer and reviewer links. Open each in a different browser profile on this machine. Treat the links as passwords. Restarting the server replaces both links and retains the work. Use **Refresh** to see the other role's latest action.

1. As **Preparer**, import hours from UKG_demo to ADP_demo for the week ending 2027-01-10. Expect four entries and 25.50 hours. The source must report final sign-off for the week.
2. Choose **Try wrong account**. A payment hold prevents submission. Choose **Try corrected file**. Check the hours, codes and match result, then choose **Submit for review**.
3. As **Reviewer**, refresh and open **Awaiting review**. Review the employee mapping, work location, hours and payee check. Select **Check payee details** and **Return to preparer**. This clears the previous match.
4. As **Preparer**, refresh, open the returned batch, check the issue, try the corrected file again and resubmit. A stale decision on the previous version will fail.
5. As **Reviewer**, refresh, verify the current version against independent records and select **Approve payroll file**. This locks the export. Only the preparer can stage or send it.
6. As **Preparer**, refresh, choose **Stage in local outbox**, then **Send and verify**. Expect **reconciled** only when every returned field matches. Download the audit log to see who acted by role and when. Both roles can read the audit and receipt.

To test a late change before the first send, reopen the payee check after staging. The old match immediately stops authorizing release. Recheck the corrected file, resubmit, then use the reviewer link to **Reconfirm original payees**. The locked earnings file stays the same. Stop and escalate any real change to account ownership or an already transmitted file. The prototype cannot update trusted banking records, move money or recall payments.

## What the server enforces

- A single bearer credential determines the role. Missing, invalid or duplicate credentials fail with HTTP 401. A prohibited action fails with 403. The reviewer cannot edit, export the payroll file or send. The preparer cannot approve, return or reconfirm.
- Each decision applies to a version. Only one concurrent decision can succeed. Mapping changes invalidate submission on all affected drafts. Restoring a retired draft requires a new check and handoff.
- A return records one of four reasons covering hours, mapping, payees or source sign-off. A payee return explicitly requires a new match. For other reasons the preparer can verify and resubmit unchanged data. The reviewer remains responsible for deciding whether the issue is resolved.
- The review setting and trusted register are pinned to the workspace. The separate defaults are `runtime/practice-review.sqlite3` and `runtime/flow-review.sqlite3`. Outside practice mode supply `--payees` with a [trusted synthetic register](PAYMENT_CHECKS.md). Use a new workspace for this exercise. Never create a fresh database to work around a held delivery.
- API routes require a [separate final sign-off report](API.md#final-sign-off) in this mode. CSV and local SFTP rely on the file's own approval flags. The reviewer sees the import result. A fresh source check occurs before a new API write. No cross-system transaction can prevent all changes between the final read and write.

## Weekly command

```sh
python run_week.py --practice --dual-review UKG_demo ADP_demo 2027-01-10
python run_week.py --practice --dual-review --release-approved UKG_demo ADP_demo 2027-01-10
```

The command acts as preparer only. Use the console for payee verification, submission and the review decision. Exit 2 means unfinished, including returned work. Exit 1 means a check or operation failed. Exit 0 means reconciled. Inspect holds before retrying. If a receipt exists, the API path verifies it without rewriting the batch. If the source changed after approval, preserve the locked file and investigate. A new approved revision or reversal needs a separate correction process.

## Scope and verification

The launcher sees both links. This demonstrates distinct permissions only. A real release still requires independent authenticated people, secure credential distribution, controlled payee changes, protected audit storage and verified provider contracts. The default console and the supervised practice service retain their single-operator behavior.

Run `python -m unittest -v test_dual_http test_review_evidence` for the role and sign-off tests. After the [clean setup](README.md#verify-from-a-clean-checkout), `node review-browser.cjs` drives both roles with desktop keyboard and mobile touch input. The full suite includes these tests.
