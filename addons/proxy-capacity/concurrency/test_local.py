"""Offline concurrency checks. Uses temporary locks only. No access to Docker or networking."""
import concurrent.futures as cf
import fcntl
import json
import os
import signal
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import build_engine

e = types.ModuleType('candidate')
exec(compile(build_engine.build(), 'candidate.py', 'exec'), vars(e))

class ReaderLock(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.here = Path(tmp.name)
        self.m = dict(instanceId='i', resourceTag='tag', runtimeEpoch='epoch', manifestDigest='digest', generation=4, _state=self.here)
        self.ledger = dict(self.m, phase='applied', leaseDigest='lease', resources=[], manifestGeneration=4)
        self.ledger.pop('_state')
        self.owner = self.here / 'engine-ownership.json'
        self.owner.write_text(json.dumps(self.ledger))
        for k, v in [('LOCK', self.here / 'main.lock'), ('mkdir', lambda *a: None), ('secure_parents', lambda p: None), ('lease_digest', lambda _: 'lease'), ('read_json', lambda p, code: json.loads(p.read_bytes()))]:
            pm = patch.object(e, k, v)
            pm.start()
            self.addCleanup(pm.stop)

    def test_steady(self):
        a, shared = e.request_lock(self.m, 'status')
        self.assertTrue(shared)
        try:
            b, shared = e.request_lock(self.m, 'liveness', timeout=0.25)
            self.assertTrue(shared)
            os.close(b)
            with patch.object(e, 'owner', return_value=self.ledger) as o:
                e.locked_owner(self.m, True, True)
                o.assert_called_once_with(self.m, False)
            with patch.object(e, 'owner', return_value={**self.ledger, 'phase': 'off'}):
                with self.assertRaisesRegex(e.Error, 'ownership_mismatch'):
                    e.locked_owner(self.m, True, True)
        finally:
            os.close(a)

    def test_all_writes_exclusive(self):
        for action in ('off', 'apply', 'prepare', 'install-control', 'install-asset', 'quarantine', 'cleanup', 'service', 'writeConfig', 'rollback', 'spawnCompiler', 'unknown'):
            fd, shared = e.request_lock(self.m, action)
            try:
                self.assertFalse(shared)
                with open(e.LOCK, 'rb') as f:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            finally:
                os.close(fd)

    def test_transition(self):
        for change in (dict(phase='off'), dict(resources=None), dict(resources=[{}, 10]), dict(phase='quarantine'), dict(phase='applied-pending'), dict(manifestDigest='new'), dict(runtimeEpoch='old'), dict(leaseDigest='old'), dict(instanceId='other'), dict(resourceTag='tag1'), dict(manifestGeneration=3), dict(resources=[{'scope': 'epoch-temporary'}])):
            self.owner.write_text(json.dumps({**self.ledger, **change}))
            for method in ('status', 'liveness'):
                fd, shared = e.request_lock(self.m, method)
                os.close(fd)
                self.assertFalse(shared, change)
        self.owner.unlink()
        fd, shared = e.request_lock(self.m, 'status')
        os.close(fd)
        self.assertFalse(shared)

    def test_timeout_and_cleanup(self):
        previous = signal.getsignal(signal.SIGALRM)
        fd, _ = e.request_lock(self.m, 'apply')
        try:
            start = time.monotonic()
            with self.assertRaisesRegex(e.Error, 'engine_busy'):
                e.request_lock(self.m, 'status', timeout=0.07)
            self.assertTrue(0.045 < time.monotonic() - start < 1)
        finally:
            os.close(fd)
        self.assertEqual(signal.getsignal(signal.SIGALRM), previous)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        fd, sh = e.request_lock(self.m, 'status', timeout=0.1)
        os.close(fd)
        self.assertTrue(sh)

    def test_writer_precedes_later_reader(self):
        events = []
        a, _ = e.request_lock(self.m, 'status')

        def worker(action):
            fd, shared = e.request_lock(self.m, action, timeout=None)
            events.append(action)
            time.sleep(0.02)
            os.close(fd)
        with cf.ThreadPoolExecutor(2) as pool:
            w = pool.submit(worker, 'apply')
            try:
                for _ in range(150):
                    time.sleep(0.005)
                    with open(str(e.LOCK) + '.queue', 'rb') as f:
                        try:
                            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            break
                else:
                    self.fail('writer not waiting')
                r = pool.submit(worker, 'status')
                time.sleep(0.03)
                self.assertFalse(events)
            finally:
                os.close(a)
            w.result(2)
            r.result(2)
        self.assertEqual(events, ['apply', 'status'])

    def test_124_readers(self):
        rendezvous = threading.Barrier(124, timeout=8)

        def reader(i):
            fd, shared = e.request_lock(self.m, ('status', 'liveness')[i % 2], timeout=None)
            try:
                rendezvous.wait()
                return shared
            finally:
                os.close(fd)
        with cf.ThreadPoolExecutor(124) as pool:
            self.assertTrue(all(pool.map(reader, range(124))))
if __name__ == '__main__':
    unittest.main()
