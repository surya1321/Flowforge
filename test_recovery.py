"""Regression checks for operational mistakes in the synthetic console."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from payroll import Bridge, Invalid, sample, read_source
from server import send
from test_payroll import staged
from transport import Pending


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Bridge(self.root / 'demo.db')

    def test_sftp_destination_lock_survives_restart(self):
        rid = staged(self.store)
        with self.assertRaises(ValueError):
            send(self.store, rid, {})
        self.assertEqual(self.store.view()['runs'][0]['channel'], 'local')
        pins = self.root / 'known_hosts'
        pins.write_text('fixture')
        config = dict(port=53210, user='test', key=pins, known_hosts=pins)
        with patch('server.exchange', side_effect=Pending('waiting')) as transfer:
            with self.assertRaises(Pending):
                send(self.store, rid, config)
            resumed = Bridge(self.store.db)
            for changes in ({'port':53211}, {'user':'another'}):
                with self.assertRaisesRegex(Invalid, 'destination changed'):
                    send(resumed, rid, {**config, **changes})
            pins.write_text('new pins')
            with self.assertRaisesRegex(Invalid, 'destination changed'):
                send(resumed, rid, config)
            self.assertEqual(transfer.call_count, 1)
        run = resumed.view()['runs'][0]
        self.assertIn('export verified', run['events'][-1]['text'])
        with self.assertRaisesRegex(Invalid, 'assigned receipt channel'):
            resumed.change(rid, run['version'], 'ack')

    def test_aliases_do_not_increase_size_limit(self):
        with self.assertRaisesRegex(Invalid, '500,000'):
            read_source('a'*500001, {'worker':'Badge'})

    def test_manual_hold_cannot_be_bypassed(self):
        rid = staged(self.store)
        with self.assertRaises(Invalid):
            self.store.change(rid, 4, 'reconcile', csv='invalid')
        for action in ('ack','sftp'):
            with self.assertRaisesRegex(Invalid, 'assigned receipt channel'):
                self.store.change(rid, 5, action, destination='a'*64)

    def test_ambiguous_aliases_or_missing_mappings_fail(self):
        from server import read_profile
        with self.assertRaises(Invalid):
            Bridge(self.store.db, 'bad', aliases={'worker':'hours'})
        profile = self.root/'profile.json'
        for raw in ['{}','{"aliases":{"worker":"Badge"}}','{"mapping":null}',
                    '{"mapping":{},"mapping":{}}']:
            profile.write_text(raw)
            with self.assertRaises(Invalid):
                read_profile(profile)

    def test_demo_protection_and_restore(self):
        a = self.store.ingest(sample().replace('NIGHT','Leave'))
        with self.assertRaises(Invalid):
            self.store.ingest(sample(),demo=True)
        b = self.store.ingest(sample())
        with self.assertRaises(Invalid):
            self.store.change(a,2,'restore',current=b,currentVersion=2)
        self.store.change(a,2,'restore',current=b,currentVersion=1)
        self.store.change(a,3,'approve')
        with self.assertRaises(Invalid):
            self.store.change(b,2,'restore',current=a,currentVersion=4)
        self.assertIn('Draft restored',self.store.download(a,'audit'))

    def test_correction_updates_only_open_drafts(self):
        earlier = staged(self.store)
        locked = self.store.download(earlier, 'export')
        drafts = [self.store.ingest(sample().replace('2026-12', month)) for month in ['2027-01','2027-02']]
        change = dict(group='codes', source='NIGHT', previous='SHIFT', target='DIFF')
        with self.assertRaises(Invalid):
            self.store.change(earlier, 4, 'correct', **change)
        with self.assertRaises(Invalid):
            self.store.change(drafts[0], 1, 'correct', **{**change, 'previous':'BASE'})
        self.store.change(drafts[0], 1, 'correct', **change)
        for rid in drafts:
            with self.assertRaises(Invalid):
                self.store.change(rid, 1, 'approve')
            self.store.change(rid, 2, 'approve')
            self.assertIn(',DIFF,', self.store.download(rid, 'export'))
        self.assertEqual(self.store.download(earlier, 'export'), locked)

    def test_custom_profile_prohibits_simulation(self):
        from payroll import DEFAULT
        custom = Bridge(self.store.db, 'Client', DEFAULT)
        rid = staged(custom)
        with self.assertRaises(Invalid):
            custom.change(rid, 4, 'ack')
        with self.assertRaises(Invalid):
            Bridge(self.store.db, 'Client')

    def test_diagnostics_identify_only_trusted_entries(self):
        from payroll import simulated_receipt
        rid = staged(self.store)
        receipt = simulated_receipt(self.store.download(rid, 'export'))
        for version, (bad, marker) in enumerate([
            (receipt.replace('T001','unknown-from-file'), 'Unknown entry'),
            (receipt.replace('E1002','E1001'), 'T002 .employee'),
            ('\n'.join(receipt.splitlines()[:-1]), 'Missing 1 entries starting with T012'),
        ], 4):
            with self.assertRaisesRegex(Invalid, marker):
                self.store.change(rid,version,'reconcile',csv=bad)
        self.assertNotIn('unknown-from-file', self.store.download(rid,'audit'))
