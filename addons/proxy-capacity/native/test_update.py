"""Offline v3 -> v4 -> engine successor tests using the real source receipts."""
import json
import os
import types
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
REPO = Path(os.environ.get('REPO', ROOT.parents[2])).resolve()

def bundle():
    if 'ENGINE_UPDATE' in os.environ:
        return runpy.run_path(os.environ['ENGINE_UPDATE'])
    with tempfile.TemporaryDirectory() as temp:
        out = Path(temp)
        candidate = out / 'candidate.py'
        candidate.write_bytes(runpy.run_path(str(ROOT.parent / 'concurrency/build_engine.py'))['build']())
        runpy.run_path(str(ROOT / 'build.py'))['build'](ROOT.parents[2], candidate, out)
        return runpy.run_path(str(out / 'engine_update.py'))


U = bundle()
fixture_namespace = runpy.run_path(str(REPO / 'tests/test_functional_successor.py'))


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_namespace['Tests'].setUpClass()

    def setUp(self):
        fixture = fixture_namespace['Tests']()
        self.addCleanup(fixture.doCleanups)
        old = fixture.host()
        self.assertTrue(old.promote(**fixture.guards)['ok'])
        self.h = U['Update'](old.home)
        self.h.owner.subprocess = old.owner.subprocess
        self.h.t.proc_identity = lambda pid: {'pid': pid, 'startTicks': '3'}
        self.guards = dict(assert_quiescent=lambda: True, assert_preserved=lambda: True,
                           assert_reader=lambda pin: pin == U['REPORT']['readerSha256'])

    def test_check_does_not_make_an_intent(self):
        (self.h.home / 'functional-default').mkdir(mode=0o700)
        before = {p: self.h.stamp(p.lstat()) for p in self.h.home.rglob('*')}
        pin = U['REPORT']['readerSha256']
        with self.assertRaisesRegex(RuntimeError, 'controller_reader_pin'):
            U['dispatch'](self.h, 'install', '0' * 64, False)
        result = U['dispatch'](self.h, 'check', pin, False)
        self.assertTrue(result['readOnly'])
        self.assertFalse(result['engineActive'])
        self.assertFalse(self.h.operation.exists())
        self.assertFalse(os.path.lexists(self.h.home / 'functional-successor-default'))
        self.assertEqual(before, {p: self.h.stamp(p.lstat()) for p in self.h.home.rglob('*')})
        self.h.promote(**self.guards)
        result = U['dispatch'](self.h, 'check', pin, False)
        self.assertTrue(result['engineActive'])
        self.assertFalse(U['dispatch'](self.h, 'install', pin, False)['changed'])
        with self.assertRaisesRegex(RuntimeError, 'no_pending_write'):
            U['dispatch'](self.h, 'recover', pin, False)
        self.assertEqual(result, U['dispatch'](self.h, 'check', pin, False))

    def test_promote_observe_restore_reapply(self):
        h = self.h
        before = h.observe()
        self.assertEqual(before['manifestSha256'], U['PRIOR']['sdk'])
        results = h.promote(**self.guards)
        self.assertEqual(results, h.observe())
        self.assertEqual(results, h.promote(**self.guards))
        self.assertEqual(results['nativeManifestSha256'], U['REPORT']['native'])
        self.assertEqual(len(h.targets), 3)
        self.assertEqual(h.abort(**self.guards)['manifestSha256'], before['manifestSha256'])
        self.assertTrue(h.observe()['sourceRestored'])
        self.assertEqual(h.promote(**self.guards)['manifestSha256'], results['manifestSha256'])

    def test_interrupted_pointer_and_explicit_recovery(self):
        h = self.h
        write = h._write

        def interrupt(folder, path, *args):
            write(folder, path, *args)
            if path == h.gfx:
                raise RuntimeError('interrupted')

        with patch.object(h, '_write', interrupt), self.assertRaisesRegex(RuntimeError, 'interrupted'):
            h.promote(**self.guards)
        with self.assertRaisesRegex(RuntimeError, 'pending_recovery'):
            h.observe()
        self.assertTrue(h.abort(**self.guards)['sourceRestored'])
        self.assertTrue(h.promote(**self.guards)['ok'])

    def test_reader_and_prior_history(self):
        with self.assertRaisesRegex(RuntimeError, 'reader_not_confirmed'):
            self.h.promote(**{**self.guards, 'assert_reader': lambda _: False})
        self.assertFalse(self.h.operation.exists())
        self.h.promote(**self.guards)
        path = self.h.prior._latest()[0] / 'result.json'
        path.write_bytes(path.read_bytes() + b' ')
        with self.assertRaisesRegex(RuntimeError, 'parent_receipts_changed'):
            self.h.observe()
        with self.assertRaisesRegex(RuntimeError, 'parent_receipts_changed'):
            self.h.abort(**self.guards)

    def test_unowned_same_bytes_replacement_refused(self):
        h = self.h
        h.promote(**self.guards)
        path = h.targets[0]
        other = path.with_suffix('.copy')
        other.write_bytes(path.read_bytes())
        other.chmod(0o755)
        os.replace(other, path)
        with self.assertRaisesRegex(RuntimeError, 'unowned_target'):
            h.abort(**self.guards)


class ReaderHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.h = U['Update'].__new__(U['Update'])
        self.h.home = Path(temp.name).resolve()
        self.h.uid = os.geteuid()
        self.h.r = U['module']('reader')
        self.h.t = U['module']('source')
        self.h.stamp = U['stamp']
        self.required = self.h.home / 'functional-default'
        self.optional = self.h.home / 'functional-successor-default'
        self.required.mkdir(mode=0o700)

    def check(self):
        return U['readers_complete'](self.h)

    def receipts(self, folder, *, complete=True, digest=None):
        plan = b'{"reader":"retained-plan"}\n'
        self.h.save(folder / 'reader-plan.json', plan)
        if complete:
            self.h.save(folder / 'complete.json', {
                'readerPlanSha256': digest if digest is not None else U['sha'](plan)})

    def test_absent_optional_is_read_only_but_required_stays_required(self):
        before = {p: self.h.stamp(p.lstat()) for p in self.h.home.rglob('*')}
        self.check()
        self.assertEqual(before, {p: self.h.stamp(p.lstat()) for p in self.h.home.rglob('*')})
        self.assertFalse(os.path.lexists(self.optional))
        self.required.rmdir()
        with self.assertRaises(FileNotFoundError):
            self.check()
        self.assertFalse(self.required.exists())

    def test_completed_existing_histories_are_verified_without_writes(self):
        self.optional.mkdir(mode=0o700)
        for folder in (self.required, self.optional):
            self.receipts(folder)
        before = {p: self.h.stamp(p.lstat()) for p in self.h.home.rglob('*')}
        self.check()
        self.assertEqual(before, {p: self.h.stamp(p.lstat()) for p in self.h.home.rglob('*')})

    def test_existing_optional_symlinks_are_not_absence(self):
        for target in (self.required, self.h.home / 'missing'):
            with self.subTest(dangling=not target.exists()):
                self.optional.symlink_to(target, target_is_directory=True)
                try:
                    with self.assertRaises((RuntimeError, FileNotFoundError)):
                        self.check()
                finally:
                    self.optional.unlink()

    def test_existing_optional_owner_and_mode_are_checked(self):
        self.optional.mkdir(mode=0o700)
        self.optional.chmod(0o777)
        with self.assertRaisesRegex(RuntimeError, 'untrusted_directory'):
            self.check()
        self.optional.chmod(0o700)
        original = Path.lstat

        def different_owner(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if path == self.optional:
                fields = list(result)
                fields[4] = self.h.uid + 1
                return os.stat_result(fields)
            return result

        with patch.object(Path, 'lstat', different_owner), \
                self.assertRaisesRegex(RuntimeError, 'untrusted_directory'):
            self.check()

    def test_partial_or_mismatched_optional_receipts_are_rejected(self):
        self.optional.mkdir(mode=0o700)
        self.receipts(self.optional, complete=False)
        with self.assertRaises(FileNotFoundError):
            self.check()
        self.h.save(self.optional / 'complete.json', {'readerPlanSha256': '0' * 64})
        with self.assertRaisesRegex(RuntimeError, 'reader_recovery'):
            self.check()
        (self.optional / 'reader-plan.json').unlink()
        with self.assertRaises(FileNotFoundError):
            self.check()

    def test_unsafe_optional_receipt_mode_is_rejected(self):
        self.optional.mkdir(mode=0o700)
        self.receipts(self.optional)
        (self.optional / 'complete.json').chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, 'receipt_mode'):
            self.check()


class BatchTests(unittest.TestCase):
    def test_empty_guard_rejects_pending_and_concurrent_allocations(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            registry = dict(pending={}, leases={})
            scope = lambda: ([], None, registry, [])
            provider = types.SimpleNamespace(STATE=path, scope=scope)
            update = types.SimpleNamespace(directory=lambda path: path.stat(), upstream=path)
            # The fixture directory belongs to this user on non-root test hosts.
            check = U['empty_registry']
            original = os.fstat

            def own(fd):
                fields = list(original(fd))
                fields[4] = 0
                return os.stat_result(fields)

            with patch.object(os, 'fstat', own):
                with check(provider, update) as empty:
                    self.assertTrue(empty())
                registry['pending'] = {'test': True}
                with self.assertRaisesRegex(RuntimeError, 'expected_empty_host'):
                    with check(provider, update):
                        self.fail('unexpected empty admission')
                registry['pending'] = {}
                with self.assertRaisesRegex(RuntimeError, 'expected_empty_host'):
                    with check(provider, update):
                        registry['leases']['test'] = {'instance_id': 'test'}

    def test_batch_and_exact_membership(self):
        ids = ['%064x' % i for i in range(124)]
        calls = []

        def command(args, maximum):
            if args[1] == 'ps':
                return ' '.join(ids).encode()
            self.assertEqual(args[:3], ['docker', 'inspect', '--format'])
            batch = args[4:]
            calls.append(len(batch))
            self.assertLessEqual(len(batch), 16)
            return b'\n'.join(json.dumps(dict(id=i, owner='xenoid', mounts=[])).encode()
                               for i in reversed(batch))

        provider = types.SimpleNamespace(command=command)
        records = U['inspect_owned'](provider)
        self.assertEqual([row['id'] for row in records], ids)
        self.assertEqual(calls, [16] * 7 + [12])
        ids.append(ids[0])
        with self.assertRaisesRegex(RuntimeError, 'owned_cid_set'):
            U['inspect_owned'](provider)


if __name__ == '__main__':
    unittest.main()
