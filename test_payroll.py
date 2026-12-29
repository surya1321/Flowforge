import asyncio
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from payroll import (Bridge, Invalid, sample, simulated_receipt, SOURCE, render,
                     read_source, DEFAULT)
from server import serve, send
from test_transport import SFTPFixture
from transport import Pending


def staged(store):
    rid = store.ingest(sample())
    store.change(rid, 1, 'map', group='codes', source='NIGHT', target='SHIFT')
    store.change(rid, 2, 'approve')
    store.change(rid, 3, 'deliver')
    return rid


class LocalExchange(SFTPFixture):
    async def test_actual_batch_and_lost_receipt(self):
        store = Bridge(self.outbox.parent.parent / 'test.db')
        rid = staged(store)
        with self.assertRaises(Pending):
            await asyncio.to_thread(send, store, rid, self.config)
        approved = store.download(rid, 'export')
        target = next(self.outbox.glob('*.csv'))
        self.assertEqual(target.read_bytes(), approved.encode())
        stamp = target.stat().st_mtime_ns
        receipt = simulated_receipt(approved)
        for action in ('ack','reconcile'):
            with self.assertRaises(Invalid):
                store.change(rid, store.view()['runs'][0]['version'], action, csv=receipt)
        pending = self.receipts / target.name
        pending.write_bytes(receipt.replace('E1001','E1002').encode())
        with self.assertRaises(Invalid):
            await asyncio.to_thread(send, store, rid, self.config)
        pending.write_bytes(receipt.encode())
        await asyncio.to_thread(send, store, rid, self.config)
        self.assertEqual(target.stat().st_mtime_ns, stamp)
        self.assertEqual(store.view()['runs'][0]['state'], 'reconciled')
        self.assertIn('SFTP receipt matched', store.download(rid, 'audit'))


class Payroll(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/'test.sqlite3'
        self.store = Bridge(self.db)

    def test_expected_output_and_replay(self):
        rid = staged(self.store)
        raw = self.store.download(rid, 'outbox')
        self.assertIn(',T010,E1002,2026-12-23,OT,D10,WH2,2.50',raw)
        self.assertIn(',T012,E1004,2026-12-23,SHIFT,D30,WH2,7.25',raw)
        lines = sample().splitlines()
        replay = '\n'.join(lines[:1]+lines[:0:-1])
        for _ in range(100):
            self.assertEqual(self.store.ingest(replay),rid)
        store = Bridge(self.db)
        store.change(rid,4,'ack')
        self.assertEqual(len(store.view()['runs']),1)
        self.assertEqual(store.view()['runs'][0]['hours'],'89.75')
        with self.assertRaises(Invalid):
            store.change(rid,5,'deliver')

    def test_mapping_reuse_and_isolation(self):
        rid = staged(self.store)
        other = Bridge(self.db, 'Other')
        self.assertFalse(other.view()['runs'])
        self.assertNotIn('NIGHT',other.view()['mapping']['codes'])
        with self.assertRaises(Invalid):
            other.download(rid,'export')
        next_week = sample().replace('2026-12','2027-02')
        self.store.ingest(next_week)
        self.assertEqual(self.store.view()['runs'][0]['state'],'ready')

    def test_signoff_and_approval(self):
        for text in [sample().replace(',Y,',',N,'), sample().replace('27,Y','27,N'),
                     sample().replace('T001','T002'),sample().replace('-21,','-12,'),
                     sample().replace('W002','W001').replace('8.00','17.00')]:
            rid = self.store.ingest(text.replace('NIGHT','Leave'))
            with self.assertRaises(Invalid):
                self.store.change(rid,1,'approve')

    def test_validation_before_persistence(self):
        for bad in ('NaN','1e1','0','-8','1.224','24.01'):
            with self.assertRaises(Invalid):
                self.store.ingest(sample().replace('8.00',bad))
        for bad in [sample().replace('T001','=1+2'),sample().replace('day','hours'),
                    sample().replace('-27,','-28,',1),sample().replace('W001','@SUM')]:
            with self.assertRaises(Invalid):
                self.store.ingest(bad)
        self.assertEqual(self.store.view()['runs'],[])

    def test_stale_approval_and_identity_collision(self):
        rid = self.store.ingest(sample().replace('W003','W999'))
        with self.assertRaises(Invalid):
            self.store.change(rid,1,'map',group='workers',source='W999',target='E1001')
        self.store.ingest(sample().replace('NIGHT','Regular'))
        with self.assertRaises(Invalid):
            self.store.change(rid,2,'approve')
        with self.assertRaises(Invalid):
            self.store.ingest(sample().replace('W003','W999'))

    def test_overlap_and_racing_approvals(self):
        ready = sample().replace('NIGHT','Regular')
        ready = ready.replace('-21,','-22,')
        first = self.store.ingest(ready)
        second = self.store.ingest(ready.replace('-27,','-28,'))
        def approve(rid):
            try:
                self.store.change(rid,1,'approve')
                return 1
            except Invalid:
                return 0
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(approve,[first,second,first,second])),1)
        self.assertCountEqual([r['state'] for r in self.store.view()['runs']], ['approved','blocked'])
        with self.assertRaises(Invalid):
            self.store.ingest(ready.replace('-27,','-26,'))

    def test_receipt_not_just_totals(self):
        rid = staged(self.store)
        original = simulated_receipt(self.store.download(rid,'outbox'))
        for version, bad in enumerate([original.replace('E1001','E1003'),
                                       original.replace('accepted','rejected',1),
                                       original+original.splitlines()[-1],
                                       original.replace('SHIFT','REG')],4):
            with self.assertRaises(Invalid):
                self.store.change(rid,version,'reconcile',csv=bad)
        self.assertEqual(self.store.view()['runs'][0]['state'],'delivered')
        self.store.change(rid,8,'reconcile',csv=original)
        self.assertIn('Manual receipt',self.store.download(rid,'audit'))

    def test_aliases(self):
        aliases = {'hours':'Quantity','worker':'Badge'}
        store = Bridge(self.db,'Alt',aliases=aliases)
        store.ingest(store.view()['sample'])
        self.assertEqual(store.view()['runs'][0]['hours'],'89.75')

    def test_maximum_export_can_be_acknowledged(self):
        mapping = {k:{key:'A'*36+str(i) for i,key in enumerate(v)} for k,v in DEFAULT.items()}
        store = Bridge(self.db,'LongNames',mapping)
        rows = [SOURCE]+[['X'*36+str(i),'W001','2026-12-21','Regular','Cold','East','0.01','Y','2026-12-27','Y']
                         for i in range(2000)]
        rid = store.ingest(render(rows))
        store.change(rid,1,'approve')
        self.assertGreater(len(store.download(rid,'export')),500000)
        store.change(rid,2,'deliver')
        store.change(rid,3,'reconcile',csv=simulated_receipt(store.download(rid,'export')))

    def test_web_access(self):
        http = serve(self.store)
        Thread(target=http.serve_forever,args=(0.03,),daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        def call(headers):
            conn = HTTPConnection('127.0.0.1',http.server_port,timeout=3)
            try:
                conn.request('GET','/api',headers=headers)
                return conn.getresponse().status
            finally:
                conn.close()
        auth = {'Authorization':'Bearer '+http.token}
        self.assertEqual(call({}),401)
        self.assertEqual(call(dict(auth,Origin='https://example.org')),403)
        self.assertEqual(call(dict(auth,Host='example.org')),403)
        self.assertEqual(call(auth),200)
