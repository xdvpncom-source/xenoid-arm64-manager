"""Offline v4 CPU upgrade tests. No host installer, shell commands or Android operations."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / 'addons/rootfs-graphics/cpu-pair'
p = MODULE / 'install.py'
cpu = types.ModuleType('cpu')
cpu.__file__ = str(p)
exec(compile(p.read_bytes(), str(p), 'exec'), cpu.__dict__)
PARENTS = Path(os.environ.get('XENOID_TEST_PARENTS', '.'))
ASSETS = Path(os.environ.get('XENOID_TEST_CPU', '.'))
AVAILABLE = all(k in os.environ for k in ('XENOID_TEST_PARENTS', 'XENOID_TEST_CPU'))
PAIR = (ASSETS / 'xenoid-cpu-libraries.tar.xz').read_bytes() if AVAILABLE else b''
SPEC = (MODULE / 'candidate.json').read_bytes()
DEVICE = 'a1111111-2222-3333-4444-555555555555'


def local(root, tag, name, pin, size=None):
    source = PARENTS if tag != cpu.TAG else ASSETS
    if name == 'candidate.json':
        source = MODULE
    data = (source / name).read_bytes()
    cpu.need(cpu.sha(data) == pin and (size is None or size == len(data)), 'fixture_pin')
    (root / name).write_bytes(data)
    return data


@contextlib.contextmanager
def local_owner():
    """Only simulate root ownership of files belonging to this non-root test runner."""
    uid, lstat, fstat = os.geteuid(), Path.lstat, os.fstat
    if not uid:
        yield
        return
    class View:
        def __init__(self, value):
            self.stat = value
        def __getattr__(self, key):
            return getattr(self.stat, key)
        @property
        def st_uid(self):
            return 0 if self.stat.st_uid == uid else self.stat.st_uid
    with patch.object(Path, 'lstat', lambda p: View(lstat(p))), \
         patch.object(os, 'fstat', lambda fd: View(fstat(fd))), \
         patch.object(os, 'geteuid', lambda: 0):
        yield


class DescriptorTests(unittest.TestCase):
    def test_exact_two_library_manifest(self):
        parent = MODULE.parent / 'functional-default/fresh27-manifest.json'
        if not parent.exists() and AVAILABLE:
            with tarfile.open(PARENTS / 'xenoid-functional-successor-tools.tar.gz') as t:
                old = json.load(t.extractfile('v3/fresh27-manifest.json'))
        else:
            old = json.loads(parent.read_bytes())
        self.assertEqual(len(cpu.check_delta(old, json.loads(SPEC))), 27)

    def test_template_and_checked_entry_match(self):
        builder = cpu.load(MODULE / 'build_release.py')
        self.assertEqual(cpu.sha(SPEC), cpu.MANIFEST)
        descriptor = MODULE / 'cpu-pair-release.json'
        if descriptor.exists():
            raw = descriptor.read_bytes()
            d = cpu.release(raw, cpu.sha(raw), checking=False)
            self.assertEqual(d['sources'], builder.SOURCES)
            entry = (MODULE / 'entry.sh.in').read_bytes().replace(b'@RELEASE@', cpu.sha(raw).encode())
            self.assertEqual(entry.replace(b'@PROGRAM@', d['program'].encode()),
                             (MODULE / 'entry.sh').read_bytes())


@unittest.skipUnless(AVAILABLE, 'Use XENOID_TEST_PARENTS and XENOID_TEST_CPU for the real package tests')
class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name).resolve()
        with local_owner():
            cls.v4, cls.f, cls.spec = cpu.prepare(cls.work, local)
        cls.parent = json.loads((cls.work / 'tools/v3/fresh27-manifest.json').read_bytes())
        with tarfile.open(next(PARENTS.glob('xenoid-functional-source-*.tar.gz'))) as t:
            cls.base_data = t.extractfile('nativebundle/source/data/graphics/rootfs-patch.json').read()

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.top = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(local_owner())
        self.g, self.source = stack.enter_context(contextlib.contextmanager(self.f.graphics)(self.work / 'reader'))
        self.root, self.owner = self.top / 'upstream', self.top / 'history'
        self.base = self.root / 'data/graphics/rootfs-patch.json'
        cpu.write(self.base, self.base_data, 0o600)
        self.instances = self.top / 'instances'
        self.state = self.instances / DEVICE / 'graphics-patch'
        self.pointer = self.g._default_path(self.root)
        self.preserved = 0

    def hook(self):
        self.preserved += 1
        self.assertEqual(self.base.read_bytes(), self.base_data)

    def provision(self):
        g, f = self.g, self.f
        path = self.work / 'tools/v3/fresh27-manifest.json'
        self.initial = f.install(self.root, self.work / 'parent-payload', path, self.top / 'original',
                                 self.instances, assert_preserved=self.hook, G=(g, self.source))['defaultAfter']
        self.prior_raw = self.pointer.read_bytes()
        self.assertEqual(g._default_manifest(self.root, self.base), self.parent)

    def run_pair(self, mode='install', registered=(), *, inheriting=frozenset()):
        return cpu.switch(self.f, self.g, self.root, self.owner, self.instances, registered,
                          self.work / 'payload', self.spec, mode=mode, preserve=self.hook,
                          initial=getattr(self, 'initial', None), inheriting=inheriting)

    def stopped_fixture(self):
        lease = {'instance_id': DEVICE, 'state': 'committed', 'instance_name': 'fixture',
                 'resource_tag': 'fixture', 'volume_name': 'fixture-data'}
        allocation = self.state.parent / 'allocation.json'
        cpu.write(allocation, cpu.encode(lease), 0o600)
        container = {'instance': DEVICE, 'id': 'e' * 64, 'owner': 'xenoid',
                     'name': '/xenoid-android-fixture', 'resource': 'fixture',
                     'running': False, 'pid': 0, 'mounts': [{'Destination': '/data',
                     'Type': 'volume', 'Name': 'fixture-data', 'Source': '/fixture/data'}]}
        return container, {'leases': {DEVICE: lease}}, allocation

    def test_explicit_stopped_inheritance_round_trip_without_instance_writes(self):
        self.provision()
        container, registry, allocation = self.stopped_fixture()
        prior = self.f.read(allocation, 65536)
        allowed = cpu.inheritors([container], registry, self.instances, self.f)
        self.assertIsInstance(allowed, frozenset)
        self.assertEqual(allowed, frozenset({DEVICE}))

        def verify(expected):
            self.assertEqual(self.g.manifest(self.root, state_path=self.state), expected)
            self.assertFalse(os.path.lexists(self.state))
            self.assertEqual(set(self.state.parent.iterdir()), {allocation})
            self.assertEqual(self.f.read(allocation, 65536), prior)

        verify(self.parent)
        with self.assertRaisesRegex(RuntimeError, 'unrecorded_instance'):
            self.run_pair(registered={DEVICE})
        verify(self.parent)
        for mode, expected in (('install', self.spec), ('rollback', self.parent)):
            result = self.run_pair(mode, registered={DEVICE}, inheriting=allowed)
            self.assertTrue(result['changed'])
            self.assertEqual(result['stoppedInheritors'], 1)
            self.assertIs(result['futureInstancesOnly'], False)
            verify(expected)
        self.assertEqual(self.pointer.read_bytes(), self.prior_raw)

    def test_stopped_inheritance_excludes_unverified_instances(self):
        container, registry, allocation = self.stopped_fixture()
        lease = registry['leases'][DEVICE]
        self.assertEqual(cpu.inheritors([container], registry, self.instances, self.f),
                         frozenset({DEVICE}))

        def excluded(owned, records):
            # Either reject the invalid inventory or omit the instance from eligibility.
            try:
                allowed = cpu.inheritors(owned, records, self.instances, self.f)
            except RuntimeError as err:
                self.assertRegex(str(err), '^cpu_pair_')
            else:
                self.assertEqual(allowed, frozenset())

        with self.subTest('running'):
            excluded([dict(container, running=True)], registry)
        with self.subTest('stopped with a live pid'):
            excluded([dict(container, pid=42)], registry)
        with self.subTest('missing owner'):
            excluded([], registry)
        with self.subTest('foreign owner'):
            excluded([dict(container, owner='other')], registry)
        with self.subTest('different resource'):
            excluded([dict(container, resource='other')], registry)
        with self.subTest('unknown lease'):
            excluded([container], {'leases': {}})
        with self.subTest('allocation differs from registry'):
            excluded([container], {'leases': {DEVICE: dict(lease, instance_name='other')}})
        for case, invalid, observed in (
                ('not committed', dict(lease, state='reserved'), container),
                ('instance ID mismatch', dict(lease, instance_id='b' + DEVICE[1:]), container),
                ('empty resource', dict(lease, resource_tag=''), dict(container, resource=''))):
            with self.subTest(case):
                allocation.write_bytes(cpu.encode(invalid))
                excluded([observed], {'leases': {DEVICE: invalid}})
        allocation.write_bytes(cpu.encode(lease))
        with self.subTest('existing empty graphics directory'):
            self.state.mkdir(mode=0o700)
            excluded([container], registry)

    def test_stopped_inheritance_requires_registration(self):
        self.provision()
        container, registry, _ = self.stopped_fixture()
        allowed = cpu.inheritors([container], registry, self.instances, self.f)
        with self.assertRaisesRegex(RuntimeError, '^cpu_pair_'):
            self.run_pair(registered=set(), inheriting=allowed)
        self.assertEqual(self.pointer.read_bytes(), self.prior_raw)
        self.assertFalse(os.path.lexists(self.state))

    def test_pinned_abi_and_real_pair(self):
        self.assertEqual(self.g.UPGRADE_LIBRARIES, cpu.LIBS)
        self.assertEqual(len(cpu.check_delta(self.parent, self.spec)), 27)
        for row in self.spec['files']:
            data = (self.work / 'payload' / row['path']).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), row['sha256'])
            if row['path'] not in cpu.LIBS:
                self.assertEqual(data, (self.work / 'parent-payload' / row['path']).read_bytes())

    def test_invalid_archive_and_descriptor(self):
        for bad in (PAIR[:100], PAIR[::-1]):
            with self.assertRaisesRegex(RuntimeError, 'pair_pin'):
                cpu.assemble(self.parent, SPEC, bad, self.top)
        with self.assertRaisesRegex(RuntimeError, 'candidate_pin'):
            cpu.assemble(self.parent, SPEC + b' ', PAIR, self.top)

    def test_fresh_rerun_rollback_and_reapply(self):
        self.provision()
        g = self.g
        self.assertTrue(self.run_pair()['changed'])
        self.assertEqual(g.manifest(self.root, state_path=self.state), self.spec)
        self.assertEqual(len(g.manifest(self.root)['files']), 25)
        before = self.f.pointer_snapshot(g, self.root)
        self.assertFalse(self.run_pair()['changed'])
        self.assertEqual(before, self.f.pointer_snapshot(g, self.root))
        self.assertTrue(self.run_pair('rollback')['changed'])
        self.assertEqual(self.pointer.read_bytes(), self.prior_raw)
        self.assertFalse(self.run_pair('rollback')['changed'])
        self.assertEqual(g.manifest(self.root, state_path=self.state), self.parent)
        self.assertTrue(g._payload(self.root, self.spec).exists())
        self.assertTrue(self.run_pair()['changed'])
        self.assertGreater(self.preserved, 7)

    def test_unrecorded_and_pending_instances_refused(self):
        self.provision()
        with self.assertRaisesRegex(RuntimeError, 'unrecorded_instance'):
            self.run_pair(registered={DEVICE})
        cpu.write(self.state / self.g.JOURNAL, b'{}', 0o600)
        with self.assertRaisesRegex(RuntimeError, 'pending_operation'):
            self.run_pair()
        self.assertEqual(self.pointer.read_bytes(), self.prior_raw)

    def test_protected_receipt_survives_and_new_receipt_survives_undo(self):
        self.provision()
        g = self.g
        def receipt(spec):
            return g.canonical({'schema': g.STATE_SCHEMA, 'files': spec['files'], 'patchId': spec['id'],
                'rootfsPath': 'fixture', 'baseImageId': 'sha256:' + '0'*64, 'rootfsUuid': DEVICE,
                'originalIdentity': {}, 'originalSha256': '0'*64, 'stagePath': '', 'backupPath': '',
                'stagedSha256': 'a'*64, 'appliedIdentity': {}, 'versionedManifestSha256': cpu.sha(g.canonical(spec))})
        cpu.write(self.state / g.RECEIPT, receipt(self.parent), 0o600)
        saved = self.f.existing_states(self.instances)
        self.run_pair(registered={DEVICE})
        self.assertEqual(saved, self.f.existing_states(self.instances))
        self.assertEqual(g.manifest(self.root, state_path=self.state), self.parent)
        new_state = self.instances / ('b' + DEVICE[1:]) / 'graphics-patch'
        cpu.write(new_state / g.RECEIPT, receipt(self.spec), 0o600)
        saved = self.f.existing_states(self.instances)
        self.run_pair('rollback')
        self.assertEqual(saved, self.f.existing_states(self.instances))
        self.assertEqual(g.manifest(self.root, state_path=new_state), self.spec)

    def test_fail_closed_after_pointer_replacement(self):
        self.provision()
        self.run_pair()
        self.g._write_bytes(self.pointer, self.pointer.read_bytes())
        with self.assertRaisesRegex(RuntimeError, 'owned_pointer_changed'):
            self.run_pair('rollback')

    def test_interrupt_resume_both_sides_of_swap(self):
        self.provision()
        replace = os.replace
        for direction, goal, crash_after in (('install', cpu.CURRENT, False), ('rollback', cpu.PREVIOUS, True)):
            def broken(a, b):
                if Path(b) == self.pointer:
                    if crash_after:
                        replace(a, b)
                    raise InterruptedError()
                return replace(a, b)
            with patch.object(os, 'replace', broken):
                with self.assertRaises(InterruptedError):
                    self.run_pair(direction)
            with self.assertRaisesRegex(RuntimeError, 'explicit_recovery_required'):
                self.run_pair()
            self.assertEqual(self.run_pair('recover')['patchId'], goal)
            self.assertEqual(self.g.manifest(self.root, state_path=self.state)['id'], goal)

    def test_no_owner_no_adoption(self):
        self.provision()
        self.initial = None
        with self.assertRaisesRegex(RuntimeError, 'unowned_default'):
            self.run_pair()

    def test_original_v4_entry_reused_including_check(self):
        self.assertEqual(self.v4.TAG, 'rootfs-graphics-addon-v4')
        args = types.SimpleNamespace(check=True, rollback_successor=False, mode='install')
        original = self.v4.transaction
        with patch.object(self.v4, 'main', side_effect=lambda a: a.release_sha256):
            self.assertEqual(cpu.execute(self.v4, self.f, self.spec, self.work, args), cpu.V4)
        self.assertIs(self.v4.transaction, original)

    def test_pinned_v4_check_is_offline(self):
        args = types.SimpleNamespace(check=True, rollback_successor=False, mode='install')
        with patch.object(cpu.subprocess, 'run', side_effect=AssertionError('unexpected host command')):
            result = cpu.execute(self.v4, self.f, self.spec, self.work, args)
        self.assertTrue(result['successorChecked'])
        self.assertFalse(result['defaultActivated'])
        self.assertFalse(result['runtimeCommandsExecuted'])

    def test_release_held_until_complete_evidence(self):
        builder = cpu.load(MODULE / 'build_release.py')
        with self.assertRaisesRegex(RuntimeError, 'partial_qualification'):
            builder.qualified(None, None, Path(__file__))
        held = {'schema': cpu.RELEASE, 'tag': cpu.TAG, 'previous': cpu.PREVIOUS,
                'patchId': cpu.CURRENT, 'manifest': cpu.MANIFEST, 'pair': list(cpu.PAIR),
                'program': cpu.sha(p.read_bytes()), 'sources': builder.SOURCES,
                'parent': cpu.V4, 'qualification': None}
        raw = cpu.encode(held)
        self.assertEqual(cpu.release(raw, cpu.sha(raw), True), held)
        with self.assertRaisesRegex(RuntimeError, 'release_held'):
            cpu.release(raw, cpu.sha(raw), False)
        with self.assertRaisesRegex(RuntimeError, 'release_pin'):
            cpu.release(raw+b' ', cpu.sha(raw), True)

    def test_prepared_pointer_not_adopted_if_replaced(self):
        self.provision()
        original = os.replace
        def crash(a, b):
            original(a, b)
            if Path(b) == self.pointer:
                raise InterruptedError()
        with patch.object(os, 'replace', crash):
            with self.assertRaises(InterruptedError):
                self.run_pair()
        self.g._write_bytes(self.pointer, self.pointer.read_bytes())
        with self.assertRaisesRegex(RuntimeError, 'installed_pointer'):
            self.run_pair('recover')



if __name__ == '__main__':
    unittest.main()
