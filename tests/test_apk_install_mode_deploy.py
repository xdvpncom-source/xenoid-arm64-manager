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


SOURCE = Path(__file__).resolve().parents[1] / 'addons/apk-install-mode/deploy.py'
SPEC = importlib.util.spec_from_file_location('apk_install_mode_deploy', SOURCE)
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
        (self.panel / 'static').mkdir(mode=0o755)
        current = root / 'current'
        current.symlink_to(self.panel, target_is_directory=True)
        self.base = {
            'app.py': b'base=1\n', 'controller.py': b'base=2\n', 'jobs.py': b'base=3\n',
            'static/index.html': b'<html><form>baseline</form></html>',
            'static/live-app-0123456789abcdef.js': b'baseline();\n',
        }
        self.routing = b'routing=1\n'
        self.new = {name: raw.replace(b'base=', b'changed=') for name, raw in self.base.items()
                    if name.endswith('.py')}
        self.new['static/index.html'] = b'<html><form>updated</form></html>'
        script = b'updated();\n'
        self.new['static/live-app-' + deploy.sha(script)[:16] + '.js'] = script
        self.new['panel_apk_install_mode_' + deploy.sha(self.routing) + '.py'] = self.routing
        self.pins = {name: deploy.sha(raw) for name, raw in self.base.items()}
        for name, raw in self.base.items():
            (self.panel / name).write_bytes(raw)
        (self.stage / 'routing.py').write_bytes(self.routing)
        self.recovery = b'recovery=1\n'
        (self.panel / deploy.RECOVERY_MODULE).write_bytes(self.recovery)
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
                                 RECOVERY_SHA=deploy.sha(self.recovery), control=self.control,
                                 health=self.health, load_patch=lambda: (
                                     dict(PINNED=self.pins, render=self.render), b'patch source\n'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.history = self.panel / '.apk-install-mode-history'

    def render(self, bases, routing_source):
        self.assertEqual(bases, self.base)
        self.assertEqual(routing_source, self.routing)
        return dict(self.new)

    def sql(self, statement):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(statement)

    def assert_original(self):
        for name, raw in self.base.items():
            self.assertEqual((self.panel / name).read_bytes(), raw)
        self.assertEqual((self.panel / deploy.RECOVERY_MODULE).read_bytes(), self.recovery)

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
        manifest = json.loads((self.history / 'manifest.json').read_text())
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
        for name in ('app.py', 'controller.py', 'jobs.py', 'static/index.html'):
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
        changed = [self.panel / 'jobs.py', self.panel / deploy.RECOVERY_MODULE,
                   self.history / 'manifest.json', self.history / (self.pins['app.py'] + '.before')]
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


if __name__ == '__main__':
    unittest.main()
