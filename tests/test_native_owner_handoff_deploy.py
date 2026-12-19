"""Two-file controller owner transactions without service or host calls."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / 'addons/native-owner-handoff/deploy.py'
SPEC = importlib.util.spec_from_file_location('native_owner_deploy', PATH)
d = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(d)


class TwoFileDeployment(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.panel = self.root / 'release'
        self.panel.mkdir(mode=0o755)
        self.current = self.root / 'current'
        self.current.symlink_to(self.panel, target_is_directory=True)
        self.base = {'device_scripts.py': b'original controller\n', 'identity_reservations.py': b'original identity\n'}
        self.new = {'device_scripts.py': b'reviewed controller\n', 'identity_reservations.py': b'reviewed identity\n'}
        self.protected = {'script_host.py': b'unchanged e6 worker', 'ready.py': b'unchanged readiness'}
        for name, raw in {**self.base, **self.protected, d.RESOURCE: b'unchanged resource transport'}.items():
            path = self.panel / name
            path.write_bytes(raw)
            path.chmod(0o755 if name == 'identity_reservations.py' else 0o644)
        self.layer = d.primitives()
        self.original_publish = self.layer['publish']
        self.active = True
        self.actions = []
        self.health = Mock()
        self.busy = Mock(return_value=False)
        self.layer.update(control=self.control, health=self.health, busy=self.busy)
        values = [('CURRENT', self.current), ('BEFORE', {n: d.sha(v) for n, v in self.base.items()}),
                  ('AFTER', {n: d.sha(v) for n, v in self.new.items()}),
                  ('PROTECTED', {n: d.sha(v) for n, v in self.protected.items()})]
        for name, value in values:
            handle = patch.object(d, name, value)
            handle.start()
            self.addCleanup(handle.stop)
        for name, value in [('primitives', lambda: self.layer), ('payloads', lambda base: copy.deepcopy(self.new)),
                            ('service_state', self.state), ('recovery_ready', lambda *args, **kwargs: True)]:
            handle = patch.object(d, name, value)
            handle.start()
            self.addCleanup(handle.stop)

    def state(self):
        return {'ActiveState': 'active' if self.active else 'inactive',
                'MainPID': '123' if self.active else '0', 'ControlPID': '0', 'Job': ''}

    def control(self, action):
        self.actions.append(action)
        self.active = action == 'start'

    def contents(self):
        return {name: (self.panel / name).read_bytes() for name in self.base}

    def test_check_is_readonly_and_apply_rollback_are_scoped_idempotent(self):
        protected = {n: (self.panel / n).stat() for n in self.protected}
        check = d.deploy('check')
        self.assertFalse(check['changed'] or check['current'])
        self.assertFalse((self.panel / '.native-owner-handoff-history').exists())
        self.assertTrue(d.deploy('apply')['current'])
        self.assertEqual(self.contents(), self.new)
        self.assertEqual(os.stat(self.panel / 'identity_reservations.py').st_mode & 0o777, 0o755)
        self.assertFalse(d.deploy('apply')['changed'])
        self.assertFalse(d.deploy('rollback')['current'])
        self.assertEqual(self.contents(), self.base)
        self.assertFalse(d.deploy('rollback')['changed'])
        self.assertEqual(self.actions, ['stop', 'start', 'stop', 'start'])
        for n, info in protected.items():
            self.assertTrue(os.path.samestat(info, (self.panel / n).stat()))
            self.assertEqual((self.panel / n).read_bytes(), self.protected[n])

    def test_both_renames_happen_only_while_control_is_quiet(self):
        writes = []
        def publish(path, raw, expected=None, mode=0o644):
            if path.parent == self.panel:
                self.assertFalse(self.active)
                writes.append(path.name)
            return self.original_publish(path, raw, expected=expected, mode=mode)
        self.layer['publish'] = publish
        d.deploy('apply')
        self.assertEqual(writes, ['identity_reservations.py', 'device_scripts.py'])

    def test_failed_second_publication_restores_both_sources_and_control(self):
        def publish(path, raw, expected=None, mode=0o644):
            if path == self.panel / 'device_scripts.py' and raw == self.new['device_scripts.py']:
                raise OSError('injected controller publication failure')
            return self.original_publish(path, raw, expected=expected, mode=mode)
        self.layer['publish'] = publish
        with self.assertRaisesRegex(OSError, 'injected'):
            d.deploy('apply')
        self.assertEqual(self.contents(), self.base)
        self.assertTrue(self.active)
        self.assertEqual(json.loads((self.panel / '.native-owner-handoff-history/state.json').read_bytes()),
                         {'phase': 'rolled-back'})

    def test_failed_new_health_restores_exact_original_sources(self):
        self.health.side_effect = [None, RuntimeError('new controller unhealthy'), None]
        with self.assertRaisesRegex(RuntimeError, 'unhealthy'):
            d.deploy('apply')
        self.assertEqual(self.contents(), self.base)
        self.assertTrue(self.active)

    def test_busy_unknown_source_and_partial_owner_refuse_before_stop(self):
        self.busy.return_value = True
        with self.assertRaisesRegex(RuntimeError, 'controller_busy'):
            d.deploy('apply')
        self.assertFalse(self.actions)
        self.busy.return_value = False
        (self.panel / 'device_scripts.py').write_bytes(b'unknown')
        with self.assertRaisesRegex(RuntimeError, 'unsupported_baseline'):
            d.deploy('apply')
        self.assertFalse(self.actions)
        (self.panel / 'device_scripts.py').write_bytes(self.base['device_scripts.py'])
        d.deploy('apply')
        self.actions.clear()
        (self.panel / '.native-owner-handoff-history/state.json').write_text('{"phase":"prepared"}')
        with self.assertRaisesRegex(RuntimeError, 'partial_deployment_requires_review'):
            d.deploy('rollback')
        self.assertFalse(self.actions)

    def test_incompatible_recovery_refuses_publication_before_stop(self):
        with patch.object(d, 'recovery_ready', side_effect=RuntimeError('reviewed pins required')):
            self.assertFalse(d.deploy('check')['recovery_compatible'])
            with self.assertRaisesRegex(RuntimeError, 'reviewed pins required'):
                d.deploy('apply')
        self.assertEqual(self.contents(), self.base)
        self.assertFalse(self.actions)

    def test_idempotent_apply_does_not_hide_companion_regression(self):
        d.deploy('apply')
        self.actions.clear()
        with patch.object(d, 'recovery_ready', side_effect=RuntimeError('companion regressed')):
            self.assertFalse(d.deploy('check')['recovery_compatible'])
            with self.assertRaisesRegex(RuntimeError, 'recovery_incompatible'):
                d.deploy('apply')
        self.assertEqual(self.contents(), self.new)
        self.assertFalse(self.actions)

    def test_failed_stop_after_quiescence_restores_original_active_service(self):
        def fail_stop(action):
            self.control(action)
            if action == 'stop':
                raise OSError('stop response failed')
        self.layer['control'] = fail_stop
        with self.assertRaisesRegex(OSError, 'stop response failed'):
            d.deploy('apply')
        self.assertEqual(self.contents(), self.base)
        self.assertTrue(self.active)

    def test_changed_protected_source_is_not_overwritten_or_activated(self):
        def change_during_stop(action):
            self.control(action)
            if action == 'stop':
                (self.panel / d.RESOURCE).write_bytes(b'foreign protected source')
        self.layer['control'] = change_during_stop
        with self.assertRaisesRegex(RuntimeError, 'protected_source_changed'):
            d.deploy('apply')
        self.assertEqual(self.contents(), self.base)
        self.assertEqual((self.panel / d.RESOURCE).read_bytes(), b'foreign protected source')
        self.assertFalse(self.active)

    def test_release_switch_during_stop_is_not_followed_or_overwritten(self):
        other = self.root / 'foreign-release'
        other.mkdir()
        def switch_during_stop(action):
            self.control(action)
            if action == 'stop':
                self.current.unlink()
                self.current.symlink_to(other, target_is_directory=True)
        self.layer['control'] = switch_during_stop
        with self.assertRaisesRegex(RuntimeError, 'release_or_sources_changed'):
            d.deploy('apply')
        self.assertEqual(self.contents(), self.base)
        self.assertEqual(list(other.iterdir()), [])
        self.assertFalse(self.active)

    def test_a_service_that_did_not_stop_cannot_publish(self):
        def failed_stop(action):
            self.actions.append(action)
            if action == 'stop':
                raise OSError('still active')
        self.layer['control'] = failed_stop
        with self.assertRaisesRegex(RuntimeError, 'controller_not_quiet'):
            d.deploy('apply')
        self.assertEqual(self.contents(), self.base)
        self.assertTrue(self.active)

    def test_unknown_partial_source_never_gets_overwritten_by_rollback(self):
        def foreign_source(path, raw, expected=None, mode=0o644):
            if path == self.panel / 'device_scripts.py' and raw == self.new['device_scripts.py']:
                (self.panel / 'identity_reservations.py').write_bytes(b'foreign source')
                raise OSError('publication failed')
            return self.original_publish(path, raw, expected=expected, mode=mode)
        self.layer['publish'] = foreign_source
        with self.assertRaisesRegex(RuntimeError, 'rollback_source_changed'):
            d.deploy('apply')
        self.assertEqual((self.panel / 'device_scripts.py').read_bytes(), self.base['device_scripts.py'])
        self.assertEqual((self.panel / 'identity_reservations.py').read_bytes(), b'foreign source')
        self.assertFalse(self.active)


if __name__ == '__main__':
    unittest.main()
