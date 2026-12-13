"""Offline v2 tests against the pinned original native reader. No live hosts."""
import contextlib
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch


def load(path):
    mod = types.ModuleType(path.stem)
    mod.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), 'exec'), mod.__dict__)
    return mod


test = load(Path(__file__).resolve().with_name('test_cpu_pair_installer.py'))
cpu, device = test.cpu, test.DEVICE
module = test.MODULE.parent / 'cpu-vulkan-v2'
builder = load(module / 'build_release.py')
vk = builder.installer


class Contract(unittest.TestCase):
    def test_exact_single_change_and_content_id(self):
        old = json.loads(test.SPEC)
        new = vk.candidate(cpu, old)
        self.assertEqual(len(new['files']), 27)
        self.assertEqual([(a['path'], sorted(k for k in a if a[k] != b[k]))
                          for a, b in zip(old['files'], new['files']) if a != b],
                         [(vk.VK, ['bytes', 'sha256'])])
        self.assertEqual(vk.sha(cpu.encode(new)), vk.MANIFEST)
        old['files'][0]['mode'] = '0644'
        with self.assertRaisesRegex(RuntimeError, 'v1_manifest'):
            vk.candidate(cpu, old)

    def test_reject_unpinned_inputs(self):
        with self.assertRaisesRegex(RuntimeError, 'delta_input'):
            vk.rebuild(b'old', b'bad')
        with self.assertRaisesRegex(RuntimeError, 'elf_arm64'):
            vk.abi(bytes(64), vk.VK)

    def test_install_lock_busy_and_links(self):
        with tempfile.TemporaryDirectory() as temp, test.local_owner():
            path = Path(temp).resolve() / 'install.lock'
            path.touch(mode=0o600)
            with vk.install_lock(path):
                with self.assertRaises(BlockingIOError), vk.install_lock(path):
                    self.fail('unexpected second lock')
            path.with_name('dummy').symlink_to(path)
            with self.assertRaises(RuntimeError), vk.install_lock(path.with_name('dummy')):
                self.fail('followed symlink')


@unittest.skipUnless(test.AVAILABLE and 'XENOID_TEST_VK_DELTA' in os.environ,
                     'Set XENOID_TEST_PARENTS, XENOID_TEST_CPU and XENOID_TEST_VK_DELTA')
class Native(unittest.TestCase):
    hook = test.Tests.hook
    provision = test.Tests.provision
    run_pair = test.Tests.run_pair
    stopped_fixture = test.Tests.stopped_fixture

    @classmethod
    def setUpClass(cls):
        test.Tests.setUpClass.__func__(cls)
        cls.assets = cls.work / 'release'
        builder.build(test.PARENTS / 'xenoid-functional-successor-tools.tar.gz',
                      Path(os.environ['XENOID_TEST_VK_DELTA']), cls.assets)
        with test.local_owner():
            cls.cpu, _, _, cls.delta = vk.inputs(cls.assets)
        old = (cls.work / 'payload' / vk.VK).read_bytes()
        cls.new_vk = vk.rebuild(old, cls.delta)
        cls.v2 = vk.candidate(cpu, cls.spec)

    def test_pinned_delta_and_bundle(self):
        old = (self.work / 'payload' / vk.VK).read_bytes()
        with self.assertRaisesRegex(RuntimeError, 'delta_input'):
            self.real_rebuild(old, self.delta[:-1])
        self.assertEqual(vk.sha(self.new_vk), vk.VULKAN)
        self.assertEqual(vk.abi(old, vk.VK), vk.abi(self.new_vk, vk.VK))
        self.assertEqual(self.cpu.CURRENT, cpu.CURRENT)

    def setUp(self):
        test.Tests.setUp(self)
        self.provision()
        self.run_pair()
        self.history = self.owner / 'state.json'
        self.child = self.top / 'child'
        self.old = self.f.pointer_snapshot(self.g, self.root)
        self.old_journal = self.f.read(self.history)
        self.registered, self.stopped = set(), frozenset()
        # The real delta is verified in setUpClass, reuse its verified bytes.
        self.real_rebuild = vk.rebuild
        fake = patch.object(vk, 'rebuild', return_value=self.new_vk)
        fake.start()
        self.addCleanup(fake.stop)

    def action(self, mode, include=False):
        return vk.handoff(self.cpu, self.f, self.g, self.root, self.child, self.history,
                          self.instances, self.registered, self.stopped, self.hook, self.delta, mode, include)

    def fixture_receipt(self, name, spec):
        g = self.g
        self.registered.add(name)
        path = self.instances / name / 'graphics-patch'
        raw = g.canonical({'schema': g.STATE_SCHEMA, 'files': spec['files'], 'patchId': spec['id'],
              'rootfsPath': 'fixture', 'baseImageId': 'sha256:' + '0'*64, 'rootfsUuid': name,
              'originalIdentity': {}, 'originalSha256': '0'*64, 'stagePath': '', 'backupPath': '',
              'stagedSha256': 'a'*64, 'appliedIdentity': {}, 'versionedManifestSha256': vk.sha(g.canonical(spec))})
        cpu.write(path / g.RECEIPT, raw, 0o600)
        return path

    def test_real_host_entry_and_operation_locks_offline(self):
        import shutil
        shutil.copytree(self.work / 'reader/src', self.root / 'src')
        self.owner.rename(self.top / 'functional-cpu-pair')
        cpu.write(self.top / 'functional-default/install.lock', b'', 0o600)
        # Native preservation methods would inspect Docker/systemd. Stub only
        # those dependencies, using the original root, file and lock checks.
        container, registry, _ = self.stopped_fixture()
        lock = self.state.parent / 'operation.lock'
        lock.touch(mode=0o600)
        host = types.SimpleNamespace(ROOT=self.root, STATE=self.top, hold=lambda _: contextlib.nullcontext(),
                snapshot=lambda _: ('official-input',), scope=lambda: ([container], None, registry, []),
                compare=self.assertEqual)
        def run(mode):
            return vk.execute(self.cpu, self.f, host, self.delta, mode, True)
        with vk.install_lock(lock), self.assertRaises(BlockingIOError):
            run('stage')
        self.assertEqual(run('status')['default'], 'v1')
        self.assertTrue(run('stage')['staged'])
        self.assertEqual(run('select-default')['default'], 'v2')
        self.assertTrue(run('check')['ok'])
        self.assertEqual(run('rollback')['default'], 'v1')
        self.assertFalse(self.state.exists())

    def test_stage_select_rollback_previous_chain(self):
        g, f = self.g, self.f
        path = self.fixture_receipt(device, self.spec)
        before = f.existing_states(self.instances)
        self.assertFalse(self.action('check')['staged'])
        self.assertFalse(self.child.exists())
        with self.assertRaisesRegex(RuntimeError, 'stage_required'):
            self.action('select-default')
        self.assertTrue(self.action('stage')['changed'])
        self.assertFalse(self.action('stage')['changed'])
        self.assertEqual(f.pointer_snapshot(g, self.root), self.old)
        self.assertEqual(self.f.read(self.history), self.old_journal)
        self.assertEqual(g._versioned_manifest(self.root, vk.NEW, vk.MANIFEST), self.v2)
        self.assertTrue(self.action('select-default')['changed'])
        selected = f.pointer_snapshot(g, self.root)
        self.assertEqual(self.action('status')['default'], 'v2')
        self.assertFalse(self.action('select-default')['changed'])
        self.assertEqual(f.pointer_snapshot(g, self.root), selected)
        self.assertEqual(f.read(self.history), self.old_journal)
        self.assertEqual(g.manifest(self.root, state_path=path), self.spec)
        self.assertEqual(g.manifest(self.root, state_path=self.top/'fresh'), self.v2)
        self.assertEqual(before, f.existing_states(self.instances))
        path2 = self.fixture_receipt('b' + device[1:], self.v2)
        before = f.existing_states(self.instances)
        self.assertEqual(self.action('rollback')['default'], 'v1')
        self.assertFalse(self.action('rollback')['changed'])
        self.assertEqual(g.manifest(self.root, state_path=path2), self.v2)
        self.assertEqual(before, f.existing_states(self.instances))
        self.assertFalse(self.run_pair()['changed'])
        self.assertTrue(self.action('select-default')['changed'])
        self.assertTrue(self.action('rollback')['changed'])
        self.assertTrue(self.run_pair('rollback')['changed'])
        self.assertEqual(self.pointer.read_bytes(), self.prior_raw)
        self.assertEqual(before, f.existing_states(self.instances))

    def test_recover_before_and_after_swap_and_handback(self):
        self.action('stage')
        real = os.replace
        for mode, dest, after in [('select-default', self.pointer, False),
                                  ('rollback', self.pointer, True),
                                  ('select-default', self.pointer, True),
                                  ('rollback', self.history, False),
                                  ('select-default', self.pointer, False),
                                  ('rollback', self.history, True)]:
            def fault(src, dst):
                if dst == dest:
                    if after:
                        real(src, dst)
                    raise OSError('crash')
                real(src, dst)

            with patch.object(os, 'replace', fault), self.assertRaisesRegex(OSError, 'crash'):
                self.action(mode)
            self.assertFalse(self.action('status')['ok'])
            with self.assertRaisesRegex(RuntimeError, 'recovery_required'):
                self.action(mode)
            self.assertTrue(self.action('recover')['changed'])
        self.assertFalse(self.run_pair()['changed'])

    def test_physical_receipt_and_pointer_mismatch_blocked(self):
        self.action('stage')
        self.g._write_bytes(self.pointer, self.pointer.read_bytes())
        with self.assertRaisesRegex(RuntimeError, 'v1_pointer_changed'):
            self.action('select-default')
        self.assertEqual(self.f.read(self.history), self.old_journal)

    def test_active_v2_rejects_replaced_v1_record(self):
        self.action('stage')
        self.action('select-default')
        self.g._write_bytes(self.history, self.history.read_bytes())
        with self.assertRaisesRegex(RuntimeError, 'owned_pointer_changed'):
            self.action('rollback')

    def test_no_change_when_not_enough_storage(self):
        small = types.SimpleNamespace(f_bavail=103 * 1024, f_frsize=1024)
        with patch.object(os, 'statvfs', return_value=small), self.assertRaisesRegex(RuntimeError, 'space'):
            self.action('stage')
        self.assertEqual(self.f.pointer_snapshot(self.g, self.root), self.old)
        self.assertFalse(self.g._versioned_path(self.root, vk.NEW).exists())

    def test_resume_stage_interruption_and_reject_corruption(self):
        real = os.rename
        def fail(src, dst):
            if str(dst).endswith(vk.VK):
                raise OSError('copy')
            real(src, dst)
        with patch.object(os, 'rename', fail), self.assertRaisesRegex(OSError, 'copy'):
            self.action('stage')
        self.assertEqual(self.f.pointer_snapshot(self.g, self.root), self.old)
        self.assertFalse(self.g._versioned_path(self.root, vk.NEW).exists())
        self.action('stage')
        payload = self.g._payload(self.root, self.v2)
        (payload / vk.VK).write_bytes(b'bad')
        with self.assertRaises(self.g.GraphicsPatchError):
            self.action('select-default')
        self.assertEqual(self.f.pointer_snapshot(self.g, self.root), self.old)

    def test_stopped_requires_opt_in_and_pending_refused(self):
        container, registry, allocation = self.stopped_fixture()
        saved = self.f.read(allocation)
        self.stopped = self.cpu.inheritors([container], registry, self.instances, self.f)
        self.registered.add(device)
        self.action('stage')
        with self.assertRaisesRegex(RuntimeError, 'explicit_stopped'):
            self.action('select-default')
        self.assertEqual(self.action('select-default', True)['stoppedInheritors'], 1)
        self.assertEqual(self.action('rollback', True)['default'], 'v1')
        self.assertEqual(self.f.read(allocation), saved)
        self.assertFalse(self.state.exists())
        cpu.write(self.state / self.g.JOURNAL, b'{}', 0o600)
        self.stopped = frozenset()
        with self.assertRaisesRegex(RuntimeError, 'pending_operation'):
            self.action('select-default')


if __name__ == '__main__':
    unittest.main()
