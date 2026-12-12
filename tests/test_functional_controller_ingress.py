"""Finite real public source-layer transactions; no service or network calls."""
import ast
import hashlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / 'addons/rootfs-graphics'
HERE = ADDON / 'controller-update/functional'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


F = load('_functional_public_ingress', HERE / 'install-controller-functional-overlay.py')


class Service:
    def __init__(self, active=False):
        self.active = active; self.calls = []
    def state(self):
        return {'ActiveState': 'active' if self.active else 'inactive', 'MainPID': '123' if self.active else '0'}
    def start(self):
        self.calls.append('start'); self.active = True
    def stop(self):
        self.calls.append('stop'); self.active = False


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve(); self.root.chmod(0o700)
        self.controller = self.root / 'controller'; self.controller.mkdir(mode=0o700)
        self.private = self.root / 'history'; self.private.mkdir(mode=0o700)
        self.archive = self.private / 'third-layer'
        self.owner = os.geteuid(); self.layer = F.installer(self.owner)
        self.public = self.layer.patched((ADDON / 'controller-update/maintenance/device_scripts.py').read_bytes())
        self.write(self.controller / 'device_scripts.py', self.public, 0o644)
        self.write(self.controller / 'script_host.py', (ROOT / 'qa/script_host.py').read_bytes(), 0o755)
        self.write(self.controller / 'maintenance_tail.py', (ADDON / 'controller-update/maintenance/maintenance_tail.py').read_bytes(), 0o644)
        self.process = patch.object(F, 'process', side_effect=lambda pid: {'pid': pid, 'startTicks': 1})
        self.process.start(); self.addCleanup(self.process.stop)
    def write(self, path, raw, mode):
        path.write_bytes(raw); path.chmod(mode)
    def call(self, mode, **kw):
        return F.operate(self.controller, self.archive, mode=mode, owner=self.owner,
                         service=kw.pop('service', Service()), job_check=kw.pop('job_check', lambda: 0), **kw)
    def state(self):
        return json.loads((self.archive / 'state.json').read_bytes())
    def test_exact_public_two_stages_and_inverse_install_literal(self):
        original = load('_unchanged_public_coordinator', ADDON / 'controller-update/install-controller-addon.py')
        tail, sdk = original.load_layers(ADDON / 'controller-update', self.owner)
        self.assertEqual(sdk.AFTER_SHA, F.BEFORE)
        registry = (ADDON / 'sdk-compat/overlay_registry_v3.py').read_bytes()
        candidate = F.candidate(self.public, registry)
        self.assertEqual(candidate, (HERE / 'device_scripts.py').read_bytes())
        self.assertNotEqual(F.AFTER, '565fe2fdf0bdd4b63779c0cab27a0a2e3b7c13011c0a4412fc41822b738f49a7')
        value = next(ast.literal_eval(n.value) for n in ast.parse(candidate).body if isinstance(n, ast.Assign)
                     and any(isinstance(v, ast.Name) and v.id == 'INSTALL' for v in n.targets))
        self.assertIn(registry.decode(), value)
        self.assertIn("'script_host.py'", value)
        with self.assertRaisesRegex(RuntimeError, 'patch_inputs_changed'):
            F.candidate(self.public + b'\n', registry)
    def test_embedded_registry_normal_reader_retains_public_default_and_compatible_family(self):
        candidate = (HERE / 'device_scripts.py').read_bytes()
        install = next(ast.literal_eval(n.value) for n in ast.parse(candidate).body if isinstance(n, ast.Assign)
                       and any(isinstance(v, ast.Name) and v.id == 'INSTALL' for v in n.targets))
        registry = (ADDON / 'sdk-compat/overlay_registry_v3.py').read_bytes()
        prefix = '\nimport fcntl, json, os, stat, sys, tempfile\n'
        self.assertTrue(install.startswith(prefix + registry.decode()))
        namespace = {}; exec(compile(install[:len(prefix) + len(registry)], '<exact installed controller registry>', 'exec'), namespace)
        worker = (ADDON / 'sdk-compat/script_host.py').read_bytes()
        base = self.root / 'helpers'; base.mkdir(mode=0o700)
        retained = self.root / 'sdk-compat-overlays'; retained.mkdir(mode=0o700)
        manifests = [(ADDON / 'sdk-compat/manifest.json').read_bytes(),
                     (ADDON / 'functional-source/sdk/ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019').read_bytes()]
        for raw in manifests:
            value = json.loads(raw); pin = F.sha(raw)
            self.assertEqual(namespace['family'](pin)['native'], value['nativeManifestSha256'])
            package = retained / pin; package.mkdir(mode=0o700)
            self.write(package / 'manifest.json', raw, 0o600); self.write(package / 'script_host.py', worker, 0o755)
            self.write(base / '.sdk-compat-overlay.json', F.encoded({'schema': namespace['SDK_SCHEMA'], 'manifestSha256': pin}), 0o600)
            self.write(base / '.graphics-addon-overlay.json', F.encoded({'schema': namespace['SCHEMA'], 'nativeManifestSha256': value['nativeManifestSha256']}), 0o600)
            self.assertEqual(namespace['_sdk_package'](base, owner=self.owner), (worker, 0o755))
        self.write(base / '.sdk-compat-overlay.json', F.encoded({'schema': namespace['SDK_SCHEMA'], 'manifestSha256': 'a' * 64}), 0o600)
        with self.assertRaisesRegex(RuntimeError, 'sdk_manifest_pin_mismatch'):
            namespace['_sdk_package'](base, owner=self.owner)
    def test_protected_full9_metadata_is_not_adopted(self):
        self.call('apply')
        source = self.controller / 'device_scripts.py'; original_ref = F.read(source, self.owner)[1]
        protected = self.controller / 'script_host.py'; protected.chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, 'owner_scope_changed'):
            self.call('rollback')
        self.assertEqual(F.read(source, self.owner)[1], original_ref)
        protected.chmod(0o755)
        # Restoring content/mode still changes full9 and cannot repair ownership.
        with self.assertRaisesRegex(RuntimeError, 'owner_scope_changed'):
            self.call('rollback')
    def test_check_is_observational_and_apply_undo_preserve_original_algorithm(self):
        before = F.read(self.controller / 'device_scripts.py', self.owner)[1]
        service = Service(True)
        checked = self.call('check', service=service)
        self.assertTrue(checked['wouldChange']); self.assertFalse(checked['runtimeMigrationQualified'])
        self.assertFalse(self.archive.exists()); self.assertEqual(service.calls, [])
        result = self.call('apply', service=service, restart=True)
        self.assertEqual(result['sourceRef']['sha256'], F.AFTER)
        self.assertEqual(service.calls, ['stop', 'start'])
        self.assertEqual((self.archive / 'before-device_scripts.py').read_bytes(), self.public)
        self.assertEqual((self.archive / 'original-sdk-owner/original-device_scripts.py').read_bytes(), self.public)
        self.assertNotEqual(before['full9'][1], result['sourceRef']['full9'][1])
        self.assertFalse(result['databaseChanged']); self.assertFalse(result['deviceStateChanged'])
        self.assertFalse(result['sourceFamilyOrSdkBindingChanged'])
        self.assertTrue(self.call('apply')['reused'])
        result = self.call('rollback', service=service, restart=True)
        self.assertEqual((self.controller / 'device_scripts.py').read_bytes(), self.public)
        self.assertEqual(result['sourceRef']['sha256'], F.BEFORE)
        self.assertEqual(self.state()['phase'], 'rolled-back')
        self.assertTrue(self.call('rollback')['reused'])
        with self.assertRaisesRegex(RuntimeError, 'owner_cannot_be_replayed'):
            self.call('apply')
    def test_foreign_same_bytes_and_protected_metadata_refuse_undo(self):
        self.call('apply')
        source = self.controller / 'device_scripts.py'; raw = source.read_bytes()
        temp = self.controller / 'foreign'; self.write(temp, raw, 0o644); os.replace(temp, source)
        with self.assertRaisesRegex(RuntimeError, 'foreign_same_bytes_or_metadata_changed'):
            self.call('rollback')
        self.assertEqual(source.read_bytes(), raw)
        # A fresh independent owner also refuses an already-target source.
        with self.assertRaisesRegex(RuntimeError, 'new_apply_before_required'):
            F.operate(self.controller, self.private / 'unrelated', mode='apply', owner=self.owner,
                      service=Service(), job_check=lambda: 0)
    def test_partial_original_restoration_requires_closed_explicit_recovery(self):
        def fault(phase):
            if phase == 'source-published':
                raise RuntimeError('controlled failure after original source publication')
        with self.assertRaisesRegex(RuntimeError, 'controlled failure'):
            self.call('apply', fault=fault)
        self.assertEqual((self.controller / 'device_scripts.py').read_bytes(), self.public)
        self.assertEqual(self.state()['phase'], 'partial')
        with self.assertRaisesRegex(RuntimeError, 'partial_requires_explicit_recovery'):
            self.call('apply')
        with self.assertRaisesRegex(RuntimeError, 'partial_owner_still_live'):
            self.call('recover')
        with patch.object(F, 'process', side_effect=lambda pid: {'pid': pid, 'startTicks': 2}):
            recovered = self.call('recover')
        self.assertEqual(recovered['sourceRef']['sha256'], F.BEFORE)
        self.assertEqual(self.state()['phase'], 'rolled-back')
        self.assertTrue((self.archive / 'event-0001.json').exists())
    def test_original_journal_samebytes_replacement_and_concurrent_inode_owner_refuse(self):
        fd = os.open(self.controller / 'device_scripts.py', os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.call('apply')
            self.assertFalse((self.archive / 'intent.json').exists())
        finally:
            os.close(fd)
        self.call('apply')
        source_ref = F.read(self.controller / 'device_scripts.py', self.owner)[1]
        journal = self.archive / 'original-sdk-owner/operation.json'
        foreign = journal.parent / 'foreign-journal'; self.write(foreign, journal.read_bytes(), 0o600)
        os.replace(foreign, journal)
        with self.assertRaisesRegex(RuntimeError, 'physical_preimage_changed'):
            self.call('rollback')
        self.assertEqual(F.read(self.controller / 'device_scripts.py', self.owner)[1], source_ref)
    def test_directory_owner_stays_locked_after_rollback_renames_before_inode(self):
        self.call('apply')
        seen = []
        def fault(phase):
            if phase == 'owned-source-written':
                self.assertEqual(F.sha((self.controller / 'device_scripts.py').read_bytes()), F.BEFORE)
                with self.assertRaises(BlockingIOError):
                    F.operate(self.controller, self.private / 'second-owner', mode='apply',
                              owner=self.owner, service=Service(), job_check=lambda: 0)
                seen.append(phase)
        self.call('rollback', fault=fault)
        self.assertEqual(seen, ['owned-source-written'])
        self.assertFalse((self.private / 'second-owner/intent.json').exists())
        # Closing the first directory owner permits a genuinely fresh owner.
        result = F.operate(self.controller, self.private / 'second-owner', mode='apply',
                           owner=self.owner, service=Service(), job_check=lambda: 0)
        self.assertEqual(result['sourceRef']['sha256'], F.AFTER)
    def test_abrupt_exit_after_owned_publication_has_explicit_closed_owner_recovery(self):
        pid = os.fork()
        if pid == 0:
            def crash(phase):
                if phase == 'owned-source-written':
                    os._exit(23)
            try:
                self.call('apply', fault=crash)
            finally:
                os._exit(99)
        _, status = os.waitpid(pid, 0)
        self.assertTrue(os.WIFEXITED(status)); self.assertEqual(os.WEXITSTATUS(status), 23)
        self.assertEqual(self.state()['phase'], 'source-written')
        self.assertEqual(F.sha((self.controller / 'device_scripts.py').read_bytes()), F.AFTER)
        with self.assertRaisesRegex(RuntimeError, 'partial_requires_explicit_recovery'):
            self.call('apply')
        with patch.object(F, 'process', side_effect=lambda selected: None if selected == pid else {'pid': selected, 'startTicks': 2}):
            result = self.call('recover')
        self.assertEqual(result['sourceRef']['sha256'], F.BEFORE)
        self.assertEqual((self.controller / 'device_scripts.py').read_bytes(), self.public)
        self.assertEqual(self.state()['phase'], 'rolled-back')
    def test_running_jobs_symlink_hardlink_and_changed_modes_refuse(self):
        with self.assertRaisesRegex(RuntimeError, 'panel_jobs_active'):
            self.call('apply', job_check=lambda: 1)
        self.assertEqual((self.controller / 'device_scripts.py').read_bytes(), self.public)
        with self.assertRaisesRegex(RuntimeError, 'partial_requires_explicit_recovery'):
            self.call('apply')
        source = self.controller / 'device_scripts.py'
        source.chmod(0o666)
        with self.assertRaisesRegex(RuntimeError, 'untrusted_file'):
            self.call('check')
        source.chmod(0o644); os.link(source, self.controller / 'alias')
        with self.assertRaisesRegex(RuntimeError, 'untrusted_file'):
            self.call('check')
    def test_changed_protected_source_and_held_active_controller_refuse(self):
        service = Service(True)
        with self.assertRaisesRegex(RuntimeError, 'controller_must_be_quiescent'):
            self.call('apply', service=service)
        self.assertEqual(service.calls, [])
        self.assertEqual((self.controller / 'device_scripts.py').read_bytes(), self.public)
        self.write(self.controller / 'script_host.py', b'foreign SDK', 0o755)
        with self.assertRaisesRegex(RuntimeError, 'protected_source_changed'):
            self.call('check')


if __name__ == '__main__':
    unittest.main()
