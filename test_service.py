"""Exercise a real worker crash and recovery with an isolated practice database."""
import http.client
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from urllib.parse import urlsplit

SCRIPT = Path(__file__).with_name('practice_service.py').resolve()


class PrivateService(unittest.TestCase):
    def test_crash_recovery_access_rotation_and_pause(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        link = folder/'runtime/practice.url'
        pause = folder/'runtime/PAUSE'
        log = folder/'status.txt'
        with log.open('wb') as journal:
            service = subprocess.Popen([sys.executable, str(SCRIPT),'--port','0'],cwd=folder,
                                       stdout=journal,stderr=journal)
        def shutdown():
            if service.poll() is None:
                service.terminate()
                service.wait(timeout=10)
        self.addCleanup(shutdown)

        def wait(previous=None):
            limit = monotonic()+15
            while monotonic() < limit:
                if service.poll() is not None:
                    self.fail('Practice worker terminated early.')
                try:
                    address = urlsplit(link.read_text().strip())
                    pids = [int(line.split()[2]) for line in log.read_text().splitlines()
                            if line.startswith('Practice worker ')]
                    if address.fragment != previous and len(pids) >= (2 if previous else 1):
                        return address, pids[-1]
                except FileNotFoundError:
                    pass
                sleep(.05)
            self.fail('Practice worker unavailable.')

        def send(addr,path,body=None,token=None):
            conn = http.client.HTTPConnection('127.0.0.1',addr.port,timeout=5)
            try:
                headers = {'Authorization':'Bearer '+token} if token else {}
                conn.request('GET' if body is None else 'POST',path,
                             None if body is None else json.dumps(body),headers)
                response = conn.getresponse()
                return response.status,json.loads(response.read())
            finally:
                conn.close()

        first, child = wait()
        self.assertEqual(first.hostname,'127.0.0.1')
        self.assertEqual(link.stat().st_mode & 0o777,0o600)
        self.assertEqual(send(first,'/healthz'),(200,{'ready':True}))
        status, data = send(first,'/api/plan',dict(source='UKG_demo',target='ADP_demo',
                                                 period='2027-01-03'), first.fragment)
        self.assertEqual(status,200)
        run = data['runs'][0]
        status, data = send(first,'/api/practice_error',dict(id=run['id'],version=run['version']),
                            first.fragment)
        self.assertEqual(status,200)
        self.assertEqual(data['runs'][0]['review_status'],'payment hold')
        os.kill(child,signal.SIGKILL)
        new, replacement = wait(first.fragment)
        self.assertNotEqual(child,replacement)
        self.assertEqual(send(new,'/api',token=first.fragment)[0],401)
        status, data = send(new,'/api',token=new.fragment)
        self.assertEqual(status,200)
        self.assertEqual(data['runs'][0]['review_status'],'payment hold')
        self.assertEqual(len(data['runs']),1)
        self.assertNotIn(first.fragment,log.read_text())
        self.assertNotIn(new.fragment,log.read_text())
        pause.touch()
        self.assertEqual(service.wait(timeout=10),0)
        self.assertFalse(link.exists())
        restarted = subprocess.run([sys.executable,str(SCRIPT),'--port','0'],cwd=folder,timeout=5)
        self.assertEqual(restarted.returncode,0)
        self.assertFalse(link.exists())
