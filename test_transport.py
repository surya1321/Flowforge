"""Exercise an isolated SFTP endpoint with only ephemeral keys and synthetic CSV."""
import asyncio
import shutil
import tempfile
import unittest
from pathlib import Path

from transport import Pending, exchange

try:
    import asyncssh
except ModuleNotFoundError as exc:
    if exc.name != "asyncssh":
        raise
    asyncssh = None


@unittest.skipUnless(asyncssh and shutil.which("sftp"), "Requires AsyncSSH and OpenSSH client")
class SFTPFixture(unittest.IsolatedAsyncioTestCase):
    """Use asyncio.to_thread for blocking clients so the listener keeps serving."""

    async def asyncSetUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        remote = root / "remote"
        self.outbox = remote / "outbox"
        self.receipts = remote / "receipts"
        self.outbox.mkdir(parents=True)
        self.receipts.mkdir()
        host = asyncssh.generate_private_key("ssh-ed25519")
        user = asyncssh.generate_private_key("ssh-ed25519")
        key_file = root / "client"
        key_file.touch(mode=0o600)
        user.write_private_key(key_file)

        class Fixture(asyncssh.SSHServer):
            def public_key_auth_supported(self):
                return True

            def validate_public_key(self, username, key):
                return username == "fixture" and key == user.convert_to_public()

        listener = await asyncssh.listen(
            "127.0.0.1", 0, server_factory=Fixture, server_host_keys=[host],
            sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=str(remote)))
        self.addAsyncCleanup(listener.wait_closed)
        self.addCleanup(listener.close)
        port = listener.get_port()
        known = root / "known_hosts"
        known.write_bytes(f"[127.0.0.1]:{port} ".encode() + host.export_public_key())
        self.config = dict(user="fixture", port=port, known_hosts=str(known), key=str(key_file))
        self.name = "demo-42.csv"
        self.payload = b"worker,hours\nW024,8.25\n"

    async def transfer(self):
        return await asyncio.to_thread(exchange, self.payload, self.name, self.config)


class TransferTest(SFTPFixture):
    async def test_delivery_and_recovery(self):
        with self.assertRaises(Pending):
            await self.transfer()
        target = self.outbox / self.name
        self.assertEqual(target.read_bytes(), self.payload)
        snapshot = target.stat()
        response = b"batch,status\ndemo-42,accepted\n"
        (self.receipts / self.name).write_bytes(response)
        self.assertEqual(await self.transfer(), response)
        self.assertEqual(target.stat().st_mtime_ns, snapshot.st_mtime_ns)
        original = self.payload
        self.payload += b"W005,2.00\n"
        with self.assertRaises(ValueError):
            await self.transfer()
        self.assertEqual(target.read_bytes(), original)

    async def test_missing_file_after_delivery_is_not_reposted(self):
        with self.assertRaises(Pending):
            await self.transfer()
        target = self.outbox / self.name
        target.rename(self.outbox / "archived")
        with self.assertRaises(OSError):
            await self.transfer()
        self.assertFalse(target.exists())

    async def test_untrusted_server_and_unsafe_name(self):
        Path(self.config["known_hosts"]).write_bytes(b"")
        with self.assertRaises(OSError):
            await self.transfer()
        self.name = "../other.csv"
        with self.assertRaises(ValueError):
            await self.transfer()
        self.assertFalse(list(self.outbox.iterdir()))

    async def test_stale_receipt_and_interrupted_upload_hold_delivery(self):
        stale = self.receipts / self.name
        stale.write_bytes(b"stale")
        with self.assertRaisesRegex(OSError, "Receipt present"):
            await self.transfer()
        self.assertFalse(list(self.outbox.iterdir()))
        stale.rename(self.receipts / "archived")
        claim = self.outbox / f".{self.name}.claim"
        claim.mkdir()
        (claim / "data").write_bytes(b"incomplete")
        with self.assertRaises(OSError):
            await self.transfer()
        self.assertFalse((self.outbox / self.name).exists())
        self.assertEqual((claim / "data").read_bytes(), b"incomplete")

    async def test_concurrent_delivery_never_replaces_the_winning_export(self):
        alternate = self.payload + b"W005,2.00\n"
        results = await asyncio.gather(
            self.transfer(), asyncio.to_thread(exchange, alternate, self.name, self.config),
            return_exceptions=True)
        # The other call may observe a conflicting file or fail to acquire the claim.
        self.assertEqual(sum(isinstance(r, Pending) for r in results), 1)
        self.assertTrue(all(isinstance(r, (ValueError, OSError)) for r in results))
        target = self.outbox / self.name
        self.assertEqual(target.read_bytes(), self.payload if isinstance(results[0], Pending) else alternate)
