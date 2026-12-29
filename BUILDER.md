# From API descriptions to a reusable connection

Start the local console with `python server.py --api-lab --port 0`. Open the private printed link and select **Connector builder**. The parser reads local files. It cannot activate an endpoint, read a credential or approve an operator batch.

## Review the example

1. Click **Load example** or upload [source.openapi.json](examples/source.openapi.json) and [target.openapi.json](examples/target.openapi.json) under **Analyze files**. Only use synthetic specifications stripped of secrets and personal data.
2. Inspect the paths, ports, account labels, methods and credential variable names. Check all 18 row fields. Five use aliases. ClockNumber and WorkHours describe the time source. StaffID, Dept and result describe the payroll and receipt fields.
3. To exercise a hold, replace both instances of ClockNumber in a copy of the source specification with ExternalRef9. Reanalyze. Select ExternalRef9 for worker only after verifying its meaning. Click **Validate changes**.
4. Confirm review and download the JSON registry. Changing files or editing a selection clears the review. The bundled example produces the same object as [connectors.json](examples/connectors.json) in the default Orchard workspace. A registry is reusable configuration for existing adapters. It contains credential variable names and no secret values.
5. Before activating a registry, independently check endpoint ownership, the association between test credential and account, required fields, approval semantics, units, precision, cutoff and receipt meaning. A name match cannot establish business meaning. Test only on trusted synthetic loopback services.

### Command line

The command below inspects without opening any connection. Omit `--output` to print a report only. Output files are created exclusively. The command will never replace an existing file.

```sh
mkdir -p runtime
python spec_builder.py examples/source.openapi.json examples/target.openapi.json \
  --tenant Orchard --output runtime/review.json
```

The CLI exits 0 for a complete proposed registry, 1 when a field decision is missing, and 2 for invalid input or failed output. Use the browser to review or correct suggested names. After review, `python server.py --connectors runtime/review.json --port 0` uses separately provided local services and test environment variables. The example ports are illustrative. To run the two independent example services with ephemeral credentials, execute `python -m unittest -v test_design.Design.test_generated_registry_reaches_independent_endpoints_once`.

### Supported subset

This is a small contract inspector for the [four implemented wire protocols](API.md). It is not a general OpenAPI validator or an SDK generator.

- Supply one time document and one payroll document, UTF-8 OpenAPI 3.0 or 3.1 JSON, at most 500,000 bytes each. Retain only the selected operations. Each document needs one server URL of the form `http://127.0.0.1:PORT` and a short identifier as info.title. Use an unprivileged local port. Server overrides, external references and ambiguous method choices are rejected.
- Use inline object schemas or local references under components/schemas. All payload properties must be required. Simple primitive row fields and one array use the envelopes in API.md. Unsupported unions and composition are rejected. The nullable next cursor accepts a nullable string or a string/null type pair. Additional schema constraints, examples and descriptions are not evidence of runtime compatibility.
- Declare one bearer scheme or X-API-Key header. The write and receipt operations must share it. The write must declare Idempotency-Key and a reference acknowledgment. The receipt GET must end in /{batch} and describe 200 and 404. An API must actually guarantee the idempotency and absence semantics before use.
- The optional x-flowforge-account label defaults to Lab. The credential variable begins with FLOWFORGE_ followed by the uppercased title with a trailing Export or Import removed and punctuation converted to underscores. Source and destination must use distinct variables.
- Suggestions use normalized names and a small explicit alias list. There is no model inference. Unknown, ambiguous, repeated or type-incompatible bindings cannot produce a complete registry. Field mappings describe JSON properties. Employee identities and payroll codes use separate value mappings scoped to an API pair.

## Unattended tests

Run `python prove.py` or click **Run lab checks**. No arguments or user files are accepted. Each invocation creates temporary SQLite databases, four loopback test services and ephemeral credentials. It generates registries from fixture descriptions and compares them with the expected endpoints before any request. Each source is tried with each destination.

The runner checks the approved source lines, mapped employee, earning, department, site and hours against separately written expectations. Only a matching synthetic batch may exercise the test approval transition. The runner verifies the export, sends it, checks every receipt line and repeats the import. A successful case must leave exactly one receiver effect. A held case reports its stage and makes the command exit 1. Invalid CLI arguments return 2. Test data is discarded.

Four passes describe those four fixtures. This does not estimate the share of other APIs supported or the labor saved. Measure comparable setup, testing, approvals, exceptions and support effort before making that claim.

## Repeatable weekly processing

A scheduler can invoke a one-shot job for an explicitly named route and week. Use the same working directory, database, tenant, profile and connector settings on each invocation. The job never grants approval. The following exercise uses the built-in local services and a fresh test database. No scheduler is installed by these commands.

```sh
python run_week.py --db runtime/week.sqlite3 --api-lab TimeDesk PayDesk 2027-01-03
python server.py --db runtime/week.sqlite3 --api-lab --port 0
```

The first command imports the draft and returns 2 for operator review. In the console review the batch and click **Approve payroll file** if correct. Stop the console or open another terminal in the same directory. Run the following to stage and deliver the approved file. Repeat to check a pending receipt. A previously reconciled batch is returned without sending it again.

```sh
python run_week.py --db runtime/week.sqlite3 --api-lab TimeDesk PayDesk 2027-01-03 --release-approved
```

A configured fixture uses `--connectors PATH` in place of `--api-lab`. A release requires both the approved batch and the release flag. Changed source data or sign-off stops a new write. Existing open drafts are preserved. Resolve missing mappings, changed contracts or overlapping periods in the console. A pending receipt needs another check against the original receiver. Never reroute a held transfer.

| Exit | Meaning |
| --- | --- |
| 0 | The requested batch reconciled. |
| 1 | Held, unavailable or paused. Inspect the JSON reason and run history before retrying. |
| 2 | Review or release still needed. Invalid CLI syntax also returns 2 with a usage message. |

Creating `runtime/PAUSE` stops the next weekly job before opening its database. No automatic approval of uploaded data, public hosting, provider access, or production submission is enabled.
