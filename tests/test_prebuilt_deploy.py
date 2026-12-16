"""Local deployment tests. No controller, root account, SSH or release files needed."""
import fcntl
import importlib.util
import os
from pathlib import Path
import runpy
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / 'addons/prebuilt'
SPEC = importlib.util.spec_from_file_location('prebuilt_deploy', DIR / 'deploy.py')
deploy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deploy)
FIXTURE = runpy.run_path(str(ROOT / 'tests/test_prebuilt_panel.py'))
DS = FIXTURE['BASE']
HAL_MODULE = b'def prepare(ssh, log): pass\n'
HAL_PIN = deploy.sha(HAL_MODULE)
HAL = FIXTURE['HAL'].replace(b'1' * 64, HAL_PIN.encode())
CLIENT = FIXTURE['CLIENT'] + b'''
from pathlib import Path
def verify_assets():
    if not Path(__file__).with_name("central.pack").exists():
        raise RuntimeError("no_package")
'''


class Deploy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.stage, self.panel = root / 'stage', root / 'panel'
        self.stage.mkdir()
        self.panel.mkdir()
        self.jobs = self.panel / 'jobs.py'
        self.history = self.panel / '.prebuilt-history'
        self.jobs.write_bytes(HAL)
        (self.panel / ('panel_hal_' + HAL_PIN + '.py')).write_bytes(HAL_MODULE)
        self.pack = self.stage / 'central.pack'
        self.pack.touch()
        self.client = self.stage / 'panel.py'
        self.client.write_bytes(CLIENT)
        self.pin = deploy.sha(CLIENT)
        patcher = (DIR / 'patch_panel.py').read_bytes()
        self.assertEqual(deploy.sha(patcher), deploy.PATCH_SHA)
        patcher += f'\nDS_ONLY = "{deploy.sha(DS)}"\nHAL_VERSIONS = {set([deploy.sha(HAL)])!r}\n'.encode()
        (self.stage / 'patch_panel.py').write_bytes(patcher)
        self.status = Mock(return_value=0)
        self.restart = Mock()
        edits = patch.multiple(deploy, STAGE=self.stage, PATCH_SHA=deploy.sha(patcher), PINS={},
                               status=self.status, restart=self.restart)
        edits.start()
        self.addCleanup(edits.stop)

    def apply(self, action, pin=None):
        return deploy.apply(self.panel, action, pin or self.pin)

    def test_enable_refresh_and_restore_exact_previous_jobs(self):
        check = self.apply('check')
        self.assertEqual(check['state'], 'original')
        self.assertFalse(self.history.exists())
        self.assertEqual(self.apply('enable')['jobs'], check['expected'])
        first = self.jobs.read_bytes()
        self.assertFalse(self.apply('enable')['changed'])
        self.assertEqual(self.apply('check')['state'], 'enabled')
        self.assertEqual(stat.S_IMODE(self.history.stat().st_mode), 0o700)
        before = self.history / (self.pin + '.before.py')
        self.assertEqual(stat.S_IMODE(before.stat().st_mode), 0o600)
        self.assertEqual(before.read_bytes(), HAL)
        self.client.write_bytes(CLIENT + b'# refresh\n')
        second = deploy.sha(self.client.read_bytes())
        self.assertTrue(self.apply('enable', second)['changed'])
        self.assertNotEqual(first, self.jobs.read_bytes())
        self.pack.unlink()
        self.client.unlink()
        self.assertTrue(self.apply('restore', second)['changed'])
        self.assertEqual(self.jobs.read_bytes(), first)
        self.assertFalse(self.apply('restore', second)['changed'])
        self.assertTrue(self.apply('restore')['changed'])
        self.assertEqual(self.jobs.read_bytes(), HAL)
        self.assertFalse(self.apply('restore')['changed'])
        self.assertEqual(self.restart.call_count, 4)

    def test_ds_only_rollback_on_restart_failure(self):
        self.jobs.write_bytes(DS)
        self.restart.side_effect = [RuntimeError('unavailable'), None]
        with self.assertRaisesRegex(RuntimeError, 'unavailable'):
            self.apply('enable')
        self.assertEqual(self.jobs.read_bytes(), DS)
        self.assertEqual(self.restart.call_count, 2)

    def test_adapter_upgrade_keeps_earlier_client_and_original_backup(self):
        patcher, _ = deploy.load('patch_panel.py', deploy.PATCH_SHA)
        name, prior = patcher.render(DS, CLIENT, legacy=True)
        self.assertNotIn(b'--skip-build', prior)
        self.history.mkdir(mode=0o700)
        (self.history / 'ds.py').write_bytes(DS)
        backup = self.history / (self.pin + '.before.py')
        backup.write_bytes(HAL)
        (self.panel / name).write_bytes(CLIENT)
        self.jobs.write_bytes(prior)
        self.assertEqual(self.apply('check')['state'], 'previous')
        self.assertTrue(self.apply('enable')['changed'])
        self.assertIn(b'--skip-build', self.jobs.read_bytes())
        self.assertFalse(self.apply('enable')['changed'])
        self.assertTrue(self.apply('restore')['changed'])
        self.assertFalse(self.apply('restore')['changed'])
        self.assertEqual(self.jobs.read_bytes(), prior)
        self.assertEqual(backup.read_bytes(), HAL)

    def test_restore_exact_hook_before_capacity_fix(self):
        patcher, _ = deploy.load('patch_panel.py', deploy.PATCH_SHA)
        name, prior = patcher.render(DS, CLIENT, pre_capacity=True)
        self.assertIn(b'--skip-build', prior)
        self.assertIn(b'recommended <= 100', prior)
        self.history.mkdir(mode=0o700)
        (self.history / 'ds.py').write_bytes(DS)
        (self.history / (self.pin + '.before.py')).write_bytes(HAL)
        (self.panel / name).write_bytes(CLIENT)
        self.jobs.write_bytes(prior)
        self.client.write_bytes(CLIENT + b'# updated client\n')
        new = deploy.sha(self.client.read_bytes())
        self.assertEqual(self.apply('check', new)['state'], 'previous')
        self.assertTrue(self.apply('enable', new)['changed'])
        self.assertIn(b'min(recommended, 100)', self.jobs.read_bytes())
        self.assertTrue(self.apply('restore', new)['changed'])
        self.assertEqual(self.jobs.read_bytes(), prior)
        self.assertTrue(self.apply('restore')['changed'])
        self.assertEqual(self.jobs.read_bytes(), HAL)

    def test_failed_asset_readback_rolls_back(self):
        self.restart.side_effect = lambda: self.pack.unlink(missing_ok=True)
        with self.assertRaisesRegex(RuntimeError, 'no_package'):
            self.apply('enable')
        self.assertEqual(self.jobs.read_bytes(), HAL)
        self.assertEqual(self.restart.call_count, 2)

    def test_lock_and_busy_prevent_switch(self):
        fd = os.open(self.panel, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.apply('enable')
        finally:
            os.close(fd)
        for reply in ([1], [0, 1], [0, 0, 1]):
            self.status.side_effect = reply
            with self.assertRaisesRegex(RuntimeError, 'controller_busy'):
                self.apply('enable')
            self.assertEqual(self.jobs.read_bytes(), HAL)
            self.restart.assert_not_called()

    def test_reject_modified_jobs_history_and_module(self):
        self.jobs.write_bytes(HAL + b'\n')
        with self.assertRaisesRegex(RuntimeError, 'unsupported_panel_jobs'):
            self.apply('enable')
        self.jobs.write_bytes(HAL)
        self.apply('enable')
        enabled = self.jobs.read_bytes()
        (self.history / (self.pin + '.before.py')).write_bytes(b'drift')
        with self.assertRaisesRegex(RuntimeError, 'unsupported_panel_jobs'):
            self.apply('restore')
        (self.panel / ('panel_prebuilt_' + self.pin + '.py')).write_bytes(b'drift')
        with self.assertRaisesRegex(RuntimeError, 'digest_mismatch'):
            self.apply('check')
        self.assertEqual(self.jobs.read_bytes(), enabled)

    def test_reject_wrong_digest_bad_assets_and_links(self):
        with self.assertRaisesRegex(RuntimeError, 'digest_mismatch'):
            self.apply('enable', '0' * 64)
        self.pack.unlink()
        with self.assertRaisesRegex(RuntimeError, 'no_package'):
            self.apply('enable')
        self.client.unlink()
        self.client.symlink_to(self.jobs)
        with self.assertRaisesRegex(RuntimeError, 'untrusted_path'):
            self.apply('enable')
        self.assertFalse(self.history.exists())
        self.restart.assert_not_called()


if __name__ == '__main__':
    unittest.main()
