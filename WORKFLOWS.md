# Build a payroll workflow

A workflow is a reusable choice of one time source and one payroll destination. You can drag the two connectors onto the board. Validation, human approval and receipt matching always keep their order. The board cannot remove these checks, change an existing run's destination, schedule a job or move money.

## Try the payment check

1. Start a local training session with `python server.py --practice --port 0`. Open the private link printed in the terminal. Use invented test data only.
2. Open **Workflows**. Drag **UKG_demo** onto **Add source**, then **ADP_demo** onto **Add destination**. You can also tap a connector or focus its button with Tab and press Enter. These labels represent two fictional services using local test formats. They do not contact the named vendors.
3. Select **Save workflow**. This saves the pair on this browser and address. It does not import a batch, create an approval or reach a payroll API.
4. Choose an unused week ending date such as 10 January 2027. Select **Import for review**. The console reads the source, maps the fields and opens the draft in **Payroll runs**. Check the employee matches, the hours and any exceptions.
5. Select **Try wrong account**. Approval stays blocked. Open **Workflows** to see the payment hold. **Open run** takes you back to the same draft. For an actual discrepancy, stop and confirm the instructions through an independent, trusted channel. Never infer a correction from the supplied file.
6. For this exercise, select **Try corrected file**. Compare the results. Once all checks pass you can **Approve payroll file**, **Stage in local outbox**, then **Send and verify**. These are three separate choices. Read the receipt and download the audit log.
7. Return to **Workflows** to see the matched hours. To try another destination such as **Paycor_demo**, select it and choose a new, non-overlapping week.

## Saved workflows and recovery

- Browser storage contains route names and visible contract details for this workspace and mode. It does not contain a token, an approval, a selected week or employee records. **Forget** removes the preference only. A new port or browser uses separate storage. If storage is unavailable, you can still select connectors and import manually.
- Templates only load when the visible methods, paths, authentication types and receipt paths match. Confirm the registered endpoints and account independently. A template does not verify their identity. The server pins each run to its original route.
- Import submits just the selected names and week to the authenticated local `POST /api/plan` endpoint. An overlapping draft is protected. Resume it, or review it in **Payroll runs** before intentionally replacing an import. If a receipt is missing, inspect the original run before retrying. Refresh the workspace to see changes made in another session.
- **Connector builder** reviews contract mappings. **Workflows** uses already registered connectors. The plain file-only console has no API connectors. Use `--api-lab` for the four original sample combinations or `--connectors` for a reviewed, local synthetic registry. The training payment check is built into `--practice` and must be separately configured outside that mode.

## Regression checks

With the project test dependencies installed, run `CHROMIUM_PATH=/usr/bin/chromium node workflow-browser.cjs`, or set the path to your Chromium binary. The test launches temporary local servers and fresh browser contexts at 1366 and 375 pixels for both practice and API lab mode. It checks drag or touch selection, keyboard changes, template persistence, protection against conflicting drafts, approval, delivery, receipt, template removal and disabled browser storage. Practice runs also exercise the payment hold and corrected file.
