# SFTP fixture · synthetic exports only

FlowForge can exchange bytes with a local test service over real SSH file transfer. The endpoint is fixed to 127.0.0.1. This exercise tests transport behavior. It provides no vendor access, live payroll acceptance or certification.

## Run the disposable endpoint tests

From this directory on Linux with Python 3.12 and the OpenSSH client installed, run the following in an isolated environment.

    python -m venv /tmp/flowforge-test
    . /tmp/flowforge-test/bin/activate
    python -m pip install -r requirements-test.txt
    command -v sftp
    python -m unittest -v test_transport

The suite starts temporary AsyncSSH listeners on random loopback ports and uses the OpenSSH client for actual transfers. The tests generate fresh server and client keys. The fixture checks the client public key and the client pins the host key. Temporary directories isolate each run. Check that the SFTP tests ran, since missing AsyncSSH or sftp causes a skip.

The fixture tests delivery and later receipt collection, remote conflicts, simultaneous delivery, interrupted uploads, removal after an ambiguous outcome, an untrusted server and unsafe filenames. Its receipt is an opaque test value. The application must validate the receipt format, batch identity and payroll totals separately.

## Contract

The caller uses `exchange(outgoing, name, config)` from `transport.py`. Pass approved CSV bytes, a unique stable filename ending in `.csv`, and a local fixture configuration with exactly these fields.

| Field | Value |
| --- | --- |
| user | Fixture username |
| port | Integer from 1024 to 65535 |
| key | Local file path to a disposable OpenSSH identity, mode 0600 |
| known_hosts | Local file containing the independently pinned host key for [127.0.0.1]:PORT |

Use separate private roots and keys for each tenant. Keep credentials and files outside version control. The endpoint needs readable directories `/outbox` and `/receipts`, write access to the outbox, exclusive directory creation and hard links. Never substitute real credentials or employee data.

1. Use a unique delivery name per tenant, batch and approved artifact. Reuse that same name and bytes on every retry.
2. If the export is absent, the sender checks for an orphan receipt, then creates an exclusive hidden claim directory at `/outbox/.NAME.claim`. The sender uploads into that directory and publishes via a hard link to `/outbox/NAME`. The receiver must watch only final files. Publication cannot overwrite an existing destination.
3. Each poll compares the remote export with the approved bytes. A match without a corresponding receipt raises `Pending`. Once the fixture atomically publishes `/receipts/NAME`, the function returns those bytes. A conflict raises `ValueError`. A missing file with an existing claim, a stale receipt, a timeout or a transport error requires review.
4. Retain final exports, receipts and hidden claims for the life of the demo. A failed upload may leave an incomplete claim. Do not clear a claim or mint another filename to force a retry. First inspect the receiver's processing state independently.

This guarantee depends on a trusted local server with retained claims and immutable final files. A receiver that deletes both the claim and export removes the duplicate guard. Production work needs separately authorized provider contracts, identity and key lifecycle controls, durable reconciliation on the receiving side, bounded storage and a documented retention policy.

## End-to-end exercise

Run `python -m unittest -v test_payroll.LocalExchange` with the test dependencies installed. This stages a batch, sends it to a disposable SSH server, holds an incorrect employee on a receipt, then verifies the corrected receipt without changing the remote export.

For a separately prepared **local test fixture only**, stage a batch in the console first. Use the same database, tenant and profile options on each call and replace 1 with the run number.

    python server.py --send 1 --config runtime/local-sftp.json

The JSON object must contain exactly the four fields in the contract above. The first transfer attempt binds the batch to the user, port and exact known-hosts file contents. Keep the original fixture and pins. A verified upload without a receipt exits 2. A corrected receipt can be collected by repeating the same command. A matched receipt exits 0. Other errors require investigation. Never clear a claim, change the endpoint or use a manual receipt to resolve an ambiguous delivery. Refresh the console to see the recorded status.
