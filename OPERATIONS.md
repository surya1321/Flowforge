# Running the private practice service

This is a Linux training service for one operator. It listens on the same computer only. No scheduler sends files and the service makes no real payroll connection. It does not provide a public website or guaranteed uptime.

For interactive sign-in, follow the [account setup and recovery guide](ACCOUNTS.md). For a local exercise with two role links, run the [separate review console](REVIEW.md) directly. The supervisor below starts the default single-operator workspace. It does not distribute credentials to separate people.

## Start, check and stop

Enter the project root with Python 3.12 available. Use an owner-only project directory. Do not use real banking data or provider keys.

```sh
python practice_service.py
```

1. Open the address in `runtime/practice.url` in a browser on the same computer. Treat it like a password. Do not put it in tickets or screen recordings. It changes after restart. A fixed default port of 7643 lets this browser keep its saved workflow preferences. Use `--port 0` to choose a temporary port.
2. Run `curl --fail http://127.0.0.1:7643/healthz` from the local machine. A true result checks the local review database and trusted list. It does not probe external providers or prove delivery.
3. Ctrl+C stops the foreground supervisor. Creating `runtime/PAUSE` prevents new console operations and stops the supervisor. It cannot undo an in-flight transfer. Inspect the last receipt before resuming. Restart manually when the pause is intentionally cleared.
4. A failed worker restarts after one, two and four seconds. Four failures within a minute stop the supervisor. Check permissions, port use, storage, the trusted register and the last receipt. A second supervisor cannot run in the same working directory.
5. Keep the local files private. While stopped, back up the entire runtime directory and the original register together in protected storage. Exclude URL and lock files. Restore both SQLite databases together to an isolated test directory, check their integrity and compare the last receipt before resuming. Restoring a stale database can replay an old batch. Never retry based only on a missing local record.

## Optional user service

The example [systemd unit](deploy/flowforge-practice.service) expects this checkout at `~/FlowForge`, a Linux user service manager and a compatible python3 on the service path. Review it before enabling in a local test environment. No system privileges are required.

```sh
mkdir -p ~/.config/systemd/user
cp deploy/flowforge-practice.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now flowforge-practice.service
systemctl --user status flowforge-practice.service
```

Stop and disable with `systemctl --user disable --now flowforge-practice.service`. A user service may stop at logout. A sleeping or stopped host cannot run it. The template was syntax checked. The worker crash and restart drill is automated separately in test_service.py.

## What must be verified before live use

| Area | Evidence still required |
| --- | --- |
| ADP Workforce Now | [API Central](https://www.adp.com/what-we-offer/integrations/api-central) describes permissions, OAuth and mutual TLS. Verify the contracted edition, test account, certificate handling, Payroll Input write scope and receipt semantics. |
| UKG Pro WFM | [Authentication](https://developer.ukg.com/wfm/reference/authentication) and [timecard indicators](https://communityfiles.ukg.com/support/KOL/OnlineHelp-WorkforceDimensions/en-us/Content/Timekeeping/TimecardIndicators.htm) are product specific. Obtain authorized access, pay code definitions and authoritative final sign-off coverage. |
| Paycor | Confirm test access, company and employee IDs, the grant, available import operations and receipt contract through the [developer portal](https://developers.paycor.com/). |
| Credentials | Keep live secrets out of the console and repository. Implement separate authorized adapters with verified hosts, TLS, account and scope checks and managed secret rotation. Local OAuth only renews its own access tokens. |
| Payment changes | Require verified identity, controlled master data, independent callback, bank validation, amount validation, two-person release, incident escalation and tested recall procedures. |
| Hosting | Verify tenant separation, sign-in, separate roles, data retention, encryption, backups and restore, audit integrity, rate limits, alerting, monitoring, load tests and recovery objectives in an approved environment. |

Practice routes use different local contracts for ShiftGrid, PayDesk and WageHub. They are labelled UKG_demo, ADP_demo and Paycor_demo to illustrate workflow roles. Changing names, URLs or keys cannot convert them into certified connections. Real-system testing and operational approval remain release blockers.
