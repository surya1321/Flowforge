"""Exercise a registered third layout and isolate edits across routes."""
import json
import secrets
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from api_lab import lab
from connectors import Routes
from payroll import Bridge, Invalid, sample


class ExampleService(BaseHTTPRequestHandler):
    """Independent contract for examples/connectors.json, including a separate receipt path."""

    def log_message(self, *args):
        pass

    def reply(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == '/attendance/v3/confirmed?period=2027-01-03':
            if self.headers.get('Authorization') != 'Bearer '+self.server.secret:
                return self.reply(401,{})
            return self.reply(200,dict(items=[dict(
                entry='WORK1',ClockNumber='W001',day='2027-01-01',code='Regular',
                department='Cold',location='West',WorkHours='6.50',approved='Y',
                period='2027-01-03',signed_off='Y')],total=1,next=None))
        if self.headers.get('X-API-Key') != self.server.secret:
            return self.reply(401,{})
        if not self.path.startswith('/reports/v1/accepted/'):
            return self.reply(400,{})
        if not self.server.saved:
            return self.reply(404,{})
        if self.path != '/reports/v1/accepted/'+self.server.saved['batch']:
            return self.reply(400,{})
        if self.server.pending:
            return self.reply(202,{})
        result = deepcopy(self.server.saved)
        result['lines'][0]['result'] = 'accepted'
        return self.reply(200,result)

    def do_POST(self):
        if self.headers.get('X-API-Key') != self.server.secret:
            return self.reply(401,{})
        if self.path != '/payrun/v2/input':
            return self.reply(400,{})
        payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.headers.get('Idempotency-Key') != payload['batch']:
            return self.reply(400,{})
        self.server.writes += 1
        self.server.saved = payload
        return self.reply(202,{'reference':payload['batch']})


class Configuration(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = Bridge(self.root/'test.db')
        self.example = json.loads((Path(__file__).parent/'examples/connectors.json').read_text())

    def fixture(self):
        http = ThreadingHTTPServer(('127.0.0.1',0),ExampleService)
        http.secret = secrets.token_hex()
        http.writes, http.saved, http.pending = 0, None, True
        Thread(target=http.serve_forever,args=(0.02,),daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        return http

    def test_custom_contract_waits_for_receipt_and_polls_without_resending(self):
        source, target = self.fixture(), self.fixture()
        self.example['sources']['ClockExport']['port'] = source.server_port
        self.example['targets']['PayrollImport']['port'] = target.server_port
        registry = self.root/'custom.json'
        registry.write_text(json.dumps(self.example))
        with patch.dict('os.environ',FLOWFORGE_CLOCK=source.secret,FLOWFORGE_PAYROLL=target.secret):
            routes = Routes.from_file(registry,'Orchard')
        rid = routes.pull(self.store,'ClockExport','PayrollImport','2027-01-03')
        self.store.change(rid,1,'approve')
        self.store.change(rid,2,'deliver')
        with self.assertRaisesRegex(Invalid,'pending'):
            routes.sync(self.store,rid,3)
        self.assertEqual(target.saved['lines'],[dict(
            entry='WORK1',StaffID='E1001',date='2027-01-01',earning='REG',
            Dept='D10',site='WH2',hours='6.50')])
        held = self.store.view()['runs'][0]
        self.assertEqual(held['state'],'delivered')
        target.pending = False
        routes.sync(self.store,rid,held['version'])
        self.assertEqual(target.writes,1)
        self.assertEqual(self.store.view()['runs'][0]['state'],'reconciled')

    def test_configuration_is_fail_closed(self):
        path = self.root/'config.json'
        spec = self.example['targets']['PayrollImport']
        for change in [
            {'fields':{'employee':'hours'}}, {'fields':{'unknown':'x'}},
            {'receipt_path':'//remote'}, {'path':'/a/../b'}, {'port':True},
            {'token':'inline'}, {'token_env':'HOME'}, {'host':'example.org'},
            {'adapter':'time'}, {'auth':'none'}
        ]:
            with self.subTest(change=change), patch.dict('os.environ',FLOWFORGE_CLOCK='clock',
                                                       FLOWFORGE_PAYROLL='pay'):
                self.example['targets']['PayrollImport'] = {**spec,**change}
                path.write_text(json.dumps(self.example))
                with self.assertRaises(Invalid):
                    Routes.from_file(path,'Orchard')

    def test_corrections_are_reused_only_for_same_route(self):
        with lab(self.root/'lab.db') as cfg:
            routes = Routes(cfg)
            store = self.store
            rid = routes.pull(store,'TimeDesk','PayDesk','2027-01-03')
            routes.pull(store,'TimeDesk','WageHub','2027-01-10')
            routes.pull(store,'ShiftGrid','PayDesk','2027-01-17')
            store.ingest(sample())
            store.change(rid,1,'correct',group='codes',source='Regular',previous='REG',target='BASE')
            routes.pull(store,'TimeDesk','PayDesk','2027-01-24')
            view = store.view()
            self.assertEqual(view['mapping']['codes']['Regular'],'REG')
            self.assertEqual(len(view['routeMappings']),3)
            for run in view['runs']:
                match = run['period'] in ('2027-01-03','2027-01-24')
                self.assertEqual(run['rows'][0]['mapped']['code'],'BASE' if match else 'REG')
                self.assertEqual(run['version'],2 if run['id']==rid else 1)

    def test_fractional_minutes_and_cursor_cycles_are_held(self):
        from connectors import shift_rows,time_rows
        period = '2027-01-03'
        endpoint = {'path':'/test','adapter':'shifts'}
        shift = dict(id='x',badge='W001',date=period,payCode='Regular',team='Cold',site='East',
                     minutes=61,approved=True,signed=True)
        with patch('connectors.request',return_value=(200,dict(weekEnding=period,results=[shift],count=1))):
            with self.assertRaisesRegex(Invalid,'rounding'):
                shift_rows(endpoint,period)
        entry = dict(entry='T',worker='W001',day=period,code='Regular',department='Cold',
                     location='East',hours='1',approved='Y',signed_off='Y',period=period)
        with patch('connectors.request',return_value=(200,dict(items=[entry],total=3,next='same'))):
            with self.assertRaisesRegex(Invalid,'cursor'):
                time_rows({'path':'/test','adapter':'time'},period)
