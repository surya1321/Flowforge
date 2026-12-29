# Reuse a client configuration

Use only invented identifiers. This example compiles two synthetic files into a local configuration. It does not connect to any provider or approve a transfer. An implementation engineer must verify the intended meanings of the headings, the units, the sign-off rules and every destination code. A valid mapping can still be the wrong business decision.

## Run an example

From the repository root on Linux with Python 3.12, first check the inputs without writing anything.

```sh
python onboard.py examples/synthetic-time.csv examples/synthetic-crosswalk.csv
```

Expect 4 valid entries, 23.00 hours, 0 blocked rows and 0 missing sources. The report shows which columns were recognized. It omits row values and employee identifiers. Review the two input files before creating the profile.

```sh
mkdir -p runtime
python onboard.py examples/synthetic-time.csv examples/synthetic-crosswalk.csv --output runtime/synthetic.json
python server.py --tenant Synthetic --profile runtime/synthetic.json
```

Open the private local URL printed by the server. Import `examples/synthetic-time.csv` using the CSV uploader. The built-in demo is a separate example with different codes. Check that entry T004 maps to E002, NIGHT, D102 and South for 6.25 hours before approving. Run the same server command on restart. Each subsequent week uses the same profile and any missing values added in the operator console. The database stores those additions separately. Keep the original configuration unchanged for this tenant.

## File contract

The time CSV requires one heading from each pair, in any order. Matching is case-sensitive. Unknown, duplicate or missing columns stop the check. For example, including both `Badge` and `worker` is ambiguous.

| Canonical | Accepted alternate |
| --- | --- |
| entry | EntryID |
| worker | Badge |
| day | WorkDate |
| code | PayCode |
| department | Dept |
| location | Site |
| hours | Quantity |
| approved | ManagerApproved |
| period | PeriodEnd |
| signed_off | PayrollSignedOff |

The crosswalk requires the three columns `group,source,target`. The allowed groups are `workers`, `codes`, `departments` and `locations`. Each pair of group and source must occur once. Worker targets must be unique. All IDs start with an ASCII letter or digit and use up to 40 letters, digits, underscores, dots or hyphens. Mapping values match exactly. No worker or earning code is inferred from similar text.

Both files use UTF-8 with an optional BOM and at most 2,000 data rows each. Time input is limited to 500,000 characters and the crosswalk to 1,000,000. Quantities are decimal hours. Use ISO dates and separate Y/N values for approval and sign-off. Check against the agreed client schema before reuse.

## Resolve a failed check

Try removing the `codes,Base,REG` line from a temporary copy of the crosswalk. Rerun the check with that copy. Two time rows will be blocked by one distinct missing source. Correct the crosswalk and rerun before publishing. Each row contributes at most once to the blocked count and may contribute to several issue counts.

| Exit | Meaning |
| --- | --- |
| 0 | All rows passed. A new profile was written only if an output path was given. |
| 1 | At least one row needs attention. The report gives counts by issue and distinct missing sources by group. No output was written. |
| 2 | Invalid file, malformed crosswalk, command error or output failure. Check the error message before retrying. |

Use an existing private directory on a local filesystem supporting hard links. The tool publishes a completed owner-only file and refuses to replace any path. Keep profiles in the ignored `runtime/` directory. Validate with `python -m unittest -v test_onboard` to exercise dry runs, invalid mappings, output protection and reuse across two synthetic pay weeks.
