# Reviewing field suggestions

The connector builder can suggest how to name a field when an exact match or a predefined alias is missing. The suggestions come from a small machine learning model trained locally on 39 invented field names. It needs no network, API key or extra package.

Mapping a field such as EmployeeIdentifier to the worker column says where to find a worker code. It does not establish who owns an account or whether a payment is right. Always check the source and destination guides, review the actual crosswalk separately and use independent evidence for payee verification.

## Try it in two minutes

1. Run `python server.py --api-lab --port 0` and open the private local URL in the terminal.
2. Choose **Connector builder** and **Try mapping suggestions**. Four fields in two synthetic schemas need decisions. Each dropdown starts blank. The model shows its closest training example.
3. Check the example names in the table below. Choose **Use** for each suggestion if it matches your reading, or select a field manually. The console cannot know whether similarly named fields have the same business meaning.
4. Choose **Validate changes**. Confirm review only after checking each binding and endpoint. Download the registry. This saves a practice configuration with fictitious local addresses. No endpoints are activated.
5. To exercise failure handling, assign the same source field to two columns and validate again. The download remains blocked. Fix the selections, validate and repeat review. Uploading another file or editing a mapping clears the previous review.

| Contract | Required column | Practice name |
| --- | --- | --- |
| Time source | worker | EmployeeIdentifier |
| Time source | day | WorkedDay |
| Payroll destination | cost_center | DepartmentNumber |
| Payroll destination | site | WorkSiteId |

The same suggestions appear on compatible uploaded OpenAPI documents. Follow the [contract guide](BUILDER.md) and use only synthetic, credential-free inputs. For the command line, an unresolved field may have a `suggestion` object containing `name` and `example`. Its `wire` value stays null. An unresolved design exits with code 1 and cannot generate a registry.

## How it works

The local classifier compares word features and three-character fragments. It standardizes a few equivalents, such as Number and Identifier, then gives rare features more weight using inverse document frequency. A nearest-neighbor lookup picks the most similar labelled name by cosine similarity. Six supported groups cover worker identifiers, time-entry identifiers, work dates, earning codes, departments and locations. Existing exact and alias rules run first.

The model withholds advice below 0.53 similarity or when the best competing group is within 0.12. These thresholds measure similarity. They do not estimate correctness. Unrecognized words, digits, conflicting aliases, more than one plausible field, incompatible types and fields already in use can also prevent a suggestion. The model cannot set an employee code, decide hours, grant sign-off, change a payment or approve a batch. It reads names only and never trains on uploads or corrections.

## Evaluation and incidents

Run `python test_mapping_model.py` to reproduce the evaluation and tests. The 30 manually labelled synthetic test names are separate from the 39 training names. The model returned 20 correct suggestions, declined 10 and made zero incorrect suggestions on this small set. Six names became identical to training examples after normalization. Among the 24 distinct feature vectors relative to training, the model suggested 14 correctly and declined the remaining 10. These results do not predict accuracy for a new vendor. Schema descriptions, field values and business definitions are outside the model.

Early development probes misclassified EmployeeName and EmployeeDOB as worker identifiers and confused SiteIdentifier with a worker. Requiring recognized words for each group and standardizing identifier terms resolved the observed cases. Regression tests also challenge mixed roles, unknown names, bank terms, approvals, hours, duplicates, wrong types and already assigned choices. The UI test caught a script ordering problem during integration. Keeping the common interface helpers available before attaching the payment controls prevents that startup error.

With the browser dependencies installed, run `CHROMIUM_PATH=/usr/bin/chromium node mapping-browser.cjs` on Linux. It checks the review journey at 1366 and 375 pixels, blocks outside requests, captures page errors, verifies the actual download and deliberately recreates an invalid duplicate selection.
