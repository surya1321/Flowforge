"""OpenSSH batch transfer for a trusted local SFTP fixture, using synthetic data."""
import hashlib
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


class Pending(OSError):
    """The export bytes match the remote file, but there is no receipt yet."""


def settings(config):
    if not isinstance(config, dict) or set(config) != {"user", "port", "key", "known_hosts"}:
        raise ValueError("Expected SFTP fixture user, port, key and known_hosts")
    user, port = config["user"], config["port"]
    if not isinstance(user, str) or not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]{0,63}", user):
        raise ValueError("Invalid fixture user")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Expected an unprivileged local port")

    for field in ("key", "known_hosts"):
        if not isinstance(config[field], (str, Path)) or not Path(config[field]).is_file():
            raise ValueError("Expected regular files for local fixture credentials")
    key = Path(config["key"]).resolve(strict=True)
    pins = Path(config["known_hosts"]).read_bytes()
    if not key.stat().st_size or not pins.strip():
        raise OSError("Empty local credentials or missing pinned host key")
    return user, port, key, pins


def fingerprint(user, port, pins):
    return hashlib.sha256(f"{user}@127.0.0.1:{port}\n".encode() + pins).hexdigest()


def destination_id(config):
    user, port, _, pins = settings(config)
    return fingerprint(user, port, pins)


def exchange(outgoing: bytes, name: str, config: dict, *, destination=None) -> bytes:
    """Publish once per stable filename. Always verify the file before accepting a receipt."""
    if not isinstance(outgoing, bytes) or not outgoing:
        raise ValueError("Empty or invalid export")
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}\.csv", name):
        raise ValueError("Expected a simple CSV filename")
    user, port, key, pins = settings(config)
    if destination is not None and fingerprint(user, port, pins) != destination:
        raise ValueError("SFTP destination changed. Verify the original endpoint.")

    with TemporaryDirectory(prefix="handoff-") as scratch:
        folder = Path(scratch)
        # Only fixed relative filenames reach OpenSSH's option parser.
        (folder / "key").symlink_to(key)
        # Use the exact host-key snapshot covered by the destination fingerprint.
        (folder / "known_hosts").write_bytes(pins)
        command = [
            "sftp", "-q", "-F", "/dev/null", "-b", "-", "-P", str(port),
            "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oUpdateHostKeys=no",
            "-oUserKnownHostsFile=known_hosts", "-oGlobalKnownHostsFile=/dev/null",
            "-oIdentitiesOnly=yes", "-oIdentityAgent=none", "-oConnectTimeout=5",
            "-i", "key", f"{user}@127.0.0.1",
        ]

        def batch(lines):
            try:
                result = subprocess.run(command, cwd=folder, input=lines + "\n", text=True,
                                        capture_output=True, timeout=15, check=True)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
                raise OSError("SFTP unavailable or transfer unconfirmed. Reconcile before retry.") from exc
            return {Path(line.strip()).name for line in result.stdout.splitlines()}

        remote = f"/outbox/{name}"
        claim = f"/outbox/.{name}.claim"
        if name not in batch("@ls -1 /outbox"):
            if name in batch("@ls -1 /receipts"):
                raise OSError("Receipt present without export. Inspect the remote archive.")
            (folder / "export").write_bytes(outgoing)
            # A retained, exclusively-created directory prevents a second upload
            # even if a consumer moves the file after a lost acknowledgment.
            # The final link operation fails instead of replacing a concurrent file.
            batch(f"mkdir {claim}\nput export {claim}/data\nln {claim}/data {remote}")
        batch(f"get {remote} check")
        if (folder / "check").read_bytes() != outgoing:
            raise ValueError("Remote export differs from the approved bytes")
        if name not in batch("@ls -1 /receipts"):
            raise Pending("Export verified. Awaiting receipt.")
        batch(f"get /receipts/{name} receipt")
        return (folder / "receipt").read_bytes()
