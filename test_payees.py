from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import connectors

from api_lab import count_batches
from payees import EXAMPLE, exercise
from payroll import Bridge, Invalid, sample
from practice import practice_routes
from run_week import cycle


class PaymentReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.trusted = self.root/'trusted.json'
        self.trusted.write_bytes(EXAMPLE.read_bytes())
        self.db = self.root/'test.db'
        self.bridge = Bridge(self.db, payees=self.trusted)
        self.csv = sample().replace('NIGHT','Regular')
        self.rid = self.bridge.ingest(self.csv)
        self.good = exercise(self.current(), 'Orchard')
        self.bad = self.good.replace('ACCT-001', 'ACCT-999')
        self.ledger = Path(str(self.db)+'.practice.sqlite3')

    def current(self):
        return self.bridge.view()['runs'][0]

    def change(self, action, **kwargs):
        self.bridge.change(self.rid, self.current()['version'], action, **kwargs)

    def check(self, csv, outcome):
        self.change('verify_payees',csv=csv)
        self.assertEqual(self.current()['payee_check']['status'], outcome)

    def test_hold_mismatch_and_minimize_evidence(self):
        with self.assertRaisesRegex(Invalid,'Verify'):
            self.change('approve')
        self.check(self.bad, 'held')
        with self.assertRaisesRegex(Invalid,'Verify'):
            self.change('approve')
        self.bridge = Bridge(self.db,payees=self.trusted)
        self.assertEqual(self.current()['payee_check']['status'],'held')
        self.check(self.good,'matched')
        self.change('approve')
        audit = self.bridge.download(self.rid,'audit')
        self.assertIn('account reference differs', audit)
        self.assertIn('Payee references matched', audit)
        for value in ('ACCT-999','ACCT-001','BANK-001','PAY-001'):
            self.assertNotIn(value,audit)
            self.assertNotIn(value,self.bridge.download(self.rid,'export'))
            self.assertNotIn(value.encode(),self.db.read_bytes())
        with self.assertRaises(Invalid):
            self.change('verify_payees',csv=self.bad)

    def test_each_field_missing_extra_duplicate_rows_and_invalid_input(self):
        lines = self.good.splitlines(keepends=True)
        for value in lines[1].strip().split(','):
            with self.subTest(field=value):
                self.check(self.good.replace(value,'OTHER',1),'held')
        for bad in (None,{},'', 'a,b',self.good+lines[1],''.join(lines[:-1]),
                    self.good+lines[1].replace('W001','W909'),'z'*500001):
            self.check(bad,'held')
            with self.assertRaises(Invalid):
                self.change('approve')

    def test_prior_match_does_not_outlive_new_file_mapping_or_restoration(self):
        self.check(self.good,'matched')
        stale = self.current()['version']
        self.check(self.bad,'held')
        with self.assertRaisesRegex(Invalid,'Stale'):
            self.bridge.change(self.rid,stale,'approve')
        self.check(self.good,'matched')
        self.change('correct',group='workers',source='W001',previous='E1001',target='E1099')
        self.assertEqual(self.current()['payee_check']['status'],'pending')
        self.check(self.good,'held')
        self.assertIn('mapping differs',self.current()['payee_check']['issues'][0])
        self.change('correct',group='workers',source='W001',previous='E1099',target='E1001')
        self.check(self.good,'matched')
        next_id = self.bridge.ingest(self.csv.replace('8.00','7.00'))
        prior = self.bridge.view()['runs'][1]
        self.bridge.change(self.rid,prior['version'],'restore',current=next_id,currentVersion=self.current()['version'])
        self.assertEqual(self.bridge.view()['runs'][1]['payee_check']['status'],'pending')

    def test_register_omission_replacement_or_tenant_switch_rejected(self):
        self.check(self.good,'matched')
        with self.assertRaises(Invalid):
            Bridge(self.db)
        with self.assertRaises(Invalid):
            Bridge(self.db,'Other',payees=self.trusted)
        self.trusted.write_text(self.trusted.read_text().replace('ACCT-001','ACCT-000'))
        with self.assertRaisesRegex(Invalid,'register changed'):
            self.change('approve')
        with self.assertRaisesRegex(Invalid,'configuration'):
            Bridge(self.db,payees=self.trusted)
        self.trusted.write_bytes(EXAMPLE.read_bytes())
        self.change('approve')
        self.trusted.unlink()
        with self.assertRaises(Invalid):
            self.change('deliver')
        with self.assertRaises(Invalid):
            self.bridge.download(self.rid,'export')

    def test_reject_shared_or_missing_references(self):
        for other in ('ACCT-002','','12345678'):
            self.trusted.write_text(EXAMPLE.read_text().replace('ACCT-001',other))
            with self.assertRaises(Invalid):
                Bridge(self.root/'alt.db',payees=self.trusted)

    def test_cycle_blocks_then_reconciles_once_across_issuer_restart(self):
        for count,target,week in [(1,'ADP_demo','2027-01-03'),(2,'Paycor_demo','2027-01-10')]:
            args = ('UKG_demo',target,week)
            with practice_routes(self.bridge) as routes:
                first = cycle(self.bridge,routes,*args,release=True)
                self.rid = first['run']
                self.assertEqual(first['payee_check'],'pending')
                self.check(exercise(self.current(),'Orchard',True),'held')
                self.assertEqual(cycle(self.bridge,routes,*args,release=True)['payee_check'],'held')
                self.assertEqual(count_batches(self.ledger),count-1)
                self.check(exercise(self.current(),'Orchard'),'matched')
                self.change('approve')
            with practice_routes(self.bridge) as routes:
                for _ in range(2):
                    final = cycle(self.bridge,routes,*args,release=True)
                    self.assertEqual((final['state'],final['hours']),('reconciled','25.50'))
                self.assertEqual(count_batches(self.ledger),count)

    def test_interrupted_upload_invalidates_match_before_file_read(self):
        self.check(self.good,'matched')
        old = self.current()['version']
        self.change('begin_payees')
        self.bridge = Bridge(self.db,payees=self.trusted)
        with self.assertRaisesRegex(Invalid,'Stale'):
            self.bridge.change(self.rid,old,'approve')
        with self.assertRaisesRegex(Invalid,'Verify'):
            self.change('approve')
        self.check(self.bad,'held')
        self.assertIn('payment hold',self.bridge.download(self.rid,'audit').splitlines()[2])

    def stage_route(self):
        routes = self.enterContext(practice_routes(self.bridge))
        self.rid = routes.pull(self.bridge,'UKG_demo','ADP_demo','2027-01-03')
        self.check(exercise(self.current(),'Orchard'),'matched')
        self.change('approve')
        self.change('deliver')
        return routes

    def test_changed_instructions_after_staging_freeze_release(self):
        routes = self.stage_route()
        self.change('begin_payees')
        self.check(exercise(self.current(),'Orchard',True),'held')
        result = cycle(self.bridge,routes,'UKG_demo','ADP_demo','2027-01-03',release=True)
        self.assertEqual((result['state'],result['payee_issues']),('payment hold',1))
        with self.assertRaises(Invalid):
            self.change('confirm_payees')
        self.check(exercise(self.current(),'Orchard'),'recheck')
        with self.assertRaises(Invalid):
            routes.sync(self.bridge,self.rid,self.current()['version'])
        self.assertEqual(count_batches(self.ledger),0)
        self.change('confirm_payees')
        routes.sync(self.bridge,self.rid,self.current()['version'])
        self.assertEqual(count_batches(self.ledger),1)
        with self.assertRaises(Invalid):
            self.change('begin_payees')

    def test_register_lost_while_fetching_blocks_write(self):
        routes = self.stage_route()
        original = connectors.fetch_source

        def disappear(*args):
            text = original(*args)
            self.trusted.unlink()
            return text

        with patch.object(connectors,'fetch_source',side_effect=disappear):
            with self.assertRaisesRegex(Invalid,'register unreadable'):
                routes.sync(self.bridge,self.rid,self.current()['version'])
        self.assertEqual(count_batches(self.ledger),0)
        self.assertIn('API held',self.current()['events'][-1]['text'])

    def test_register_lost_after_acceptance_preserves_receipt_state(self):
        routes = self.stage_route()
        original = connectors.request

        def interrupted(endpoint,method,*args):
            response = original(endpoint,method,*args)
            if method=='POST' and endpoint['adapter']=='batch':
                self.trusted.unlink()
            if not self.trusted.exists() and method=='GET':
                return 202, {}
            return response

        with patch.object(connectors,'request',side_effect=interrupted):
            with self.assertRaisesRegex(Invalid,'pending'):
                routes.sync(self.bridge,self.rid,self.current()['version'])
        self.assertTrue(self.current()['api_confirmed'])
        self.assertEqual(count_batches(self.ledger),1)
        self.trusted.write_bytes(EXAMPLE.read_bytes())
        routes.sync(self.bridge,self.rid,self.current()['version'])
        self.assertEqual(count_batches(self.ledger),1)
        self.assertEqual(self.current()['state'],'reconciled')
