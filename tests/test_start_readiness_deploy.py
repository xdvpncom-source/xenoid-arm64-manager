"""Verify the manual Start deployment against a synthetic offline controller."""
from contextlib import closing
import fcntl
import importlib.util
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from unittest.mock import Mock, call, patch


SOURCE = Path(__file__).resolve().parents[1] / 'addons/start-readiness/deploy.py'
SPEC = importlib.util.spec_from_file_location('start_readiness_deploy', SOURCE)
deploy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy)
BASE = b'def start(): pass\n'
UI = b'function start() {}\n'
NEW_UI = UI + b'// manual start\n'
DEVICE = 'message = "test \\n ✓"\n'
CONTROLLER = b'def prepare(): return DEVICE_SOURCE\n'
PATCH = b'''def patch_controller(raw, module_name):
    return b"from " + module_name.encode() + b" import prepare\\n" + raw

def patch_ui(raw):
    return raw + b"// manual start\\n"
'''


class ReadinessDeploy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.stage, self.panel = root / 'stage', root / 'release'
        self.stage.mkdir(mode=0o755)
        self.panel.mkdir(mode=0o755)
        (self.panel / 'static').mkdir(mode=0o755)
        current = root / 'current'
        current.symlink_to(self.panel, target_is_directory=True)
        self.backend = self.panel / 'device_scripts.py'
        self.ui = self.panel / 'static/device-scripts.js'
        self.jobs = self.panel / 'jobs.py'
        self.history = self.panel / '.start-readiness-history'
        self.backups = [self.history / (p.name + '.before') for p in (self.backend, self.ui)]
        for path, raw in [(self.backend, BASE), (self.ui, UI), (self.jobs, b'unrelated')]:
            path.write_bytes(raw)
            path.chmod(0o644)
        for name, raw in [('patch.py', PATCH), ('controller.py', CONTROLLER),
                          ('device.py', DEVICE.encode())]:
            (self.stage / name).write_bytes(raw)
            (self.stage / name).chmod(0o600)
        self.db = root / 'fleet.sqlite3'
        self.sql("""
            CREATE TABLE jobs(status TEXT);
            CREATE TABLE device_script_runs(phase TEXT);
            CREATE TABLE device_script_shared(enabled INTEGER);
            INSERT INTO jobs VALUES ('done');
            INSERT INTO device_script_runs VALUES ('done');
            INSERT INTO device_script_shared VALUES (1);
        """)
        self.control, self.health = Mock(), Mock()
        changes = patch.multiple(deploy, STAGE=self.stage, CURRENT=current, DATABASE=self.db,
                                 CONTROLLER=deploy.sha(BASE), UI=deploy.sha(UI),
                                 control=self.control, health=self.health)
        changes.start()
        self.addCleanup(changes.stop)

    def sql(self, sql):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(sql)

    def sources(self):
        return self.backend.read_bytes(), self.ui.read_bytes()

    def test_round_trip_with_shared_enabled_preserves_settings_and_jobs(self):
        db = self.db.read_bytes()
        jobs = self.jobs.stat()
        check = deploy.deploy('check')
        self.assertFalse(check['current'] or check['changed'] or check['busy'])
        self.assertFalse(self.history.exists())
        raw = CONTROLLER + b'\nDEVICE_SOURCE = ' + repr(DEVICE).encode() + b'\n'
        self.assertEqual(check['module'], 'panel_start_readiness_' + deploy.sha(raw))
        module = self.panel / (check['module'] + '.py')
        self.assertFalse(module.exists())
        installed = deploy.deploy('apply')
        self.assertEqual(installed['controller'], check['nextController'])
        self.assertEqual(installed['ui'], check['nextUi'])
        self.assertTrue(installed['current'] and installed['changed'])
        self.assertEqual(self.ui.read_bytes(), NEW_UI)
        self.assertEqual(module.read_bytes(), raw)
        self.assertEqual(tuple(p.read_bytes() for p in self.backups), (BASE, UI))
        for path in self.backups:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.history.stat().st_mode), 0o700)
        for path in (module, self.backend, self.ui):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
        self.assertFalse(deploy.deploy('apply')['changed'])
        self.assertTrue(deploy.deploy('check')['current'])
        self.assertTrue(deploy.deploy('rollback')['changed'])
        self.assertFalse(deploy.deploy('rollback')['changed'])
        self.assertEqual(self.sources(), (BASE, UI))
        self.assertEqual(self.db.read_bytes(), db)
        self.assertTrue(os.path.samestat(jobs, self.jobs.stat()))
        self.assertEqual(self.jobs.read_bytes(), b'unrelated')
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')] * 2)

    def test_no_ui_before_backend_ready(self):
        snapshots = []
        self.health.side_effect = lambda _: snapshots.append(self.sources())
        deploy.deploy('apply')
        new = self.sources()
        deploy.deploy('rollback')
        self.assertEqual(snapshots, [(BASE, UI), (new[0], UI), new, (BASE, UI)])

    def test_busy_or_unreadable_database_blocks_changes(self):
        for value in ('queued', 'running'):
            self.sql(f"UPDATE jobs SET status='{value}'")
            self.assertTrue(deploy.deploy('check')['busy'])
            with self.assertRaisesRegex(RuntimeError, 'controller_busy'):
                deploy.deploy('apply')
        self.sql("UPDATE jobs SET status='done'; UPDATE device_script_runs SET phase='stopping'")
        with self.assertRaisesRegex(RuntimeError, 'controller_busy'):
            deploy.deploy('apply')
        self.db.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            deploy.deploy('apply')
        self.assertFalse(self.db.exists() or self.history.exists())
        self.control.assert_not_called()

    def test_lock_and_final_idle_check(self):
        fd = os.open(self.panel, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                deploy.deploy('apply')
        finally:
            os.close(fd)
        self.control.side_effect = lambda _: self.sql("UPDATE jobs SET status='running'")
        with self.assertRaisesRegex(RuntimeError, 'controller_busy'):
            deploy.deploy('apply')
        self.assertEqual(self.sources(), (BASE, UI))
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')])
        self.assertEqual(self.health.call_count, 2)

    def test_failed_service_rolls_back_both_directions(self):
        self.health.side_effect = [None, RuntimeError('not_ready'), None]
        with self.assertRaisesRegex(RuntimeError, 'not_ready'):
            deploy.deploy('apply')
        self.assertEqual(self.health.call_count, 3)
        self.assertEqual(self.sources(), (BASE, UI))
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')] * 2)
        self.health.side_effect = None
        deploy.deploy('apply')
        installed = self.sources()
        self.control.side_effect = [None, RuntimeError('failed_start'), None, None]
        with self.assertRaisesRegex(RuntimeError, 'failed_start'):
            deploy.deploy('rollback')
        self.assertEqual(self.sources(), installed)

    def test_restore_after_either_rename_fails_readback(self):
        publish = deploy.publish
        for path in (self.backend, self.ui):
            def fail_once(p, raw, **kwargs):
                publish(p, raw, **kwargs)
                if p == path and raw not in (BASE, UI):
                    raise OSError('readback_failed')
            with patch.object(deploy, 'publish', side_effect=fail_once):
                with self.assertRaisesRegex(OSError, 'readback_failed'):
                    deploy.deploy('apply')
            self.assertEqual(self.sources(), (BASE, UI))

    def test_new_work_blocks_a_second_switch_during_recovery(self):
        self.health.side_effect = [None, RuntimeError('not_ready'), None]
        def finish_stop(action):
            if action == 'stop' and self.control.call_count == 3:
                self.sql("UPDATE device_script_runs SET phase='starting'")
        self.control.side_effect = finish_stop
        with self.assertRaisesRegex(RuntimeError, 'recovery_busy'):
            deploy.deploy('apply')
        self.assertEqual(self.control.call_args_list, [call('stop'), call('start')] * 2)
        self.health.side_effect = None
        check = deploy.deploy('check')
        self.assertTrue(check['partial'] and check['busy'])
        self.assertEqual(self.ui.read_bytes(), UI)

    def test_compatible_partial_restore_and_drift(self):
        module = self.panel / (deploy.deploy('apply')['module'] + '.py')
        self.ui.write_bytes(UI)
        self.assertTrue(deploy.deploy('check')['partial'])
        self.assertTrue(deploy.deploy('apply')['current'])
        self.control.reset_mock()
        for path in (self.backend, self.ui, module, *self.backups):
            with self.subTest(path=path):
                old = path.read_bytes()
                path.write_bytes(old + b'# drift\n')
                with self.assertRaises(RuntimeError):
                    deploy.deploy('rollback')
                path.write_bytes(old)
        self.control.assert_not_called()

    def test_reject_unsafe_stage_invalid_source_and_cached_controller(self):
        device = self.stage / 'device.py'
        device.chmod(0o666)
        with self.assertRaisesRegex(RuntimeError, 'untrusted_path'):
            deploy.deploy('apply')
        device.unlink()
        device.symlink_to(self.backend)
        with self.assertRaisesRegex(RuntimeError, 'untrusted_path'):
            deploy.deploy('apply')
        device.unlink()
        device.write_bytes(b'if invalid')
        device.chmod(0o600)
        with self.assertRaises(SyntaxError):
            deploy.deploy('apply')
        device.write_bytes(DEVICE.encode())
        cache = self.panel / '__pycache__'
        cache.mkdir(mode=0o755)
        (cache / 'device_scripts.cpython-311.pyc').touch()
        with self.assertRaisesRegex(RuntimeError, 'unexpected_cached_code'):
            deploy.deploy('apply')
        self.control.assert_not_called()
        self.assertFalse(self.history.exists())


if __name__ == '__main__':
    unittest.main()
