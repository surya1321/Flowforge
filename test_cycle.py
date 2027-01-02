import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from api_lab import lab, count_batches
from connectors import Routes
from payroll import Bridge, Invalid, sample
from run_week import cycle


WEEK = '2027-01-03'


class Cycle(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root/'runtime/flow.sqlite3'
        self.provider = Path(str(self.db)+'.providers.sqlite3')

    def cli(self,*args):
        p = subprocess.run([sys.executable,str(Path(__file__).with_name('run_week.py').resolve()),
                            '--api-lab','TimeDesk','PayDesk',WEEK,*args],cwd=self.root,
                           capture_output=True,text=True,timeout=20)
        return p.returncode,json.loads(p.stdout)

    def test_job_requires_approval_and_explicit_release(self):
        code, first = self.cli('--release-approved')
        self.assertEqual((code,first['state']),(2,'ready'))
        self.assertEqual(self.cli('--release-approved'),(code,first))
        self.assertEqual(count_batches(self.provider),0)
        bridge = Bridge(self.db)
        bridge.change(first['run'],1,'approve')
        self.assertEqual(self.cli()[1]['state'],'approved')
        self.assertEqual(count_batches(self.provider),0)
        success, result = self.cli('--release-approved')
        self.assertEqual((success,result['state']),(0,'reconciled'))
        self.assertEqual(self.cli('--release-approved'),(success,result))
        self.assertEqual(count_batches(self.provider),1)

    def test_pause_precedes_creation(self):
        self.db.parent.mkdir()
        (self.db.parent/'PAUSE').touch()
        status, report = self.cli('--release-approved')
        self.assertEqual((status,report['state']),(1,'held'))
        self.assertFalse(self.db.exists())
        self.assertFalse(self.provider.exists())

    def test_existing_draft_not_replaced(self):
        bridge = Bridge(self.db)
        rid = bridge.ingest(sample())
        with lab(self.provider) as cfg:
            routes = Routes(cfg)
            for day in ('2026-12-27','2026-12-28'):
                with self.assertRaises(Invalid):
                    cycle(bridge,routes,'TimeDesk','PayDesk',day,release=True)
                with self.assertRaises(Invalid):
                    routes.pull(bridge,'TimeDesk','PayDesk',day,replace_open=False)
            self.assertEqual(bridge.view()['runs'][0]['id'],rid)
            self.assertEqual(bridge.view()['runs'][0]['state'],'blocked')
            self.assertEqual(bridge.view()['runs'][0]['version'],1)

    def test_route_switch_blocked_and_failed_receipt_resumable(self):
        bridge = Bridge(self.db)
        with lab(self.provider) as cfg:
            routes = Routes(cfg)
            args = (bridge,routes,'ShiftGrid','WageHub',WEEK)
            result = cycle(*args)
            bridge.change(result['run'],1,'approve')
            with self.assertRaises(Invalid):
                cycle(bridge,routes,'ShiftGrid','PayDesk',WEEK,release=True)
            with patch('connectors.receipt',side_effect=Invalid('Receipt unavailable')):
                with self.assertRaises(Invalid):
                    cycle(*args,release=True)
            self.assertEqual(count_batches(self.provider),1)
            self.assertEqual(cycle(*args,release=True)['state'],'reconciled')
            self.assertEqual(count_batches(self.provider),1)
