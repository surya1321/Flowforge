"""Reproduce sign-off and approval boundary cases against synthetic services."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from api_lab import count_batches, lab, shifts, signoff_report
from connectors import Routes
from payees import EXAMPLE, exercise
from payroll import Bridge, Invalid, sample
from practice import practice_routes

PAIR = ('UKG_demo','ADP_demo','2027-01-10')


class ReviewEvidence(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.root/'review.db'
        self.ledger = Path(str(self.db)+'.practice.sqlite3')
        self.preparer = Bridge(self.db,payees=EXAMPLE,dual_review=True)
        self.reviewer = self.preparer.reviewer()
        self.routes = self.enterContext(practice_routes(self.preparer))

    def current(self):
        return self.preparer.view()['runs'][0]

    def change(self, who, action, **fields):
        run = self.current()
        who.change(run['id'],run['version'],action,**fields)

    def submit(self):
        self.change(self.preparer,'verify_payees',csv=exercise(self.current(),'Orchard'))
        self.change(self.preparer,'submit_review')

    def staged(self):
        self.routes.pull(self.preparer,*PAIR)
        self.submit()
        self.change(self.reviewer,'approve')
        self.change(self.preparer,'deliver')
        return self.current()

    def test_pending_partial_wrong_assignment_and_wrong_week_stop_import(self):
        for problem in ('preparation','pending','revoked','partial','duplicate','location','period','revision'):
            report = signoff_report('shifts','period='+PAIR[-1])
            rows = report['entries']
            if problem == 'partial':
                rows.pop()
            elif problem == 'duplicate':
                rows[1] = rows[0]
            elif problem == 'location':
                rows[2]['location'] = 'East'  # time source has West
            elif problem == 'period':
                report['start'] = '2027-01-03'
            elif problem == 'revision':
                report['revision'] = None
            else:
                rows[0]['status'] = problem
            with self.subTest(problem=problem), patch('api_lab.signoff_report',return_value=report):
                with self.assertRaises(Invalid):
                    self.routes.pull(self.preparer,*PAIR)
                self.assertEqual(self.preparer.view()['runs'],[])
                self.assertEqual(count_batches(self.ledger),0)

    def test_one_worker_two_locations_requires_final_approval_at_both(self):
        time = shifts({'weekEnding':PAIR[-1]})
        report = signoff_report('shifts','period='+PAIR[-1])
        # The same worker covers Fresh in West and Cold in East on different days.
        time['results'][1]['badge'] = 'W005'
        report['entries'][1]['worker'] = 'W005'
        with patch('api_lab.shifts',return_value=time), patch('api_lab.signoff_report',return_value=report):
            report['entries'][1]['status'] = 'pending'
            with self.assertRaisesRegex(Invalid,'not final'):
                self.routes.pull(self.preparer,*PAIR)
            self.assertFalse(self.preparer.view()['runs'])
            report['entries'][1]['status'] = 'final'
            run = self.staged()
            self.assertEqual(run['hours'],'25.50')
            report['entries'][0]['status'] = 'revoked'
            with self.assertRaisesRegex(Invalid,'not final'):
                self.routes.sync(self.preparer,run['id'],run['version'])
            self.assertEqual(count_batches(self.ledger),0)

    def test_revocation_and_new_final_revision_hold_an_approved_batch(self):
        original = self.staged()
        for change in ('revoked','revised'):
            report = signoff_report('shifts','period='+PAIR[-1])
            if change == 'revoked':
                report['entries'][2]['status']='revoked'
            else:
                report['revision']='r2'
            with patch('api_lab.signoff_report',return_value=report):
                with self.assertRaisesRegex(Invalid,'sign-off'):
                    self.routes.sync(self.preparer,original['id'],self.current()['version'])
            self.assertEqual(count_batches(self.ledger),0)
            self.assertIn('API held',self.current()['events'][-1]['text'])
        self.assertIn('Final source sign-off',self.reviewer.download(original['id'],'audit'))

    def test_reordered_evidence_then_pending_receipt_does_not_resend(self):
        run = self.staged()
        report = signoff_report('shifts','period='+PAIR[-1])
        report['entries'].reverse()
        with patch('api_lab.signoff_report',return_value=report), patch(
                'connectors.receipt',side_effect=Invalid('Receipt unavailable')):
            with self.assertRaisesRegex(Invalid,'Receipt unavailable'):
                self.routes.sync(self.preparer,run['id'],run['version'])
        self.assertEqual(count_batches(self.ledger),1)
        # The original receiver already has the data. Only reconcile it.
        with patch('api_lab.signoff_report',return_value={}) as source:
            self.routes.sync(self.preparer,run['id'],self.current()['version'])
            source.assert_not_called()
        self.assertEqual(self.current()['state'],'reconciled')
        self.assertEqual(count_batches(self.ledger),1)

    def test_configured_evidence_path_is_mandatory_and_bound_to_the_route(self):
        with lab(self.root/'custom.db') as cfg:
            cfg.pop('lab_id')
            cfg['tenant']='Orchard'
            for group in ('sources','targets'):
                for item in cfg[group].values():
                    item['account']='Example'
            spec = cfg['sources']['TimeDesk']
            args = (self.preparer,'TimeDesk','WageHub',PAIR[-1])
            with self.assertRaisesRegex(Invalid,'sign-off endpoint'):
                Routes(cfg).pull(*args)
            for value in ('//other','/../time',spec['path'],None):
                spec['signoff_path']=value
                with self.assertRaisesRegex(Invalid,'sign-off path'):
                    Routes(cfg)
            spec['signoff_path']='/v1/signoffs'
            rid = Routes(cfg).pull(*args)
            self.submit()
            self.change(self.reviewer,'approve')
            self.change(self.preparer,'deliver')
            spec['signoff_path']='/v2/signoffs'
            with self.assertRaisesRegex(Invalid,'route changed'):
                Routes(cfg).sync(self.preparer,rid,self.current()['version'])
            self.assertEqual(count_batches(self.root/'custom.db'),0)

    def test_cli_waits_for_submission_and_review_then_releases_once(self):
        def job():
            result = subprocess.run([sys.executable,str(Path(__file__).with_name('run_week.py').resolve()),
                '--dual-review','--practice','--db',str(self.db),'--release-approved',*PAIR],
                cwd=self.root,capture_output=True,text=True,timeout=20)
            return result.returncode,json.loads(result.stdout)['state']
        self.assertEqual(job(),(2,'payee review'))
        self.submit()
        self.assertEqual(job(),(2,'awaiting review'))
        self.change(self.reviewer,'return_review',reason='hours')
        self.assertEqual(job(),(2,'returned'))
        self.assertEqual(count_batches(self.ledger),0)
        self.change(self.preparer,'submit_review')
        self.change(self.reviewer,'approve')
        self.assertEqual(job(),(0,'reconciled'))
        self.assertEqual(job(),(0,'reconciled'))
        self.assertEqual(count_batches(self.ledger),1)

    def test_file_import_requires_the_same_roles_and_invalidates_restored_drafts(self):
        text = sample().replace('NIGHT','Regular')
        with self.assertRaises(Invalid):
            self.reviewer.ingest(text)
        first = self.preparer.ingest(text)
        self.submit()
        replaced = self.preparer.ingest(text.replace('8.00','7.50'))
        first_version = self.preparer.view()['runs'][1]['version']
        self.preparer.change(first,first_version,'restore',current=replaced,
                             currentVersion=self.current()['version'])
        active = self.preparer.view()['runs'][1]
        self.assertEqual(active['review'],'draft')
        self.assertEqual(active['payee_check']['status'],'pending')
        with self.assertRaises(Invalid):
            self.reviewer.change(first,active['version'],'approve')
