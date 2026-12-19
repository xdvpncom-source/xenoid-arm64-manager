"""Exercise reversible controller deployment without services, networking or Android."""
from contextlib import closing
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, call, patch


SOURCE = Path(__file__).resolve().parents[1] / 'addons/apk-native-recovery/deploy.py'
SPEC = importlib.util.spec_from_file_location('apk_native_recovery_deploy', SOURCE)
deploy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy)


class ControllerDeploy(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.stage, self.panel = root / 'stage', root / 'release'
        self.stage.mkdir(mode=0o755)
        self.panel.mkdir(mode=0o755)
        current = root / 'current'
        current.symlink_to(self.panel, target_is_directory=True)
        self.base = {'jobs.py': b'base=3\n'}
        self.routing, self.controller, self.probe = b'routing=1\n', b'controller=1\n', b'probe=1\n'
        self.new = {'jobs.py': b'changed=3\n',
                    'panel_apk_install_mode_' + deploy.sha(self.routing) + '.py': self.routing,
                    'panel_apk_native_recovery_' + deploy.sha(self.controller) + '.py': self.controller}
        self.pins = {name: deploy.sha(raw) for name, raw in self.base.items()}
        for name, raw in self.base.items():
            (self.panel / name).write_bytes(raw)
        for name, raw in [('routing.py', self.routing), ('controller.py', self.controller), ('probe.py', self.probe)]:
            (self.stage / name).write_bytes(raw)
        self.dependencies = {
            'panel_apk_recovery_' + 'a' * 64 + '.py': b'recovery=1\n',
            'panel_apk_install_mode_' + 'b' * 64 + '.py': b'prior=1\n',
            'apk_replacement.py': b'replacement=1\n',
        }
        self.dependency_pins = {name: deploy.sha(raw) for name, raw in self.dependencies.items()}
        for name, raw in self.dependencies.items():
            (self.panel / name).write_bytes(raw)
        self.db = root / 'fleet.sqlite3'
        self.sql("""
            CREATE TABLE jobs(status TEXT);
            CREATE TABLE device_script_runs(phase TEXT);
            CREATE TABLE device_script_shared(enabled INTEGER);
            INSERT INTO jobs VALUES ('succeeded');
            INSERT INTO device_script_runs VALUES ('running');
            INSERT INTO device_script_shared VALUES (1);
        """)
        self.control, self.health = Mock(), Mock()
        patcher = patch.multiple(deploy, STAGE=self.stage, CURRENT=current, DATABASE=self.db,
                                 ROUTING_SOURCE=self.stage / 'routing.py', control=self.control,
                                 health=self.health, load_patch=lambda: (
                                     dict(PINNED=self.pins, DEPENDENCIES=self.dependency_pins,
                                          render=self.render), b'patch source\n'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.history = self.panel / '.apk-native-recovery-history'

    def render(self, bases, controller_source, probe_source, routing_source):
        self.assertEqual(bases, self.base)
        self.assertEqual(controller_source, self.controller)
        self.assertEqual(probe_source, self.probe)
        self.assertEqual(routing_source, self.routing)
        return dict(self.new)

    def sql(self, statement):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(statement)

    def assert_original(self):
        for name, raw in self.base.items():
            self.assertEqual((self.panel / name).read_bytes(), raw)
        for name, raw in self.dependencies.items():
            self.assertEqual((self.panel / name).read_bytes(), raw)

    def test_check_apply_and_rollback_are_idempotent_with_active_loops(self):
        before = self.db.read_bytes()
        checked = deploy.deploy('check')
        self.assertFalse(checked['current'] or checked['changed'] or checked['busy'])
        self.assertFalse(self.history.exists())
        self.assert_original()
        applied = deploy.deploy('apply')
        self.assertTrue(applied['current'] and applied['changed'])
        for name, raw in self.new.items():
            self.assertEqual((self.panel / name).read_bytes(), raw)
        manifest = json.loads(next(self.history.glob('manifest-*.json')).read_text())
        self.assertEqual(manifest['baseline'], self.pins)
        for name, raw in self.base.items():
            backup = self.history / (deploy.sha(raw) + '.before')
            self.assertEqual(backup.read_bytes(), raw)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertTrue(deploy.deploy('check')['current'])
        self.assertFalse(deploy.deploy('apply')['changed'])
        self.assertTrue(deploy.deploy('rollback')['changed'])
        self.assertFalse(deploy.deploy('rollback')['changed'])
        self.assert_original()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')] * 2)

    def test_active_control_jobs_block_before_service_stop(self):
        for status in ('queued', 'running'):
            with self.subTest(status=status):
                self.sql(f"UPDATE jobs SET status='{status}'")
                self.assertTrue(deploy.deploy('check')['busy'])
                with self.assertRaisesRegex(RuntimeError, 'controller_busy'):
                    deploy.deploy('apply')
                self.assert_original()
                self.assertFalse(self.history.exists())
                self.control.assert_not_called()

    def test_jobs_admitted_before_stop_are_rechecked(self):
        def admitted(action):
            if action == 'stop':
                self.sql("UPDATE jobs SET status='running'")
        self.control.side_effect = admitted
        with self.assertRaisesRegex(RuntimeError, 'controller_busy'):
            deploy.deploy('apply')
        self.assert_original()
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')])

    def test_every_mid_write_failure_restores_even_after_atomic_replace(self):
        publish = deploy.publish
        for name in ('jobs.py',):
            with self.subTest(name=name):
                did_fail = []
                def fail_after_replace(path, raw, **kwargs):
                    publish(path, raw, **kwargs)
                    if path == self.panel / name and raw == self.new[name] and not did_fail:
                        did_fail.append(True)
                        raise OSError('injected_after_replace')
                with patch.object(deploy, 'publish', side_effect=fail_after_replace):
                    with self.assertRaisesRegex(OSError, 'injected_after_replace'):
                        deploy.deploy('apply')
                self.assertTrue(did_fail)
                self.assert_original()
                self.assertEqual(self.control.call_args_list[-2:], [call('stop'), call('start')])

    def test_failed_health_restores_original_before_restarting(self):
        self.health.side_effect = [None, RuntimeError('failed_health'), None]
        with self.assertRaisesRegex(RuntimeError, 'failed_health'):
            deploy.deploy('apply')
        self.assert_original()
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')] * 2)

    def test_failed_rollback_restores_previously_installed_version(self):
        deploy.deploy('apply')
        self.health.side_effect = [None, RuntimeError('failed_health'), None]
        with self.assertRaisesRegex(RuntimeError, 'failed_health'):
            deploy.deploy('rollback')
        for name, raw in self.new.items():
            self.assertEqual((self.panel / name).read_bytes(), raw)

    def test_source_history_and_dependency_drift_are_rejected(self):
        deploy.deploy('apply')
        self.control.reset_mock()
        changed = [self.panel / 'jobs.py', next(self.history.glob('manifest-*.json')),
                   self.history / (self.pins['jobs.py'] + '.before')]
        changed.extend(self.panel / name for name in self.dependencies)
        changed.extend(self.panel / name for name in self.new if name not in self.base)
        for path in changed:
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b'\n# drift\n')
                with self.assertRaises(RuntimeError):
                    deploy.deploy('rollback')
                path.write_bytes(original)
        self.control.assert_not_called()

    def test_missing_database_does_not_create_one(self):
        self.db.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            deploy.deploy('apply')
        self.assertFalse(self.db.exists() or self.history.exists())
        self.assert_original()
        self.control.assert_not_called()

    def test_concurrent_deployment_and_cached_python_are_rejected(self):
        fd = os.open(self.panel, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                deploy.deploy('apply')
        finally:
            os.close(fd)
        cache = self.panel / '__pycache__'
        cache.mkdir()
        (cache / 'jobs.cpython-311.pyc').write_bytes(b'old')
        with self.assertRaisesRegex(RuntimeError, 'unexpected_cached_code'):
            deploy.deploy('apply')
        self.control.assert_not_called()

    def install_legacy_fixture(self):
        legacy = b'legacy_jobs=1\n'
        modules = {}
        for prefix, raw in (('native_recovery', b'legacy_native=1\n'),
                            ('install_mode', b'legacy_route=1\n')):
            name = 'panel_apk_' + prefix + '_' + deploy.sha(raw) + '.py'
            modules[name] = raw
            (self.panel / name).write_bytes(raw)
        self.history.mkdir(mode=0o700)
        for name, digest in self.pins.items():
            backup = self.history / (digest + '.before')
            backup.write_bytes(self.base[name])
            backup.chmod(0o600)
        prior = json.dumps({'version': 1, 'baseline': self.pins,
                            'dependencies': self.dependency_pins,
                            'target': {'jobs.py': deploy.sha(legacy), **{
                                name: deploy.sha(raw) for name, raw in modules.items()}}},
                           sort_keys=True, separators=(',', ':')).encode() + b'\n'
        manifest_path = self.history / 'manifest.json'
        manifest_path.write_bytes(prior)
        manifest_path.chmod(0o600)
        (self.panel / 'jobs.py').write_bytes(legacy)
        constants = patch.multiple(deploy, PREVIOUS_MANIFEST_SHA=deploy.sha(prior),
                                   PREVIOUS_JOBS_SHA=deploy.sha(legacy))
        constants.start()
        self.addCleanup(constants.stop)
        return legacy, prior, modules

    def test_pinned_legacy_upgrade_preserves_prior_manifest_and_rolls_back_to_baseline(self):
        legacy, prior, _ = self.install_legacy_fixture()
        checked = deploy.deploy('check')
        self.assertTrue(checked['previous'])
        self.assertFalse(checked['current'] or checked['changed'])
        self.assertEqual(list(self.history.glob('manifest-*.json')), [])
        applied = deploy.deploy('apply')
        self.assertTrue(applied['changed'] and applied['current'])
        self.assertFalse(applied['previous'])
        self.assertEqual((self.panel / 'jobs.py').read_bytes(), self.new['jobs.py'])
        self.assertEqual((self.history / 'manifest.json').read_bytes(), prior)
        version2 = next(self.history.glob('manifest-*.json'))
        self.assertEqual(json.loads(version2.read_bytes())['version'], 2)
        self.assertEqual(version2.name, 'manifest-' + deploy.sha(version2.read_bytes()) + '.json')
        self.assertFalse(deploy.deploy('apply')['changed'])
        self.assertTrue(deploy.deploy('rollback')['changed'])
        self.assert_original()
        self.assertNotEqual((self.panel / 'jobs.py').read_bytes(), legacy)
        self.assertEqual((self.history / 'manifest.json').read_bytes(), prior)

    def test_failed_upgrade_restores_observed_legacy_jobs(self):
        legacy, prior, _ = self.install_legacy_fixture()
        publish = deploy.publish
        failed = []
        def fail_after_replace(path, raw, **kwargs):
            publish(path, raw, **kwargs)
            if path == self.panel / 'jobs.py' and raw == self.new['jobs.py'] and not failed:
                failed.append(True)
                raise OSError('injected_upgrade_failure')
        with patch.object(deploy, 'publish', side_effect=fail_after_replace):
            with self.assertRaisesRegex(OSError, 'injected_upgrade_failure'):
                deploy.deploy('apply')
        self.assertEqual((self.panel / 'jobs.py').read_bytes(), legacy)
        self.assertEqual((self.history / 'manifest.json').read_bytes(), prior)
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')])
        self.assertTrue(deploy.deploy('check')['previous'])

    def test_legacy_manifest_artifact_and_dependency_tampering_blocks_upgrade(self):
        legacy, prior, modules = self.install_legacy_fixture()
        paths = [self.history / 'manifest.json']
        paths.extend(self.panel / name for name in modules)
        paths.extend(self.panel / name for name in self.dependencies)
        for path in paths:
            original = path.read_bytes()
            with self.subTest(path=path):
                path.write_bytes(original + b'# tampered\n')
                with self.assertRaises(RuntimeError):
                    deploy.deploy('apply')
                self.assertEqual((self.panel / 'jobs.py').read_bytes(), legacy)
                path.write_bytes(original)
        self.assertEqual((self.history / 'manifest.json').read_bytes(), prior)
        self.control.assert_not_called()

    def install_known_v2_fixture(self, keep_v1=True):
        _, v1, _ = self.install_legacy_fixture()
        previous_jobs = b'reviewed_v2_jobs=1\n'
        modules = {}
        for prefix, raw in (('native_recovery', b'reviewed_v2_native=1\n'),
                            ('install_mode', b'reviewed_v2_route=1\n')):
            name = 'panel_apk_' + prefix + '_' + deploy.sha(raw) + '.py'
            modules[name] = raw
            (self.panel / name).write_bytes(raw)
        prior = json.dumps({'version': 2, 'baseline': self.pins,
                            'dependencies': self.dependency_pins,
                            'target': {'jobs.py': deploy.sha(previous_jobs), **{
                                name: deploy.sha(raw) for name, raw in modules.items()}}},
                           sort_keys=True, separators=(',', ':')).encode() + b'\n'
        manifest_path = self.history / ('manifest-' + deploy.sha(prior) + '.json')
        manifest_path.write_bytes(prior)
        manifest_path.chmod(0o600)
        (self.panel / 'jobs.py').write_bytes(previous_jobs)
        constants = patch.multiple(deploy, PREVIOUS_V2_MANIFEST_SHA=deploy.sha(prior),
                                   PREVIOUS_V2_JOBS_SHA=deploy.sha(previous_jobs))
        constants.start()
        self.addCleanup(constants.stop)
        if not keep_v1:
            (self.history / 'manifest.json').unlink()
        return previous_jobs, manifest_path, prior, v1, modules

    def test_known_v2_upgrade_preserves_both_prior_manifests(self):
        previous_jobs, prior_path, prior, v1, _ = self.install_known_v2_fixture()
        self.assertTrue(deploy.deploy('check')['previous'])
        applied = deploy.deploy('apply')
        self.assertTrue(applied['changed'] and applied['current'])
        self.assertFalse(applied['previous'])
        self.assertEqual((self.panel / 'jobs.py').read_bytes(), self.new['jobs.py'])
        self.assertEqual(prior_path.read_bytes(), prior)
        self.assertEqual((self.history / 'manifest.json').read_bytes(), v1)
        self.assertEqual(len(list(self.history.glob('manifest-*.json'))), 2)
        self.assertFalse(deploy.deploy('apply')['changed'])
        self.assertTrue(deploy.deploy('rollback')['changed'])
        self.assert_original()
        self.assertNotEqual((self.panel / 'jobs.py').read_bytes(), previous_jobs)
        self.assertEqual(prior_path.read_bytes(), prior)

    def test_known_v2_upgrade_also_accepts_absent_v1_history(self):
        _, prior_path, prior, _, _ = self.install_known_v2_fixture(keep_v1=False)
        self.assertTrue(deploy.deploy('check')['previous'])
        self.assertTrue(deploy.deploy('apply')['current'])
        self.assertEqual(prior_path.read_bytes(), prior)
        self.assertFalse((self.history / 'manifest.json').exists())

    def test_failed_upgrade_restores_observed_known_v2_jobs(self):
        previous_jobs, prior_path, prior, v1, _ = self.install_known_v2_fixture()
        self.health.side_effect = [None, RuntimeError('failed_upgrade_health'), None]
        with self.assertRaisesRegex(RuntimeError, 'failed_upgrade_health'):
            deploy.deploy('apply')
        self.assertEqual((self.panel / 'jobs.py').read_bytes(), previous_jobs)
        self.assertEqual(prior_path.read_bytes(), prior)
        self.assertEqual((self.history / 'manifest.json').read_bytes(), v1)
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')] * 2)
        self.health.side_effect = None
        self.assertTrue(deploy.deploy('check')['previous'])

    def test_tampered_known_v2_manifest_or_module_blocks_upgrade(self):
        previous_jobs, prior_path, prior, _, modules = self.install_known_v2_fixture()
        for path in [prior_path, *(self.panel / name for name in modules)]:
            original = path.read_bytes()
            with self.subTest(path=path):
                path.write_bytes(original + b'# tampered\n')
                with self.assertRaises(RuntimeError):
                    deploy.deploy('apply')
                self.assertEqual((self.panel / 'jobs.py').read_bytes(), previous_jobs)
                path.write_bytes(original)
        self.assertEqual(prior_path.read_bytes(), prior)
        self.control.assert_not_called()

    def test_arbitrary_unpinned_v2_manifest_is_not_an_upgrade_candidate(self):
        _, prior_path, prior, _, _ = self.install_known_v2_fixture(keep_v1=False)
        with patch.object(deploy, 'PREVIOUS_V2_MANIFEST_SHA', 'f' * 64):
            with self.assertRaisesRegex(RuntimeError, 'missing_history'):
                deploy.deploy('apply')
        self.assertEqual(prior_path.read_bytes(), prior)
        self.control.assert_not_called()


if __name__ == '__main__':
    unittest.main()
