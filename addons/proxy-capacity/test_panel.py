import sys
import types
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parent
MODULE = types.ModuleType('capacity')
exec(compile((ROOT / 'panel.py').read_bytes(), 'client.py', 'exec'), vars(MODULE))
DEPLOY = runpy.run_path(str(ROOT / 'deploy.py'))


class Capacity(unittest.TestCase):
    def setUp(self):
        self.report = dict(recommended_count=124, max_by_cpu=127, max_by_memory=124,
                           swap_capacity_ok=True, host=dict(swap_total_bytes=64 * 2**30),
                           per_device=dict(swap_limit_bytes=2**29))

    def test_auto_and_legacy(self):
        with patch.object(MODULE, 'updated', return_value=True):
            self.assertEqual(MODULE.auto_capacity(None, self.report), 124)
            self.report['max_by_cpu'] = 108
            self.assertEqual(MODULE.auto_capacity(None, self.report), 108)
            self.report['host']['swap_total_bytes'] = 30 * 2**30
            self.assertEqual(MODULE.auto_capacity(None, self.report), 60)
            self.report['swap_capacity_ok'] = False
            with self.assertRaises(RuntimeError):
                MODULE.auto_capacity(None, self.report)
        with patch.object(MODULE, 'updated', return_value=False):
            self.assertEqual(MODULE.auto_capacity(None, self.report), 100)

    def test_existing_and_trial_never_upgrade(self):
        with patch.object(MODULE, 'legacy') as legacy, patch.object(MODULE, 'run') as remote, \
                patch.object(MODULE, 'reader_digest', return_value='reader'):
            for mode in ('existing', 'audit', 'trial'):
                legacy.return_value.prepare.return_value = {'mode': mode, 'ok': True}
                MODULE.prepare(None, Mock(), trial=mode == 'trial', audit=mode == 'audit')
            remote.assert_not_called()

    def test_new_requires_verified_cached_artifacts_and_empty_registry(self):
        receipt = dict(ok=True, mode='cached', targets=26, files=35, compiled=0)
        with patch.object(MODULE, 'legacy') as legacy, patch.object(MODULE, 'run') as remote, \
                patch.object(MODULE, 'reader_digest', return_value='reader'), \
                patch.object(MODULE, 'payload', return_value=b'code'), \
                patch.object(MODULE, 'updated', return_value=False), \
                patch.object(MODULE, 'verify_updated') as verify:
            legacy.return_value.prepare.return_value = receipt
            remote.return_value = dict(ok=True, engineActive=True)
            MODULE.prepare(None, Mock())
            remote.assert_called_once_with(None, b'code', ['install', '--reader-sha256', 'reader', '--require-empty'])
            verify.assert_called_once()
            receipt['compiled'] = 1
            with self.assertRaises(RuntimeError):
                MODULE.prepare(None, Mock())
            self.assertEqual(remote.call_count, 1)
            receipt['compiled'] = 0
            remote.return_value['engineActive'] = False
            with self.assertRaises(RuntimeError):
                MODULE.prepare(None, Mock())

    def test_reject_unrecognized_controller(self):
        with self.assertRaises(RuntimeError):
            DEPLOY['jobs_for'](b'unsupported', '0'*64)
        with self.assertRaises(RuntimeError):
            DEPLOY['reader_for'](b'unsupported', b'reader')


if __name__ == '__main__':
    unittest.main()
