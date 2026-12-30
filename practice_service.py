"""Supervise only the local training console. No scheduled imports or releases."""
import argparse
from collections import deque
import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Event
from time import monotonic

RUNTIME = Path('runtime')
LINK = RUNTIME / 'practice.url'
PAUSE = RUNTIME / 'PAUSE'


def paused():
    return PAUSE.exists() or PAUSE.is_symlink()


def publish_local_link(address):
    # The session token goes into an owner-only file, never the journal.
    with NamedTemporaryFile('w', dir=RUNTIME, delete=False) as f:
        f.write(address+'\n')
    os.replace(f.name, LINK)


def worker(port):
    from payees import EXAMPLE
    from payroll import Bridge
    from practice import practice_routes
    from server import serve

    if paused():
        return
    bridge = Bridge(RUNTIME/'practice.sqlite3', payees=EXAMPLE)
    with practice_routes(bridge) as routes, serve(bridge,port,routes,practice=True) as server:
        publish_local_link(f'http://127.0.0.1:{server.server_port}/#{server.token}')
        print(f'Practice worker {os.getpid()} ready. Open the local address in runtime/practice.url',flush=True)
        server.serve_forever()


def supervise(port):
    stop = Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_: stop.set())
    failures = deque()
    with (RUNTIME/'practice.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('A practice supervisor is already running here.') from None
        LINK.unlink(missing_ok=True)
        while not stop.is_set() and not paused():
            with subprocess.Popen([sys.executable, __file__, '--worker','--port',str(port)]) as child:
                try:
                    while child.poll() is None and not stop.wait(.25) and not paused():
                        pass
                finally:
                    if child.poll() is None:
                        child.terminate()
                        try:
                            child.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            child.kill()
                            child.wait()
                    LINK.unlink(missing_ok=True)
            if stop.is_set() or paused():
                break
            now = monotonic()
            while failures and now-failures[0] > 60:
                failures.popleft()
            failures.append(now)
            if len(failures) >= 4:
                raise SystemExit('Four failures in one minute. Inspect storage and the local port before restarting.')
            print('Training console stopped unexpectedly. Restarting locally.',flush=True)
            stop.wait(2**(len(failures)-1))


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=7643)
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.port != 0 and not 1024 <= args.port <= 65535:
        parser.error('Use port 0 or an unprivileged port.')
    RUNTIME.mkdir(exist_ok=True)
    if args.worker:
        worker(args.port)
    else:
        supervise(args.port)
