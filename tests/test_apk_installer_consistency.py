"""Offline behavior tests for the official installer consistency helper.

No SSH connection or Android process is used. Each fake native invocation is
recorded, and unrecognized shell commands cause a test failure.
"""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'addons' / 'apk-installer-consistency' / 'installer.py'
PACKAGE = 'org.example.vpn'
DIGEST = 'a' * 64
SIZE = 81234
IDENTITY = {'instance_id': '01234567-89ab-cdef-0123-456789abcdef',
            'resource_tag': '123456abcdef', 'container_id': 'b' * 64}
TARGET = '/tmp/xenoid-fleet-apk.0123456789/package.apk'
LAUNCHER = '/usr/local/bin/xenoid-fleet'


class RemoteError(Exception):
    pass


class Cancelled(RemoteError):
    pass


def load_helper():
    spec = importlib.util.spec_from_file_location('installer_consistency_tests', SOURCE)
    module = importlib.util.module_from_spec(spec)
    session_spec = importlib.util.spec_from_file_location(
        'installer_session_tests', SOURCE.with_name('sessions.py'))
    session_module = importlib.util.module_from_spec(session_spec)
    with patch.dict(sys.modules, {'remote': SimpleNamespace(RemoteError=RemoteError, Cancelled=Cancelled)}):
        session_spec.loader.exec_module(session_module)
        with patch.dict(sys.modules, {'__SESSION_MODULE__': session_module}):
            spec.loader.exec_module(module)
    return module


class Clock:
    def __init__(self):
        self.now = 0

    def monotonic(self):
        self.now += .05
        return self.now

    def time(self):
        return self.monotonic()

    def sleep(self, seconds):
        self.now += seconds


def installed(path='new', installer='com.android.vending', sha256=DIGEST,
              size=SIZE, update='2026-12-26 13:15:20.001'):
    return dict(path=f'/data/app/~~opaque/{PACKAGE}-{path}/base.apk',
                installer=installer, sha256=sha256, size=size, update=update)


class Android:
    """Simulate one device. The native command mutates only when configured."""
    def __init__(self):
        self.current = None
        self.result_state = installed()
        self.native_error = None
        self.native_code = 0
        self.native_payload = None
        self.calls = []
        self.mutations = []
        self.busy = False
        self.invalid_installer_output = None
        self.inventory_after_native = None
        self.duplicate_inventory = False
        self.read_failure = None
        self.native_seen = False
        self.states_after_native = None
        self.observations_after_native = 0
        self.lifecycle = []
        self.restart_done = False
        self.after_restart_identity = None
        self.stop_error = None
        self.up_error = None
        self.stop_code = 0
        self.up_code = 0
        self.stop_reply = None
        self.up_reply = None
        self.up_takes_effect = None
        self.before_init = 100
        self.after_init = 200
        self.init_before_reply = None
        self.init_after_reply = None
        self.init_before_error = None
        self.boot_values = []

    def inventory(self):
        row = dict(id=5, status='running', **IDENTITY)
        if self.restart_done and self.after_restart_identity:
            row.update(self.after_restart_identity)
        if self.native_seen and self.inventory_after_native:
            row.update(self.inventory_after_native)
        return [row, copy.deepcopy(row)] if self.duplicate_inventory else [row]

    def root(self, command, **kwargs):
        self.calls.append((list(command), kwargs))
        if command in ([LAUNCHER, 'run', '5', '--', 'stop'], [LAUNCHER, 'run', '5', '--', 'up']):
            operation = command[-1]
            self.lifecycle.append(operation)
            error = self.stop_error if operation == 'stop' else self.up_error
            code = self.stop_code if operation == 'stop' else self.up_code
            effect = not code if self.up_takes_effect is None else self.up_takes_effect
            if operation == 'up' and effect:
                self.restart_done = True
                self.busy = False
            if error:
                raise error
            reply = self.stop_reply if operation == 'stop' else self.up_reply
            return self.reply(json.dumps({'ok': not code}) if reply is None else reply, code)
        if command == [LAUNCHER, 'run', '5', '--', 'app', 'install', TARGET]:
            self.mutations.append(list(command))
            self.native_seen = True
            if self.result_state is not False:
                self.current = copy.deepcopy(self.result_state)
            if self.native_error:
                raise self.native_error
            payload = self.native_payload or {
                'schema': 'dev.xenoid.research-app/v1', 'action': 'install', 'ok': True,
                'packageName': PACKAGE, 'sha256': DIGEST, 'sizeBytes': SIZE, 'apkCount': 1,
            }
            return SimpleNamespace(code=self.native_code, stdout=json.dumps(payload).encode(), stderr=b'')
        runtime = self.after_restart_identity.get('container_id', IDENTITY['container_id']) \
            if self.restart_done and self.after_restart_identity else IDENTITY['container_id']
        assert command[:3] == ['docker', 'exec', runtime], command
        args = command[3:]
        if self.read_failure and self.native_seen:
            raise self.read_failure
        if self.native_seen and args[:3] == ['pm', 'list', 'packages'] and '-f' in args:
            self.observations_after_native += 1
            if self.states_after_native:
                self.current = copy.deepcopy(self.states_after_native.pop(0))
        state = self.current
        if args[:2] == ['pm', 'path']:
            assert args[-1] == PACKAGE, args
            return self.reply('package:' + state['path'] if state else '', code=0 if state else 1)
        if args[:3] == ['pm', 'list', 'packages']:
            if '-i' in args:
                assert args[-1] == PACKAGE, args
                if self.invalid_installer_output is not None:
                    return self.reply(self.invalid_installer_output)
                return self.reply(f"package:{PACKAGE} installer={state['installer']}" if state else '')
            if '-f' in args:
                return self.reply(f"package:{state['path']}={PACKAGE}" if state else '')
            raise AssertionError(args)
        if args[:1] == ['sha256sum']:
            assert state and args[-1] == state['path'], args
            return self.reply(f"{state['sha256']}  {state['path']}")
        if args[:1] == ['stat']:
            assert state and args[-1] == state['path'], args
            return self.reply(str(state['size']))
        if args[:2] == ['dumpsys', 'package']:
            if args[-1] == 'installs':
                active = ('  Active Session 45:\n    mDestroyed=false isStaged=false\n'
                          if self.busy else '')
                return self.reply('Active install sessions:\n' + active + 'Finalized install sessions:\n')
            assert args[-1] == PACKAGE, args
            return self.reply(f"Package [{PACKAGE}] (abcd):\n  lastUpdateTime={state['update']}\n" if state else '')
        if args == ['am', 'get-current-user']:
            return self.reply('0')
        if args == ['getprop', 'sys.boot_completed']:
            return self.reply(self.boot_values.pop(0) if self.boot_values else '1')
        if args == ['cat', '/proc/1/stat']:
            if not self.restart_done and self.init_before_error:
                raise self.init_before_error
            override = self.init_after_reply if self.restart_done else self.init_before_reply
            if override is not None:
                return self.reply(override)
            start = self.after_init if self.restart_done else self.before_init
            fields = ['S'] + ['0'] * 18 + [str(start)] + ['0'] * 30
            return self.reply('1 (init) ' + ' '.join(fields))
        raise AssertionError(f'Unexpected Android command {args!r}')

    @staticmethod
    def reply(value, code=0):
        return SimpleNamespace(code=code, stdout=(value + '\n').encode(), stderr=b'')


class OfficialInstallRecovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_helper()

    def setUp(self):
        self.android = Android()
        if hasattr(self.module, 'time'):
            self.enterContext(patch.object(self.module, 'time', Clock()))

    def run_install(self, **options):
        return self.module.install(self.android, 5, dict(IDENTITY), TARGET,
                                   dict(package=PACKAGE, sha256=DIGEST, size=SIZE, **options),
                                   self.android.inventory)

    def assert_one_native_write(self):
        self.assertEqual(self.android.mutations, [
            [LAUNCHER, 'run', '5', '--', 'app', 'install', TARGET]])
        self.assertFalse(any('set-installer' in command for command, _ in self.android.calls))

    def test_normal_install_verifies_native_vending_installer(self):
        result = self.run_install()
        self.assertIs(result[1], True)
        self.assert_one_native_write()
        self.assertTrue(any('-i' in command for command, _ in self.android.calls))

    def test_native_timeout_can_confirm_new_exact_install(self):
        self.android.native_error = RemoteError(
            'SSH exceeded its 300-second deadline. Remote completion was not confirmed.')
        result = self.run_install()
        self.assertIs(result[1], True)
        self.assert_one_native_write()

    def test_structured_timeout_can_confirm_new_exact_install(self):
        self.android.native_code = 1
        self.android.native_payload = {'ok': False, 'error': 'rootd_command_timeout',
                                       'errorCode': 'rootd_command_timeout', 'source': TARGET}
        result = self.run_install()
        self.assertIs(result[1], True)
        self.assert_one_native_write()

    def test_timeout_accepts_a_changed_install_identity(self):
        self.android.current = installed(path='old', update='2026-12-25 01:00:00')
        self.android.native_error = RemoteError(
            'SSH exceeded its 300-second deadline. Remote completion was not confirmed.')
        result = self.run_install()
        self.assertIs(result[1], True)
        self.assert_one_native_write()

    def test_normal_verified_receipt_allows_reinstall_of_same_bytes(self):
        self.android.current = installed(path='old')
        self.android.result_state = False
        result = self.run_install()
        self.assertIs(result[1], True)
        self.assertNotIn('recovered', result[0])
        self.assert_one_native_write()

    def test_malformed_receipt_does_not_make_old_identical_copy_successful(self):
        self.android.current = installed(path='old')
        self.android.result_state = False
        self.android.native_payload = {'unexpected': 'response'}
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_late_installer_confirmation_needs_two_matching_samples(self):
        self.android.native_code = 1
        self.android.native_payload = {'ok': False, 'error': 'rootd_command_timeout'}
        self.android.states_after_native = [installed(installer='com.android.shell'),
                                             installed(), installed()]
        result = self.run_install()
        self.assertIs(result[0]['recovered'], True)
        self.assertEqual(self.android.observations_after_native, 3)
        self.assert_one_native_write()

    def test_recovery_requires_same_install_identity_on_two_samples(self):
        self.android.native_code = 1
        self.android.native_payload = {'ok': False, 'error': 'rootd_command_timeout'}
        self.android.states_after_native = [installed(path='one'), installed(path='two'),
                                             installed(path='two')]
        result = self.run_install()
        self.assertIs(result[0]['recovered'], True)
        self.assertEqual(self.android.observations_after_native, 3)
        self.assert_one_native_write()

    def test_recovery_cannot_accept_changing_install_identity(self):
        self.android.native_code = 1
        self.android.native_payload = {'ok': False, 'error': 'rootd_command_timeout'}
        self.android.states_after_native = [installed(path=str(i)) for i in range(5)]
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_timeout_does_not_accept_preexisting_identical_install(self):
        self.android.current = installed(path='old')
        self.android.result_state = False
        self.android.native_error = RemoteError(
            'SSH exceeded its 300-second deadline. Remote completion was not confirmed.')
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_timeout_rejects_missing_or_wrong_installer(self):
        for installer in ('null', '', 'com.android.shell', 'org.other.store'):
            with self.subTest(installer=installer):
                self.android = Android()
                self.android.result_state['installer'] = installer
                self.android.native_error = RemoteError(
                    'SSH exceeded its 300-second deadline. Remote completion was not confirmed.')
                with self.assertRaises(RemoteError):
                    self.run_install()
                self.assert_one_native_write()

    def test_normal_success_receipt_cannot_hide_wrong_installer(self):
        self.android.result_state['installer'] = 'com.android.shell'
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_timeout_rejects_wrong_digest_or_size(self):
        for key, value in (('sha256', 'c' * 64), ('size', SIZE + 1)):
            with self.subTest(field=key):
                self.android = Android()
                self.android.result_state[key] = value
                self.android.native_error = RemoteError(
                    'SSH exceeded its 300-second deadline. Remote completion was not confirmed.')
                with self.assertRaises(RemoteError):
                    self.run_install()
                self.assert_one_native_write()

    def test_runtime_change_stops_late_confirmation(self):
        self.android.native_error = RemoteError(
            'SSH exceeded its 300-second deadline. Remote completion was not confirmed.')
        self.android.inventory_after_native = {'container_id': 'f' * 64}
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_duplicate_runtime_stops_before_install(self):
        self.android.duplicate_inventory = True
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assertEqual(self.android.mutations, [])

    def test_existing_active_session_stops_before_install(self):
        self.android.busy = True
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assertEqual(self.android.mutations, [])

    def test_active_session_does_not_confirm_late_completion(self):
        self.android.native_error = RemoteError(
            'SSH exceeded its 300-second deadline. Remote completion was not confirmed.')
        # Session appears with the native command, not during the initial read.
        original = self.android.root
        def root(command, **kwargs):
            if command[:1] == [LAUNCHER]:
                self.android.busy = True
            return original(command, **kwargs)
        self.android.root = root
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_installer_prefix_collision_cannot_authorize_success(self):
        self.android.invalid_installer_output = (
            f'package:{PACKAGE}.debug installer=com.android.vending\n'
            f'package:{PACKAGE} installer=com.android.shell')
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_duplicated_installer_row_cannot_authorize_success(self):
        self.android.invalid_installer_output = '\n'.join([
            f'package:{PACKAGE} installer=com.android.vending'] * 2)
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_foreign_package_receipt_cannot_authorize_success(self):
        self.android.native_payload = {
            'schema': 'dev.xenoid.research-app/v1', 'action': 'install', 'ok': True,
            'packageName': 'org.foreign.vpn', 'sha256': DIGEST, 'sizeBytes': SIZE, 'apkCount': 1,
        }
        with self.assertRaises(RemoteError):
            self.run_install()
        self.assert_one_native_write()

    def test_cancellation_never_becomes_success(self):
        self.android.native_error = Cancelled('cancel requested')
        with self.assertRaises(Cancelled):
            self.run_install()
        self.assert_one_native_write()

    def test_contradictory_positive_receipt_never_uses_recovery(self):
        for field, value in (('sha256', 'f' * 64), ('sizeBytes', SIZE + 1),
                             ('action', 'uninstall'), ('apkCount', 2)):
            with self.subTest(field=field):
                self.android = Android()
                self.android.native_payload = {
                    'schema': 'dev.xenoid.research-app/v1', 'action': 'install', 'ok': True,
                    'packageName': PACKAGE, 'sha256': DIGEST, 'sizeBytes': SIZE, 'apkCount': 1,
                }
                self.android.native_payload[field] = value
                with self.assertRaises(RemoteError):
                    self.run_install()
                self.assertEqual(self.android.observations_after_native, 0)
                self.assert_one_native_write()

    def stale_proof(self):
        return self.module.SessionStillInUse(
            '334167843', 1798283484773, '/data/app/vmdl334167843.tmp/base.apk',
            {'sha256': DIGEST, 'size': SIZE, 'package': PACKAGE})

    def test_verified_abandoned_session_restarts_only_target_device_once(self):
        self.android.busy = True
        proof = self.stale_proof()
        with patch.object(self.module, 'recover_stale_session', side_effect=proof) as recover, \
                patch.object(self.module, 'verify_stalled_session') as verify:
            result = self.run_install(_can_restart=lambda: True)
        self.assertIs(result[1], True)
        recover.assert_called_once()
        verify.assert_called_once()
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assert_one_native_write()
        self.assertFalse(any(token in ('clear', 'reset', 'rm', 'uninstall', 'set-installer')
                             for command, _ in self.android.calls for token in command))

    def test_active_script_veto_prevents_target_restart(self):
        self.android.busy = True
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session') as verify:
            with self.assertRaises(RemoteError):
                self.run_install(_can_restart=lambda: False)
        verify.assert_not_called()
        self.assertEqual(self.android.lifecycle, [])
        self.assertEqual(self.android.mutations, [])

    def test_missing_restart_callback_does_not_authorize_restart(self):
        self.android.busy = True
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()):
            with self.assertRaises(RemoteError):
                self.run_install()
        self.assertEqual(self.android.lifecycle, [])
        self.assertEqual(self.android.mutations, [])

    def test_script_starting_during_final_session_verification_vetoes_restart(self):
        self.android.busy = True
        allowed = iter([True, False])
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session') as verify:
            with self.assertRaises(RemoteError):
                self.run_install(_can_restart=lambda: next(allowed))
        verify.assert_called_once()
        self.assertEqual(self.android.lifecycle, [])

    def test_session_must_still_match_immediately_before_restart(self):
        self.android.busy = True
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session', side_effect=RemoteError('session changed')):
            with self.assertRaisesRegex(RemoteError, 'session changed'):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, [])
        self.assertEqual(self.android.mutations, [])

    def test_foreign_or_unrecognized_session_does_not_trigger_restart(self):
        self.android.busy = True
        with patch.object(self.module, 'recover_stale_session', side_effect=RemoteError('foreign session')):
            with self.assertRaisesRegex(RemoteError, 'foreign session'):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, [])
        self.assertEqual(self.android.mutations, [])

    def test_proved_session_release_installs_without_restart(self):
        self.android.busy = True
        def release(*args):
            self.android.busy = False
            return True
        with patch.object(self.module, 'recover_stale_session', side_effect=release):
            result = self.run_install(_can_restart=lambda: True)
        self.assertIs(result[1], True)
        self.assertEqual(self.android.lifecycle, [])
        self.assert_one_native_write()

    def test_false_session_recovery_does_not_ignore_busy_state(self):
        self.android.busy = True
        with patch.object(self.module, 'recover_stale_session', return_value=False):
            with self.assertRaises(RemoteError):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, [])
        self.assertEqual(self.android.mutations, [])

    def test_native_restart_preserves_instance_and_resource_tag(self):
        for field, value in (('instance_id', '10000000-1000-1000-1000-100000000000'),
                             ('resource_tag', '000000000000')):
            with self.subTest(field=field):
                self.android = Android()
                self.android.busy = True
                self.android.after_restart_identity = {field: value}
                with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                        patch.object(self.module, 'verify_stalled_session'):
                    with self.assertRaises(RemoteError):
                        self.run_install(_can_restart=lambda: True)
                self.assertEqual(self.android.lifecycle, ['stop', 'up'])
                self.assertEqual(self.android.mutations, [])

    def test_new_container_after_native_restart_is_read_and_used(self):
        self.android.busy = True
        self.android.after_restart_identity = {'container_id': 'e' * 64}
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            result = self.run_install(_can_restart=lambda: True)
        self.assertIs(result[1], True)
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assertTrue(any(command[:3] == ['docker', 'exec', 'e' * 64]
                            for command, _ in self.android.calls))
        self.assert_one_native_write()

    def test_failed_native_up_never_starts_an_install(self):
        self.android.busy = True
        self.android.up_code = 1
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            with self.assertRaises(RemoteError):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assertEqual(self.android.mutations, [])

    def test_uncertain_stop_still_attempts_up_and_uses_live_restart_state(self):
        self.android.busy = True
        self.android.stop_error = RemoteError('lost stop reply')
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            result = self.run_install(_can_restart=lambda: True)
        self.assertIs(result[1], True)
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assert_one_native_write()

    def test_lifecycle_replies_without_ok_are_confirmed_by_real_init_change(self):
        self.android.busy = True
        self.android.stop_reply = json.dumps({'stopped': True})
        self.android.up_reply = json.dumps({'status': 'running'})
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            result = self.run_install(_can_restart=lambda: True)
        self.assertIs(result[1], True)
        self.assertTrue(result[0]['recoveryRestart'])
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assert_one_native_write()

    def test_lost_up_reply_still_checks_live_device_before_install(self):
        for error in (RemoteError('lost up reply'), OSError('transport closed')):
            with self.subTest(error=type(error).__name__):
                self.android = Android()
                self.android.busy = True
                self.android.up_error = error
                with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                        patch.object(self.module, 'verify_stalled_session'):
                    result = self.run_install(_can_restart=lambda: True)
                self.assertIs(result[1], True)
                self.assertEqual(self.android.lifecycle, ['stop', 'up'])
                self.assert_one_native_write()

    def test_nonzero_lifecycle_result_is_resolved_only_by_live_restart(self):
        self.android.busy = True
        self.android.stop_code = 1
        self.android.up_code = 1
        self.android.up_takes_effect = True
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            result = self.run_install(_can_restart=lambda: True)
        self.assertIs(result[1], True)
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assert_one_native_write()

    def test_lost_up_reply_without_actual_restart_cannot_authorize_install(self):
        self.android.busy = True
        self.android.up_error = OSError('connection closed')
        self.android.up_takes_effect = False
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            with self.assertRaisesRegex(RemoteError, 'live state'):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assertEqual(self.android.mutations, [])

    def test_ok_replies_and_idle_state_cannot_replace_real_restart_proof(self):
        self.android.busy = True
        self.android.after_init = self.android.before_init
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            with self.assertRaisesRegex(RemoteError, 'live state'):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assertEqual(self.android.mutations, [])

    def test_initial_init_identity_must_be_readable_before_stop(self):
        for invalid in ('', '1 (init) S 0 0', '2 (init) ' + '0 ' * 60,
                        '1 (init) S ' + '0 ' * 50):
            with self.subTest(invalid=invalid):
                self.android = Android()
                self.android.busy = True
                self.android.init_before_reply = invalid
                with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                        patch.object(self.module, 'verify_stalled_session'):
                    with self.assertRaisesRegex(RemoteError, 'init process'):
                        self.run_install(_can_restart=lambda: True)
                self.assertEqual(self.android.lifecycle, [])
                self.assertEqual(self.android.mutations, [])

    def test_unavailable_initial_init_read_prevents_stop(self):
        self.android.busy = True
        self.android.init_before_error = RemoteError('init unavailable')
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            with self.assertRaisesRegex(RemoteError, 'init unavailable'):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, [])

    def test_restart_confirmation_waits_for_boot_complete(self):
        self.android.busy = True
        self.android.boot_values = ['0', '0', '1']
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            result = self.run_install(_can_restart=lambda: True)
        self.assertIs(result[1], True)
        self.assertEqual(self.android.boot_values, [])
        self.assert_one_native_write()

    def test_cancellation_during_up_never_proceeds_to_install(self):
        self.android.busy = True
        self.android.up_error = Cancelled('operator cancelled')
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            with self.assertRaises(Cancelled):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assertEqual(self.android.mutations, [])

    def test_cancellation_during_stop_restores_up_and_propagates(self):
        self.android.busy = True
        self.android.stop_error = Cancelled('operator cancelled')
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()), \
                patch.object(self.module, 'verify_stalled_session'):
            with self.assertRaises(Cancelled):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assertEqual(self.android.mutations, [])

    def timeout_then_native(self, *, second_succeeds=True):
        original = self.android.root
        calls = 0
        def root(command, **kwargs):
            nonlocal calls
            if command == [LAUNCHER, 'run', '5', '--', 'app', 'install', TARGET]:
                calls += 1
                if calls == 1 or not second_succeeds:
                    self.android.native_error = RemoteError('native command timed out')
                    self.android.result_state = False
                    self.android.busy = True
                else:
                    self.android.native_error = None
                    self.android.result_state = installed()
                    self.android.busy = False
            return original(command, **kwargs)
        self.android.root = root

    def test_one_native_retry_after_proved_stale_session_release(self):
        self.timeout_then_native()
        def release(*args):
            self.android.busy = False
            return True
        with patch.object(self.module, 'recover_stale_session', side_effect=release) as recover:
            result = self.run_install()
        self.assertIs(result[1], True)
        recover.assert_called_once()
        self.assertEqual(self.android.mutations, [
            [LAUNCHER, 'run', '5', '--', 'app', 'install', TARGET]] * 2)
        self.assertEqual(self.android.lifecycle, [])

    def test_second_failed_native_attempt_does_not_create_third_attempt(self):
        self.timeout_then_native(second_succeeds=False)
        def release(*args):
            self.android.busy = False
            return True
        with patch.object(self.module, 'recover_stale_session', side_effect=release) as recover:
            with self.assertRaises(RemoteError):
                self.run_install()
        recover.assert_called_once()
        self.assertEqual(len(self.android.mutations), 2)

    def test_failed_native_without_pending_session_is_not_replayed(self):
        self.android.native_error = RemoteError('native command failed')
        self.android.result_state = False
        with patch.object(self.module, 'recover_stale_session') as recover:
            with self.assertRaises(RemoteError):
                self.run_install()
        recover.assert_not_called()
        self.assert_one_native_write()

    def test_unconfirmed_session_release_cannot_authorize_native_retry(self):
        self.timeout_then_native()
        with patch.object(self.module, 'recover_stale_session', return_value=False) as recover:
            with self.assertRaises(RemoteError):
                self.run_install()
        recover.assert_called_once()
        self.assert_one_native_write()

    def test_same_install_job_can_restart_device_at_most_once(self):
        self.android.busy = True
        self.timeout_then_native()
        with patch.object(self.module, 'recover_stale_session', side_effect=self.stale_proof()) as recover, \
                patch.object(self.module, 'verify_stalled_session') as verify:
            with self.assertRaisesRegex(RemoteError, 'requires a device restart'):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(recover.call_count, 2)
        verify.assert_called_once()
        self.assertEqual(self.android.lifecycle, ['stop', 'up'])
        self.assert_one_native_write()

    def test_recent_session_gets_wait_without_device_restart(self):
        self.android.busy = True
        def pending(*args):
            self.android.busy = False
            raise self.module.SessionRecent(3)
        with patch.object(self.module, 'recover_stale_session', side_effect=pending):
            result = self.run_install(_can_restart=lambda: True)
        self.assertIs(result[1], True)
        self.assertEqual(self.android.lifecycle, [])
        self.assert_one_native_write()

    def test_continuously_recent_session_stops_at_total_deadline(self):
        self.android.busy = True
        with patch.object(self.module, 'recover_stale_session',
                          side_effect=self.module.SessionRecent(15)), \
                patch.object(self.module, 'INSTALL_DEADLINE_SECONDS', 12):
            with self.assertRaisesRegex(RemoteError, 'deadline'):
                self.run_install(_can_restart=lambda: True)
        self.assertEqual(self.android.lifecycle, [])
        self.assertEqual(self.android.mutations, [])


class ManifestSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_helper()

    def test_manifest_belongs_to_the_exact_selected_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'selected.apk'
            source.write_bytes(b'fake APK bytes')
            expected = dict(sha256=hashlib.sha256(source.read_bytes()).hexdigest(), size=source.stat().st_size)
            result = SimpleNamespace(returncode=0, stdout=(
                f"package: name='{PACKAGE}' versionCode='45' versionName='45'\n").encode())
            with patch.object(self.module.subprocess, 'run', return_value=result) as run:
                self.assertEqual(self.module.manifest_package(source, expected), PACKAGE)
                self.assertEqual(run.call_count, 1)

    def test_wrong_bytes_stop_before_aapt(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'selected.apk'
            source.write_bytes(b'fake APK bytes')
            expected = dict(sha256='f' * 64, size=source.stat().st_size)
            with patch.object(self.module.subprocess, 'run') as run:
                with self.assertRaises(RemoteError):
                    self.module.manifest_package(source, expected)
                run.assert_not_called()

    def test_wrong_size_stops_before_aapt_with_matching_digest(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'selected.apk'
            source.write_bytes(b'fake APK bytes')
            expected = dict(sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                            size=source.stat().st_size + 1)
            with patch.object(self.module.subprocess, 'run') as run:
                with self.assertRaises(RemoteError):
                    self.module.manifest_package(source, expected)
                run.assert_not_called()

    def test_invalid_manifest_package_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'selected.apk'
            source.write_bytes(b'fake APK bytes')
            expected = dict(sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                            size=source.stat().st_size)
            for output in (b'no manifest', b"package: name='org.example;id' versionCode='45'\n"):
                with self.subTest(output=output), patch.object(
                        self.module.subprocess, 'run',
                        return_value=SimpleNamespace(returncode=0, stdout=output)):
                    with self.assertRaises(RemoteError):
                        self.module.manifest_package(source, expected)


if __name__ == '__main__':
    unittest.main()
