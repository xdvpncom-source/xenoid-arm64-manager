"""Exercise installer update packaging and rollback without external services."""
import contextlib
import ast
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / 'addons' / 'apk-installer-consistency'


def load(name):
    spec = importlib.util.spec_from_file_location('installer_consistency_' + name, ADDON / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load('build')
deployer = load('deploy')
sha = lambda raw: hashlib.sha256(raw).hexdigest()


class InstallerDeployment(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.panel = self.root / 'panel'
        self.panel.mkdir()
        self.stage = self.root / 'stage'
        self.addon = self.root / 'addons' / 'apk-installer-consistency'
        self.addon.mkdir(parents=True)
        (self.addon / 'installer.py').write_text(
            'from __SESSION_MODULE__ import inspect_sessions\n'
            'def install(*args):\n    return {}, True\n'
            'def manifest_package(*args):\n    return "org.example.vpn"\n')
        (self.addon / 'sessions.py').write_text('def inspect_sessions(*args):\n    return []\n')
        (self.addon / 'deploy.py').write_bytes((ADDON / 'deploy.py').read_bytes())
        for name in ('apk-recovery', 'apk-native-recovery'):
            (self.addon.parent / name).mkdir()
        (self.addon.parent / 'apk-recovery' / 'controller.py').write_text('def install(*args):\n    return None\n')
        (self.addon.parent / 'apk-recovery' / 'device.py').write_text('def run(*args):\n    return None\n')
        (self.addon.parent / 'apk-native-recovery' / 'controller.py').write_text(
            'from __APK_RECOVERY_MODULE__ import install\n')
        (self.addon.parent / 'apk-native-recovery' / 'probe.py').write_text('def inspect(*args):\n    return {}\n')
        (self.addon.parent / 'apk-native-recovery' / 'routing.py').write_text(
            'from __APK_RECOVERY_MODULE__ import install\n')
        self.originals = {
            'jobs.py': (
                f'from {builder.OLD_ROUTER} import install\n'
                'def job():\n'
                '    if True:\n'
                '        if True:\n'
                '            if True:\n'
                '                if True:\n'
                '                    if True:\n'
                '                        proof, verified = upstream_panel.install_apk(\n'
                '                            ssh, device_id, identity, target, new_apk, live_devices)\n').encode(),
            'upstream_panel.py': b'def install_apk(*args):\n    return {"old": True}, True\n\ndef other():\n    return 42\n',
        }
        for name, raw in self.originals.items():
            (self.panel / name).write_bytes(raw)
            (self.panel / name).chmod(0o644)
        self.baseline = {name: sha(raw) for name, raw in self.originals.items()}
        self.enterContext(patch.object(builder, 'ROOT', self.addon))
        self.enterContext(patch.object(builder, 'BASELINE', self.baseline))
        self.database = self.root / 'fleet.sqlite3'
        with contextlib.closing(sqlite3.connect(self.database)) as db:
            db.execute('create table jobs(id integer primary key, status text)')
            db.commit()
        self.enterContext(patch.object(deployer, 'CURRENT', self.panel))
        self.enterContext(patch.object(deployer, 'DATABASE', self.database))
        self.enterContext(patch.object(deployer, 'STAGE', self.stage))
        self.service = self.enterContext(patch.object(deployer, 'service'))
        self.health = self.enterContext(patch.object(deployer, 'health'))
        # The production directory is root-owned. Emulate only that directory's
        # owner metadata while preserving real permissions and file owners.
        original_stat = Path.stat
        panel = self.panel
        def panel_stat(path, *args, **kwargs):
            result = original_stat(path, *args, **kwargs)
            if path == panel:
                values = list(result)
                values[4] = 0
                return os.stat_result(values)
            return result
        self.enterContext(patch.object(Path, 'stat', panel_stat))
        self.build()

    def build(self):
        with contextlib.redirect_stdout(io.StringIO()):
            builder.build(self.panel, self.stage)
        self.manifest = json.loads((self.stage / 'manifest.json').read_text())

    def current_bytes(self):
        return {name: (self.panel / name).read_bytes() for name in self.originals}

    def assert_original(self):
        self.assertEqual(self.current_bytes(), self.originals)

    def add_busy_job(self):
        with contextlib.closing(sqlite3.connect(self.database)) as db:
            db.execute("insert into jobs(status) values ('running')")
            db.commit()

    def test_build_wires_content_addressed_modules_and_preserves_other_code(self):
        targets = self.manifest['target']
        self.assertEqual(len(targets), 7)
        self.assertEqual(self.manifest['baseline'], self.baseline)
        for name, digest in targets.items():
            raw = (self.stage / name).read_bytes()
            self.assertEqual(sha(raw), digest)
            compile(raw, name, 'exec')
            if name.startswith('panel_'):
                self.assertTrue(name.endswith(digest + '.py'))
        jobs = (self.stage / 'jobs.py').read_text()
        self.assertNotIn(builder.OLD_ROUTER, jobs)
        self.assertIn('manifest_package(parameters[\'source\'], new_apk)', jobs)
        self.assertIn('installer=com.android.vending', jobs)
        self.assertEqual(jobs.count('def can_restart():'), 1)
        self.assertEqual(jobs.count("selected_apk['_can_restart'] = can_restart"), 1)
        self.assertIn("WHERE host_id=? AND device_id=? AND phase<>'done')", jobs)
        upstream = (self.stage / 'upstream_panel.py').read_text()
        self.assertIn('def other():\n    return 42', upstream)
        self.assertIn('return install(ssh, device_id, identity, target, expected, inventory)', upstream)
        sessions = next(name[:-3] for name in targets if name.startswith('panel_apk_install_sessions_'))
        helper = next(name for name in targets if name.startswith('panel_apk_installer_'))
        self.assertIn('from ' + sessions + ' import inspect_sessions', (self.stage / helper).read_text())
        self.assertNotIn('__SESSION_MODULE__', (self.stage / helper).read_text())

    def test_build_updates_installed_v1_without_repeating_manifest_wiring(self):
        installed = {
            'jobs.py': self.originals['jobs.py'].replace(
                builder.OLD_ROUTER.encode(), builder.INSTALLED_ROUTER.encode()).replace(
                b'                        proof, verified = upstream_panel.install_apk(\n'
                b'                            ssh, device_id, identity, target, new_apk, live_devices)',
                (f'                        from {builder.INSTALLED_HELPER} import manifest_package\n'
                 "                        selected_apk = {**new_apk, 'package': manifest_package(parameters['source'], new_apk)}\n"
                 '                        proof, verified = upstream_panel.install_apk(\n'
                 '                            ssh, device_id, identity, target, selected_apk, live_devices)').encode()),
            'upstream_panel.py': (
                'def install_apk(ssh, device_id, identity, target, expected, inventory):\n'
                f'    from {builder.INSTALLED_HELPER} import install\n'
                '    return install(ssh, device_id, identity, target, expected, inventory)\n\n'
                'def other():\n    return 42\n'
            ).encode(),
        }
        for name, raw in installed.items():
            (self.panel / name).write_bytes(raw)
        predecessor = {name: sha(raw) for name, raw in installed.items()}
        with patch.object(builder, 'INSTALLED_BASELINE', predecessor):
            self.build()
        targets = self.manifest['target']
        self.assertEqual(self.manifest['baseline'], predecessor)
        self.assertEqual(len(targets), 7)
        jobs = (self.stage / 'jobs.py').read_text()
        self.assertNotIn(builder.INSTALLED_ROUTER, jobs)
        self.assertNotIn(builder.INSTALLED_HELPER, jobs)
        self.assertEqual(jobs.count('import manifest_package'), 1)
        self.assertEqual(jobs.count('selected_apk ='), 1)
        self.assertEqual(jobs.count('def can_restart():'), 1)
        self.assertEqual(jobs.count("selected_apk['_can_restart'] = can_restart"), 1)
        self.assertIn('target, selected_apk, live_devices)', jobs)
        self.assertIn('def other():\n    return 42', (self.stage / 'upstream_panel.py').read_text())

    def test_restart_callback_queries_only_the_target_device(self):
        jobs = ast.parse((self.stage / 'jobs.py').read_text())
        guard = next(node for node in ast.walk(jobs)
                     if isinstance(node, ast.FunctionDef) and node.name == 'can_restart')
        with contextlib.closing(sqlite3.connect(':memory:')) as db:
            db.execute('create table device_script_runs(host_id int, device_id int, phase text)')
            db.execute("insert into device_script_runs values (7, 2, 'running')")
            db.execute("insert into device_script_runs values (3, 5, 'running')")
            db.execute("insert into device_script_runs values (3, 2, 'done')")
            class Storage:
                def connection(self):
                    return contextlib.nullcontext(db)
            class Jobs:
                storage = Storage()
            namespace = {'self': Jobs(), 'host_id': 3, 'device_id': 2}
            exec(compile(ast.Module(body=[guard], type_ignores=[]), '<restart-guard>', 'exec'), namespace)
            self.assertTrue(namespace['can_restart']())
            db.execute("insert into device_script_runs values (3, 2, 'tracking')")
            self.assertFalse(namespace['can_restart']())

    def test_build_updates_v2_and_preserves_single_restart_and_log_callbacks(self):
        targets = self.manifest['target']
        old_helper = next(name[:-3] for name in targets if name.startswith('panel_apk_installer_'))
        old_router = next(name[:-3] for name in targets if name.startswith('panel_apk_install_mode_'))
        installed = {
            name: (self.stage / name).read_bytes().replace(
                old_helper.encode(), builder.V2_HELPER.encode()).replace(
                old_router.encode(), builder.V2_ROUTER.encode())
            for name in self.originals
        }
        for name, raw in installed.items():
            (self.panel / name).write_bytes(raw)
        predecessor = {name: sha(raw) for name, raw in installed.items()}
        with patch.object(builder, 'V2_BASELINE', predecessor):
            self.build()
        self.assertEqual(self.manifest['baseline'], predecessor)
        self.assertEqual(len(self.manifest['target']), 7)
        jobs = (self.stage / 'jobs.py').read_text()
        self.assertNotIn(builder.V2_HELPER, jobs)
        self.assertNotIn(builder.V2_ROUTER, jobs)
        self.assertEqual(jobs.count('import manifest_package'), 1)
        self.assertEqual(jobs.count('selected_apk ='), 1)
        self.assertEqual(jobs.count('def can_restart():'), 1)
        self.assertEqual(jobs.count("selected_apk['_can_restart'] = can_restart"), 1)
        self.assertEqual(jobs.count("selected_apk['_log'] = lambda message: log.write("), 1)
        new_helper = next(name[:-3] for name in self.manifest['target']
                          if name.startswith('panel_apk_installer_'))
        self.assertIn('from ' + new_helper + ' import manifest_package', jobs)
        upstream = (self.stage / 'upstream_panel.py').read_text()
        self.assertIn('from ' + new_helper + ' import install', upstream)
        self.assertIn('def other():\n    return 42', upstream)

    def test_build_rejects_changed_baseline_without_creating_output(self):
        target = self.root / 'bad-stage'
        (self.panel / 'jobs.py').write_text('different = True\n')
        with self.assertRaisesRegex(ValueError, 'differs'):
            builder.build(self.panel, target)
        self.assertFalse(target.exists())

    def test_build_rejects_missing_patch_anchor(self):
        raw = self.originals['jobs.py'].replace(b'new_apk, live_devices', b'new_apk, other_devices')
        (self.panel / 'jobs.py').write_bytes(raw)
        baseline = {**self.baseline, 'jobs.py': sha(raw)}
        with patch.object(builder, 'BASELINE', baseline), self.assertRaisesRegex(ValueError, 'anchor'):
            builder.build(self.panel, self.root / 'bad-stage')

    def test_check_is_read_only_and_reports_ready(self):
        before = set(self.panel.iterdir())
        result = deployer.deploy('check')
        self.assertEqual(result['installed'], False)
        self.assertEqual(result['busy'], False)
        self.assertEqual(set(self.panel.iterdir()), before)
        self.assert_original()
        self.service.assert_not_called()
        self.health.assert_called_once_with(self.panel)

    def test_apply_check_and_rollback_preserve_original_backup(self):
        applied = deployer.deploy('apply')
        self.assertTrue(applied['changed'])
        self.assertTrue(applied['installed'])
        history = Path(applied['backup'])
        for name, raw in self.originals.items():
            self.assertEqual((history / name).read_bytes(), raw)
            self.assertEqual((history / name).stat().st_mode & 0o777, 0o600)
        for name, digest in self.manifest['target'].items():
            self.assertEqual(sha((self.panel / name).read_bytes()), digest)
        self.assertTrue(deployer.deploy('check')['installed'])
        self.service.assert_any_call('stop')
        self.service.assert_any_call('start')
        repeat = deployer.deploy('apply')
        self.assertEqual(repeat, {'ok': True, 'changed': False, 'installed': True})
        rolled_back = deployer.deploy('rollback')
        self.assertTrue(rolled_back['changed'])
        self.assertFalse(rolled_back['installed'])
        self.assert_original()
        for name, raw in self.originals.items():
            self.assertEqual((history / name).read_bytes(), raw)
        self.assertFalse(deployer.deploy('check')['installed'])

    def test_busy_controller_refuses_update_without_file_writes(self):
        self.add_busy_job()
        before = set(self.panel.iterdir())
        with self.assertRaisesRegex(RuntimeError, 'active controller job'):
            deployer.deploy('apply')
        self.assert_original()
        self.assertEqual(set(self.panel.iterdir()), before)
        self.service.assert_not_called()

    def test_corrupt_payload_is_rejected_before_service_stop(self):
        generated = next(name for name in self.manifest['target'] if name.startswith('panel_'))
        with (self.stage / generated).open('ab') as stream:
            stream.write(b'\n# modified\n')
        with self.assertRaisesRegex(RuntimeError, 'payload mismatch'):
            deployer.deploy('apply')
        self.assert_original()
        self.service.assert_not_called()

    def test_changed_controller_is_not_overwritten(self):
        changed = b'different_current_source = True\n'
        (self.panel / 'jobs.py').write_bytes(changed)
        with self.assertRaisesRegex(RuntimeError, 'changed since'):
            deployer.deploy('apply')
        self.assertEqual((self.panel / 'jobs.py').read_bytes(), changed)
        self.service.assert_not_called()

    def test_source_changed_during_stop_is_preserved(self):
        changed = b'concurrent_source_update = True\n'
        def service(action):
            if action == 'stop':
                (self.panel / 'jobs.py').write_bytes(changed)
        self.service.side_effect = service
        with self.assertRaisesRegex(RuntimeError, 'source changed while stopping'):
            deployer.deploy('apply')
        self.assertEqual((self.panel / 'jobs.py').read_bytes(), changed)
        self.assertEqual((self.panel / 'upstream_panel.py').read_bytes(), self.originals['upstream_panel.py'])
        self.assertEqual([call.args[0] for call in self.service.call_args_list], ['stop', 'start'])

    def test_job_queued_during_stop_prevents_publication(self):
        def service(action):
            if action == 'stop':
                self.add_busy_job()
        self.service.side_effect = service
        with self.assertRaisesRegex(RuntimeError, 'changed while stopping'):
            deployer.deploy('apply')
        self.assert_original()
        self.assertEqual([call.args[0] for call in self.service.call_args_list], ['stop', 'start'])

    def test_service_start_failure_restores_original_code(self):
        def service(action):
            if action == 'start' and self.service.call_count == 2:
                raise subprocess.CalledProcessError(1, ['systemctl', 'start'])
        self.service.side_effect = service
        with self.assertRaises(subprocess.CalledProcessError):
            deployer.deploy('apply')
        self.assert_original()
        self.assertEqual([call.args[0] for call in self.service.call_args_list], ['stop', 'start', 'start'])

    def test_failed_health_check_restores_original_code(self):
        self.health.side_effect = RuntimeError('health failed')
        with self.assertRaisesRegex(RuntimeError, 'health failed'):
            deployer.deploy('apply')
        self.assert_original()
        self.assertEqual([call.args[0] for call in self.service.call_args_list], ['stop', 'start', 'stop', 'start'])

    def test_rollback_does_not_overwrite_concurrent_source_change(self):
        concurrent = b'concurrent_source_after_publication = True\n'
        def health(_panel):
            (self.panel / 'jobs.py').write_bytes(concurrent)
            raise RuntimeError('health failed')
        self.health.side_effect = health
        with self.assertRaisesRegex(RuntimeError, 'health failed'):
            deployer.deploy('apply')
        self.assertEqual((self.panel / 'jobs.py').read_bytes(), concurrent)
        self.assertEqual((self.panel / 'upstream_panel.py').read_bytes(), self.originals['upstream_panel.py'])

    def test_corrupt_backup_prevents_rollback(self):
        result = deployer.deploy('apply')
        backup = Path(result['backup']) / 'jobs.py'
        backup.write_text('modified_backup = True\n')
        self.service.reset_mock()
        with self.assertRaisesRegex(RuntimeError, 'Invalid installer backup'):
            deployer.deploy('rollback')
        self.assertEqual(sha((self.panel / 'jobs.py').read_bytes()), self.manifest['target']['jobs.py'])
        self.service.assert_not_called()

    def test_conflicting_generated_module_does_not_replace_it(self):
        name = next(name for name in self.manifest['target'] if name.startswith('panel_'))
        foreign = b'foreign_module = True\n'
        (self.panel / name).write_bytes(foreign)
        with self.assertRaisesRegex(RuntimeError, 'Generated module differs'):
            deployer.deploy('apply')
        self.assertEqual((self.panel / name).read_bytes(), foreign)
        self.assert_original()


class DeploymentReadiness(unittest.TestCase):
    def setUp(self):
        self.module = load('deploy')
        self.panel = Path('/controller/current')

    def test_waits_for_two_transient_failures_before_success(self):
        failures = [subprocess.CalledProcessError(1, ['runuser']),
                    OSError('socket not ready'), None]
        with patch.object(self.module.subprocess, 'run', side_effect=failures) as run, \
                patch.object(self.module.time, 'monotonic', return_value=0), \
                patch.object(self.module.time, 'sleep') as sleep:
            self.module.health(self.panel)
        self.assertEqual(run.call_count, 3)
        self.assertEqual([call.args for call in sleep.call_args_list], [(1,), (1,)])
        for call in run.call_args_list:
            self.assertEqual(call.args[0][:4], ['runuser', '-u', 'xenoid-fleetctl', '--'])
            self.assertIn("request('apk.list', {})", call.args[0][-1])
            self.assertEqual(call.kwargs['cwd'], self.panel)
            self.assertEqual(call.kwargs['timeout'], 8)
            self.assertTrue(call.kwargs['check'])

    def test_repeated_timeouts_exhaust_readiness_deadline(self):
        clock = {'now': 0}
        def timeout(*args, **kwargs):
            clock['now'] += kwargs['timeout']
            raise subprocess.TimeoutExpired(args[0], kwargs['timeout'])
        def sleep(seconds):
            clock['now'] += seconds
        with patch.object(self.module.subprocess, 'run', side_effect=timeout) as run, \
                patch.object(self.module.time, 'monotonic', side_effect=lambda: clock['now']), \
                patch.object(self.module.time, 'sleep', side_effect=sleep) as pauses:
            with self.assertRaisesRegex(RuntimeError, 'did not become ready after restart'):
                self.module.health(self.panel)
        self.assertEqual(run.call_count, 4)
        self.assertEqual(pauses.call_count, 3)
        self.assertLess(clock['now'], 38)


if __name__ == '__main__':
    unittest.main()
