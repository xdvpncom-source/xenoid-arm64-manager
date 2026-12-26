"""Exercise native recovery and its read-only probe without Android or SSH."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / 'addons/apk-native-recovery'


def load(name, stage=STAGE):
    spec = importlib.util.spec_from_file_location('native_test_' + name, stage / (name + '.py'))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


class RemoteError(Exception):
    pass


class Cancelled(RemoteError):
    pass


with patch.dict(sys.modules, {
        'remote': SimpleNamespace(RemoteError=RemoteError, Cancelled=Cancelled),
        'apk_replacement': SimpleNamespace(replace_step=Mock()),
        'apks': SimpleNamespace(ApkLibrary=Mock())}):
    old = load('controller', ROOT / 'addons/apk-recovery')
    with patch.dict(sys.modules, {'__APK_RECOVERY_MODULE__': old}):
        ctl = load('controller')
probe = load('probe')
patcher = load('patch')
ctl.PROBE_SOURCE = 'read_only_probe'
PACKAGE = 'org.example.qa'
IDENTITY = {'instance_id': '01234567-89ab-cdef-0123-456789abcdef',
            'resource_tag': '012345abcdef', 'container_id': 'a' * 64}
SHA = 'b' * 64
PATH = '/data/app/~~opaque/org.example.qa-first/base.apk'
NEW_PATH = '/data/app/~~opaque/org.example.qa-second/base.apk'


def response(state='installed', path=PATH, pid=123, busy=False, system=False,
             installer='com.android.vending'):
    return {'ok': True, 'device_id': 5, 'binding': dict(IDENTITY), 'package': PACKAGE,
            'sha256': SHA, 'result': state, 'path': None if state == 'absent' else path,
            'actual_sha256': None if state == 'absent' else ('c' * 64 if state == 'mismatch' else SHA),
            'update_time': None if state == 'absent' else '2026-12-19 01:00:00', 'runtime_pid': pid,
            'busy': busy, 'system': system, 'installer': None if state == 'absent' else installer}


def request(pid=None):
    return {'device_id': 5, 'binding': dict(IDENTITY), 'package': PACKAGE,
            'sha256': SHA, 'runtime_pid': pid}


class StreamingSSH:
    """Model remote.exec output retention while still sending log chunks."""
    def __init__(self, payload, code=1):
        self.payload = payload
        self.code = code
        self.root = Mock(side_effect=self._root)

    def _root(self, _command, *, timeout, capture=None, log=None):
        if log is not None:
            log(self.payload)
        retained = b'' if capture is None else self.payload[:capture]
        return SimpleNamespace(code=self.code, stdout=retained)


def streaming_fleet(ssh, arguments, log, timeout=180, launcher='xenoid-fleet', description=None):
    """The production Jobs._fleet sequence, including its capture=None contract."""
    log.check()
    log.write('$ ' + (description or shlex.join([launcher, *arguments])) + '\n', force=True)
    stream = log.ring()
    try:
        result = ssh.root([launcher, *arguments], timeout=timeout, capture=None, log=stream)
    finally:
        stream(b'')
    log.check()
    if result.code:
        raise RemoteError(f'xenoid-fleet exited with status {result.code}')
    return result


class NativeController(unittest.TestCase):
    def setUp(self):
        self.jobs, self.ssh, self.log = Mock(), Mock(), Mock()
        self.previous = {'apk_id': 7, 'sha256': 'c' * 64}
        self.identity = dict(IDENTITY)
        self.old = {'sha256': 'c' * 64}
        self.new = {'sha256': SHA}
        self.parameters = {}
        self.proof = {'ok': True, 'previous_package': PACKAGE, 'user': 0}
        self.jobs.storage.installed_apk_binding.return_value = self.previous
        self.events = []
        self.state = response()
        self.retire = self.replace('replace_step', side_effect=self.preparation)
        self.manifest = self.replace('manifest_name', return_value=PACKAGE)
        self.probe = self.replace('probe', side_effect=self.observe)
        sleeping = patch.object(ctl.time, 'sleep')
        self.sleep = sleeping.start()
        self.addCleanup(sleeping.stop)
        self.target = '/tmp/xenoid-fleet-apk.0123456789/package.apk'
        self.jobs._fleet.side_effect = self.native

    def replace(self, name, **kwargs):
        p = patch.object(ctl, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def preparation(self, *_args):
        self.events.append(('retire',))
        return self.proof

    def observe(self, _ssh, _request):
        self.events.append(('read', self.state['result']))
        return copy.deepcopy(self.state)

    def native(self, _connection, argv, *_args, **kwargs):
        self.assertEqual(kwargs, {'launcher': '/usr/local/bin/xenoid-fleet', 'timeout': 180})
        self.events.append((argv[-2], argv[-1]))
        self.state = response('absent') if argv[-2] == 'uninstall' else response(path=NEW_PATH)

    def call(self):
        return ctl.install(self.jobs, self.ssh, 41, 5, self.identity, self.previous,
                           self.old, self.new, {'source': '/tmp/original.apk', **self.parameters},
                           self.target, self.log)

    def timeout(self, operation='install', complete=True):
        payload = {'ok': False, 'error': 'rootd_command_timeout', 'errorCode': 'rootd_command_timeout'}
        if operation == 'install':
            payload['source'] = self.target
        streaming = StreamingSSH(json.dumps(payload).encode())
        self.ssh.root.side_effect = streaming.root
        def native(connection, argv, *args, **kwargs):
            if argv[-2] != operation or complete:
                self.native(connection, argv, *args, **kwargs)
            else:
                self.events.append((argv[-2], argv[-1]))
            if argv[-2] == operation:
                streaming_fleet(connection, argv, self.log, timeout=180,
                                launcher='/usr/local/bin/xenoid-fleet')
        self.jobs._fleet.side_effect = native

    def assert_native_calls(self, operations=('uninstall', 'install')):
        calls = self.jobs._fleet.call_args_list
        self.assertEqual([call.args[1][-2] for call in calls], list(operations))
        for call in calls:
            op, argument = call.args[1][-2:]
            self.assertEqual(call.args[1], ['run', '5', '--', 'app', op, argument])
            self.assertEqual(argument, PACKAGE if op == 'uninstall' else self.target)
            self.assertEqual(call.kwargs, {'launcher': '/usr/local/bin/xenoid-fleet', 'timeout': 180})

    def test_existing_same_bytes_are_removed_then_installed_fresh_in_both_modes(self):
        for allow in (True, False):
            with self.subTest(allow=allow):
                self.state = response()
                self.events.clear()
                self.jobs._fleet.reset_mock()
                self.parameters = {'allow_recovery': allow}
                self.assertEqual(self.call(), (self.proof, False))
                self.assert_native_calls()
                self.assertEqual(self.events, [
                    ('read', 'installed'), ('retire',), ('read', 'installed'),
                    ('uninstall', PACKAGE), ('read', 'absent'),
                    ('install', self.target), ('read', 'installed')])

    def test_absent_package_skips_uninstall_and_uses_one_native_install(self):
        self.state = response('absent')
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_native_calls(('install',))
        self.assertEqual(self.events[-2:], [('install', self.target), ('read', 'installed')])

    def test_incoming_manifest_package_is_used_even_if_prior_label_differs(self):
        self.previous['name'] = 'another-file-name.apk'
        self.proof['previous_package'] = 'org.other.previous'
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_native_calls()

    def test_existing_different_bytes_are_replaced_through_same_fresh_sequence(self):
        self.state = response('mismatch')
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_native_calls()
        self.assertEqual(self.events[-4:], [('uninstall', PACKAGE), ('read', 'absent'),
                                            ('install', self.target), ('read', 'installed')])

    def test_unknown_busy_system_or_manifest_failure_prevents_all_mutations(self):
        for state in (response(busy=True), response(system=True)):
            with self.subTest(state=state):
                self.state = state
                with self.assertRaises(RemoteError):
                    self.call()
        self.probe.side_effect = RemoteError('read unavailable')
        with self.assertRaisesRegex(RemoteError, 'read unavailable'):
            self.call()
        self.probe.side_effect = self.observe
        for invalid in (None, '', 'not a package', 'org.example.qa;rm'):
            self.manifest.return_value = invalid
            with self.subTest(invalid=invalid), self.assertRaises(RemoteError):
                self.call()
        self.manifest.side_effect = RemoteError('APK changed')
        with self.assertRaises(RemoteError):
            self.call()
        self.retire.assert_not_called()
        self.jobs._fleet.assert_not_called()

    def test_pending_retirement_retries_preparation_then_native_fresh_sequence(self):
        self.retire.side_effect = [RemoteError(ctl.PENDING), RemoteError(ctl.PENDING), self.proof]
        self.assertEqual(self.call(), (self.proof, False))
        self.assertEqual(self.retire.call_count, 3)
        self.assert_native_calls()
        self.sleep.assert_any_call(1)
        self.sleep.assert_any_call(2)

    def test_native_only_pending_retirement_stops_after_first_error(self):
        self.parameters = {'allow_recovery': False}
        self.retire.side_effect = RemoteError(ctl.PENDING)
        with self.assertRaisesRegex(RemoteError, 'superseded_apk_regeneration_pending'):
            self.call()
        self.retire.assert_called_once()
        self.jobs._fleet.assert_not_called()

    def test_retirement_exhaustion_never_starts_install(self):
        self.retire.side_effect = RemoteError(ctl.PENDING)
        with self.assertRaisesRegex(RemoteError, 'superseded_apk_regeneration_pending'):
            self.call()
        self.assertEqual(self.retire.call_count, len(ctl.DELAYS) + 1)
        self.jobs._fleet.assert_not_called()

    def test_install_timeout_confirms_late_exact_fresh_completion_without_replay(self):
        self.timeout()
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_native_calls()
        self.ssh.root.assert_called_once()
        self.assertEqual(self.probe.call_args.args[1]['runtime_pid'], 123)

    def test_hash_match_without_original_installer_is_not_success_in_either_mode(self):
        native = self.native
        def incorrect_installer(*args, **kwargs):
            native(*args, **kwargs)
            if args[1][-2] == 'install':
                self.state['installer'] = installer
        self.jobs._fleet.side_effect = incorrect_installer
        for allow in (True, False):
            for installer in (None, 'com.android.shell', 'org.other.store'):
                with self.subTest(allow=allow, installer=installer):
                    self.state = response('absent')
                    self.jobs._fleet.reset_mock()
                    self.parameters = {'allow_recovery': allow}
                    with self.assertRaisesRegex(RemoteError, 'installation remains unconfirmed'):
                        self.call()
                    self.assert_native_calls(('install',))

    def test_late_completion_with_wrong_installer_is_not_accepted_or_replayed(self):
        native = self.native
        def incorrect_installer(*args, **kwargs):
            native(*args, **kwargs)
            if args[1][-2] == 'install':
                self.state['installer'] = 'com.android.shell'
        self.native = incorrect_installer
        self.timeout()
        with self.assertRaisesRegex(RemoteError, 'installation remains unconfirmed'):
            self.call()
        self.assert_native_calls()
        self.ssh.root.assert_called_once()

    def test_late_installer_metadata_is_observed_without_another_install(self):
        self.timeout()
        observed = self.observe
        install_reads = []
        def staged_read(*args):
            value = observed(*args)
            if value['path'] == NEW_PATH:
                install_reads.append(value)
                if len(install_reads) == 1:
                    value['installer'] = None
            return value
        self.probe.side_effect = staged_read
        self.assertEqual(self.call(), (self.proof, False))
        self.assertEqual(len(install_reads), 2)
        self.assert_native_calls()
        self.ssh.root.assert_called_once()

    def test_uninstall_timeout_confirms_absence_then_installs_once(self):
        self.timeout('uninstall')
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_native_calls()
        self.ssh.root.assert_called_once()

    def test_uncertain_uninstall_never_replays_or_starts_install(self):
        self.timeout('uninstall', complete=False)
        with self.assertRaisesRegex(RemoteError, 'removal remains unconfirmed'):
            self.call()
        self.assert_native_calls(('uninstall',))
        self.ssh.root.assert_called_once()

    def test_uncertain_install_never_replays(self):
        self.timeout('install', complete=False)
        with self.assertRaisesRegex(RemoteError, 'installation remains unconfirmed'):
            self.call()
        self.assert_native_calls()
        self.ssh.root.assert_called_once()

    def test_successful_uninstall_reply_still_requires_absence_before_install(self):
        def no_change(_connection, argv, *_args, **_kwargs):
            self.events.append((argv[-2], argv[-1]))
        self.jobs._fleet.side_effect = no_change
        with self.assertRaisesRegex(RemoteError, 'removal remains unconfirmed'):
            self.call()
        self.assert_native_calls(('uninstall',))

    def test_native_only_errors_return_without_late_readback_or_replay(self):
        self.parameters = {'allow_recovery': False}
        for operation, reads in (('uninstall', 2), ('install', 3)):
            with self.subTest(operation=operation):
                self.state = response()
                self.probe.reset_mock()
                self.jobs._fleet.reset_mock()
                self.timeout(operation)
                with self.assertRaisesRegex(RemoteError, 'xenoid-fleet exited'):
                    self.call()
                self.assert_native_calls(('uninstall',) if operation == 'uninstall' else ('uninstall', 'install'))
                self.assertEqual(self.probe.call_count, reads)

    def test_other_native_errors_propagate_without_readback_retry(self):
        self.jobs._fleet.side_effect = RemoteError('rootd rejected')
        with self.assertRaisesRegex(RemoteError, 'rootd rejected'):
            self.call()
        self.assert_native_calls(('uninstall',))
        self.assertEqual(self.probe.call_count, 2)

    def test_cancellation_always_propagates(self):
        for operation in (self.retire, self.probe, self.jobs._fleet):
            with self.subTest(operation=operation):
                self.retire.side_effect = self.preparation
                self.probe.side_effect = self.observe
                self.jobs._fleet.side_effect = self.native
                operation.side_effect = Cancelled('cancelled')
                with self.assertRaises(Cancelled):
                    self.call()

    def test_known_bad_binding_and_identity_prevent_retirement_and_native(self):
        self.jobs.storage.installed_apk_binding.return_value = None
        with self.assertRaisesRegex(RemoteError, 'binding changed'):
            self.call()
        self.jobs.storage.installed_apk_binding.return_value = self.previous
        self.identity['container_id'] = 'hostile'
        with self.assertRaisesRegex(RemoteError, 'identity is unverified'):
            self.call()
        self.retire.assert_not_called()
        self.jobs._fleet.assert_not_called()
        self.probe.assert_not_called()

    def test_binding_change_during_baseline_prevents_retirement_and_native(self):
        def baseline(*_args):
            self.jobs.storage.installed_apk_binding.return_value = None
            return response()
        self.probe.side_effect = baseline
        with self.assertRaisesRegex(RemoteError, 'binding changed'):
            self.call()
        self.retire.assert_not_called()
        self.jobs._fleet.assert_not_called()

    def test_runtime_changes_before_or_after_removal_prevent_install(self):
        self.probe.side_effect = ctl.DeviceChanged('runtime_changed')
        with self.assertRaises(ctl.DeviceChanged):
            self.call()
        self.jobs._fleet.assert_not_called()
        self.probe.side_effect = [response(), response(), ctl.DeviceChanged('runtime_changed')]
        with self.assertRaises(ctl.DeviceChanged):
            self.call()
        self.assert_native_calls(('uninstall',))

    def test_malformed_flag_prevents_any_remote_action(self):
        for value in (0, 1, None, 'false', [], {}):
            self.parameters = {'allow_recovery': value}
            with self.subTest(value=value), self.assertRaisesRegex(RemoteError, 'boolean'):
                self.call()
        self.manifest.assert_not_called()
        self.retire.assert_not_called()
        self.probe.assert_not_called()
        self.jobs._fleet.assert_not_called()

    def test_default_and_both_router_modes_forward_to_same_fresh_handler(self):
        source = (STAGE / 'routing.py').read_bytes()
        fake = SimpleNamespace(install=Mock(return_value=('fresh', False)))
        with patch.dict(sys.modules, {
                '__APK_RECOVERY_MODULE__': fake,
                'remote': SimpleNamespace(RemoteError=RemoteError)}):
            route = {}
            exec(compile(source, 'routing.py', 'exec'), route)
        args = (self.jobs, self.ssh, 41, 5, dict(IDENTITY), self.previous, self.old, self.new)
        for parameters in ({}, {'allow_recovery': True}, {'allow_recovery': False}):
            self.assertEqual(route['install'](*args, parameters, self.target, self.log), ('fresh', False))
            self.assertEqual(fake.install.call_args.args[8], parameters)
        for bad in (0, 1, None, 'false'):
            with self.assertRaises(RemoteError):
                route['install'](*args, {'allow_recovery': bad}, self.target, self.log)
        self.assertEqual(fake.install.call_count, 3)
        self.jobs._fleet.assert_not_called()


class NativeDeadlines(unittest.TestCase):
    def test_real_streaming_job_preserves_log_and_captures_timeout_json(self):
        for operation, source in (('install', '/tmp/upload.apk'), ('uninstall', None)):
            payload = {'ok': False, 'errorCode': 'rootd_command_timeout',
                       'error': 'rootd_command_timeout'}
            if source is not None:
                payload['source'] = source
            data = json.dumps(payload).encode()
            ssh = StreamingSSH(data)
            attempt = ctl.NativeAttempt(ssh, '/tmp/upload.apk', operation)
            log = Mock()
            with self.subTest(operation=operation), self.assertRaisesRegex(RemoteError, 'status 1'):
                streaming_fleet(attempt, ['run', '5', '--', 'app', operation, source or PACKAGE],
                                log, timeout=180, launcher='/usr/local/bin/xenoid-fleet')
            self.assertTrue(attempt.timed_out)
            ssh.root.assert_called_once()
            self.assertEqual(ssh.root.call_args.kwargs['capture'], 65536)
            self.assertEqual(ssh.root.call_args.kwargs['timeout'], 180)
            self.assertIs(ssh.root.call_args.kwargs['log'], log.ring.return_value)
            self.assertEqual(log.ring.return_value.call_args_list[-1].args, (b'',))
            self.assertIn(data, [c.args[0] for c in log.ring.return_value.call_args_list])

    def test_streaming_capture_does_not_reclassify_other_native_errors(self):
        for payload in ({'ok': False, 'error': 'unrelated', 'errorCode': 'unrelated'},
                        {'ok': False, 'source': '/tmp/other.apk',
                         'error': 'rootd_command_timeout', 'errorCode': 'rootd_command_timeout'}):
            ssh = StreamingSSH(json.dumps(payload).encode())
            attempt = ctl.NativeAttempt(ssh, '/tmp/upload.apk', 'install')
            with self.subTest(payload=payload), self.assertRaises(RemoteError):
                streaming_fleet(attempt, ['run', '5', '--', 'app', 'install', '/tmp/upload.apk'], Mock())
            self.assertFalse(attempt.timed_out)
            self.assertEqual(ssh.root.call_args.kwargs['capture'], 65536)

    def test_explicit_capture_limit_is_preserved(self):
        ssh = StreamingSSH(b'{}')
        attempt = ctl.NativeAttempt(ssh, '/tmp/upload.apk', 'install')
        attempt.root(['installer'], timeout=180, capture=2048)
        self.assertEqual(ssh.root.call_args.kwargs['capture'], 2048)

    def test_structured_install_timeout_requires_exact_upload(self):
        for source, expected in (('/tmp/upload.apk', True), ('/tmp/another.apk', False)):
            ssh = Mock()
            ssh.root.return_value = SimpleNamespace(code=1, stdout=json.dumps({
                'ok': False, 'source': source, 'errorCode': 'rootd_command_timeout',
                'error': 'rootd_command_timeout'}).encode())
            attempt = ctl.NativeAttempt(ssh, '/tmp/upload.apk', 'install')
            attempt.root(['installer'], timeout=180)
            self.assertEqual(attempt.timed_out, expected)

    def test_uninstall_timeout_rejects_unexpected_source_or_error(self):
        for addition, expected in (({}, True), ({'source': '/tmp/upload.apk'}, False),
                                   ({'error': 'other'}, False)):
            ssh = Mock()
            ssh.root.return_value = SimpleNamespace(code=1, stdout=json.dumps({
                'ok': False, 'errorCode': 'rootd_command_timeout', 'error': 'rootd_command_timeout',
                **addition}).encode())
            attempt = ctl.NativeAttempt(ssh, '/tmp/upload.apk', 'uninstall')
            attempt.root(['uninstall'], timeout=180)
            self.assertEqual(attempt.timed_out, expected)

    def test_transport_timeout_must_match_exact_command_deadline(self):
        deadline = 'SSH exceeded its 180-second deadline. Remote completion was not confirmed.'
        for timeout, message, expected in ((180, deadline, True), (179, deadline, False),
                                           (180, 'unrelated SSH problem', False)):
            ssh = Mock()
            ssh.root.side_effect = RemoteError(message)
            attempt = ctl.NativeAttempt(ssh, '/tmp/upload.apk', 'install')
            with self.assertRaises(RemoteError):
                attempt.root(['installer'], timeout=timeout)
            self.assertEqual(attempt.timed_out, expected)


class ProbeResponse(unittest.TestCase):
    def setUp(self):
        self.ssh = Mock()
        self.ssh.root.return_value = SimpleNamespace(code=0, stdout=json.dumps(response()).encode())

    def test_valid_readback_is_bound_to_runtime(self):
        self.assertEqual(ctl.probe(self.ssh, request(123)), response())
        args, kwargs = self.ssh.root.call_args
        self.assertEqual(args[0], ['python3', '-B', '-c', ctl.PROBE_SOURCE])
        self.assertEqual(json.loads(kwargs['stdin']), request(123))

    def test_identity_pid_digest_and_path_forgery_are_rejected(self):
        for key, bad in (
                ('device_id', True), ('device_id', 6), ('runtime_pid', False), ('runtime_pid', 124),
                ('binding', {**IDENTITY, 'container_id': 'd' * 64}), ('package', 'org.other.qa'),
                ('sha256', 'd' * 64), ('actual_sha256', 'c' * 64),
                ('path', '/data/app/org.example.qa-x/../base.apk'), ('path', '/data/app/other/base.apk'),
                ('path', '/data/app/ org.example.qa-x/base.apk'), ('result', 'unknown'),
                ('busy', 0), ('busy', 'false'), ('system', 1), ('system', None),
                ('installer', 0), ('installer', ''), ('installer', 'not a package'),
                ('installer', ['com.android.vending'])):
            with self.subTest(key=key, bad=bad):
                obj = response()
                obj[key] = bad
                self.ssh.root.return_value.stdout = json.dumps(obj).encode()
                with self.assertRaises(RemoteError):
                    ctl.probe(self.ssh, request(123))

    def test_absent_response_cannot_hide_a_path_or_hash(self):
        for key, bad in (('path', PATH), ('actual_sha256', SHA), ('update_time', 'now'),
                         ('installer', 'com.android.vending')):
            obj = response('absent')
            obj[key] = bad
            self.ssh.root.return_value.stdout = json.dumps(obj).encode()
            with self.subTest(key=key), self.assertRaises(RemoteError):
                ctl.probe(self.ssh, request())

    def test_missing_installer_field_cannot_confirm_installation(self):
        obj = response()
        del obj['installer']
        self.ssh.root.return_value.stdout = json.dumps(obj).encode()
        with self.assertRaises(RemoteError):
            ctl.probe(self.ssh, request())

    def test_previous_installer_is_valid_metadata_for_replacement(self):
        for installer in (None, 'android', 'com.android.shell'):
            obj = response(installer=installer)
            self.ssh.root.return_value.stdout = json.dumps(obj).encode()
            with self.subTest(installer=installer):
                self.assertEqual(ctl.probe(self.ssh, request()), obj)

    def test_malformed_or_failed_probe_result_never_acknowledges(self):
        for code, raw in ((1, json.dumps(response()).encode()), (0, b'not-json'),
                          (0, b'null'), (0, b'[]'), (0, b'{"ok":false}')):
            self.ssh.root.return_value = SimpleNamespace(code=code, stdout=raw)
            with self.subTest(code=code, raw=raw), self.assertRaises(RemoteError):
                ctl.probe(self.ssh, request())

    def test_remote_runtime_change_is_not_a_transient_read_failure(self):
        for reason in ('instance_changed', 'container_changed', 'runtime_changed'):
            self.ssh.root.return_value = SimpleNamespace(
                code=0, stdout=json.dumps({'ok': False, 'error': reason}).encode())
            with self.subTest(reason=reason), self.assertRaises(ctl.DeviceChanged):
                ctl.probe(self.ssh, request())


class ReadOnlyGuestProbe(unittest.TestCase):
    def setUp(self):
        self.manager = Mock()
        self.manager.context = SimpleNamespace(instance_id=IDENTITY['instance_id'],
                                               resource_tag=IDENTITY['resource_tag'])
        self.manager._owned_container_record.return_value = ({
            'Id': IDENTITY['container_id'], 'State': {'Running': True, 'Pid': 123}}, None)
        self.answer = {
            ('getprop', 'sys.boot_completed'): '1',
            ('am', 'get-current-user'): '0',
            ('pm', 'list', 'users'): 'Users:\n\tUserInfo{0:Owner:13} running',
            ('pm', 'list', 'packages', '-f', '-u', '--user', '0'):
                'package:/system/framework/framework-res.apk=android\npackage:' + PATH + '=' + PACKAGE,
            ('pm', 'path', '--user', '0', PACKAGE): 'package:' + PATH,
            ('sha256sum', PATH): SHA + '  ' + PATH,
            ('dumpsys', 'package', PACKAGE): '    lastUpdateTime=2026-12-19 01:00:00\n',
            ('pm', 'list', 'packages', '-i', '--user', '0', PACKAGE):
                'package:' + PACKAGE + ' installer=com.android.vending',
            ('pm', 'list', 'packages', '-s', '-u', '--user', '0'): 'package:android',
            ('dumpsys', 'package', 'installs'): 'Active install sessions:\n\nFinalized install sessions:\n',
        }
        self.calls = []
        def read_only(command, **_kwargs):
            self.assertEqual(command[:3], ['docker', 'exec', IDENTITY['container_id']])
            args = tuple(command[3:])
            self.calls.append(args)
            self.assertIn(args, self.answer, 'unexpected command, possible mutation')
            return SimpleNamespace(returncode=0, stdout=self.answer[args].encode())
        p = patch.object(probe.subprocess, 'run', side_effect=read_only)
        p.start()
        self.addCleanup(p.stop)

    def test_installed_probe_only_runs_allowlisted_read_commands(self):
        result = probe.Probe(self.manager, request()).inspect()
        self.assertEqual(result, response())
        self.assertEqual(self.manager._owned_container_record.call_count, 2)
        self.assertNotIn(('pm', 'install'), self.calls)

    def test_installer_query_matches_full_package_and_normalizes_whitespace(self):
        field = ('pm', 'list', 'packages', '-i', '--user', '0', PACKAGE)
        self.answer[field] = (f'package:{PACKAGE}.debug installer=com.android.shell\n'
                              f'  package:{PACKAGE}\tinstaller=com.android.vending\n')
        self.assertEqual(probe.Probe(self.manager, request()).inspect()['installer'],
                         'com.android.vending')

    def test_installer_query_rejects_missing_ambiguous_or_malformed_target(self):
        field = ('pm', 'list', 'packages', '-i', '--user', '0', PACKAGE)
        correct = f'package:{PACKAGE} installer=com.android.vending'
        for value in ('', correct + '\n' + correct,
                      f'package:{PACKAGE}.debug installer=com.android.vending',
                      f'package:{PACKAGE} installer=', correct + ' extra=field',
                      f'package:{PACKAGE} installer=bad/name'):
            with self.subTest(value=value):
                self.answer[field] = value
                with self.assertRaisesRegex(RuntimeError, 'invalid_installer_response'):
                    probe.Probe(self.manager, request()).inspect()

    def test_unset_and_other_installers_remain_visible_to_controller(self):
        field = ('pm', 'list', 'packages', '-i', '--user', '0', PACKAGE)
        for reported, expected in (('null', None), ('com.android.shell', 'com.android.shell')):
            with self.subTest(reported=reported):
                self.answer[field] = f'package:{PACKAGE} installer={reported}'
                result = probe.Probe(self.manager, request()).inspect()
                self.assertEqual(result['installer'], expected)
                self.assertEqual(result['result'], 'installed')

    def test_absent_probe_requires_complete_package_listing(self):
        self.answer[('pm', 'list', 'packages', '-f', '-u', '--user', '0')] = \
            'package:/system/framework/framework-res.apk=android'
        self.assertEqual(probe.Probe(self.manager, request()).inspect(), response('absent'))
        self.assertFalse(any(c[0] == 'sha256sum' or c == ('dumpsys', 'package', PACKAGE)
                             or c == ('pm', 'list', 'packages', '-i', '--user', '0', PACKAGE)
                             for c in self.calls))
        self.answer[('pm', 'list', 'packages', '-f', '-u', '--user', '0')] = ''
        with self.assertRaisesRegex(RuntimeError, 'incomplete_package_listing'):
            probe.Probe(self.manager, request()).inspect()

    def test_guest_runtime_or_instance_changes_are_rejected(self):
        self.manager.context.instance_id = 'ffffffff-ffff-ffff-ffff-ffffffffffff'
        with self.assertRaisesRegex(RuntimeError, 'instance_changed'):
            probe.Probe(self.manager, request()).inspect()
        self.assertEqual(self.calls, [])
        self.manager.context.instance_id = IDENTITY['instance_id']
        first = self.manager._owned_container_record.return_value
        second = copy.deepcopy(first)
        second[0]['State']['Pid'] = 124
        self.manager._owned_container_record.side_effect = [first, second]
        with self.assertRaisesRegex(RuntimeError, 'runtime_changed'):
            probe.Probe(self.manager, request()).inspect()

    def test_probe_request_rejects_hostile_identity_before_any_command(self):
        cases = []
        for field, bad in (('device_id', True), ('device_id', 0), ('runtime_pid', True),
                           ('runtime_pid', -1), ('sha256', 'A' * 64),
                           ('package', 'org.example.qa;rm -rf /')):
            x = request()
            x[field] = bad
            cases.append(x)
        for field, bad in (('instance_id', '../'), ('resource_tag', 'x' * 12), ('container_id', 'b' * 63)):
            x = request()
            x['binding'][field] = bad
            cases.append(x)
        for x in cases:
            with self.subTest(x=x), self.assertRaises(RuntimeError):
                probe.validate(x)
        self.assertEqual(self.calls, [])

    def test_active_sessions_and_system_packages_are_reported(self):
        self.answer[('pm', 'list', 'packages', '-s', '-u', '--user', '0')] += '\npackage:' + PACKAGE
        self.answer[('dumpsys', 'package', 'installs')] = (
            'Active install sessions:\n  Active Session 8:\n'
            '    mDestroyed=false isStaged=false\nFinalized install sessions:\n')
        result = probe.Probe(self.manager, request()).inspect()
        self.assertTrue(result['busy'] and result['system'])

    def test_new_session_appearing_during_hash_read_is_still_busy(self):
        with patch.object(probe.Probe, 'active', side_effect=[False, True]) as active:
            self.assertTrue(probe.Probe(self.manager, request()).inspect()['busy'])
        self.assertEqual(active.call_count, 2)

    def test_unknown_install_sessions_cannot_report_idle(self):
        self.answer[('dumpsys', 'package', 'installs')] = 'unrecognized package manager output'
        with self.assertRaisesRegex(RuntimeError, 'unknown_installer_state'):
            probe.Probe(self.manager, request()).inspect()

    def test_destroyed_non_staged_session_is_idle_but_unrecognized_or_staged_is_busy(self):
        session = ('Active install sessions:\n  Active Session 8:\n'
                   '    mDestroyed=true isStaged=false\nFinalized install sessions:\n')
        field = ('dumpsys', 'package', 'installs')
        self.answer[field] = session
        self.assertFalse(probe.Probe(self.manager, request()).inspect()['busy'])
        self.answer[field] = session.replace('isStaged=false', 'isStaged=true')
        self.assertTrue(probe.Probe(self.manager, request()).inspect()['busy'])
        self.answer[field] = session.replace('mDestroyed=true', 'unrecognized=value')
        self.assertTrue(probe.Probe(self.manager, request()).inspect()['busy'])


class Rendering(unittest.TestCase):
    def sources(self):
        return ((STAGE / 'controller.py').read_bytes(), (STAGE / 'probe.py').read_bytes(),
                (STAGE / 'routing.py').read_bytes())

    def test_content_addressed_render_preserves_every_other_job_line(self):
        original = ('from ' + patcher.PREVIOUS_ROUTER + ' import install as install_apk_with_readback\n'
                    'unchanged = True\n').encode()
        with patch.object(patcher, 'PINNED', {'jobs.py': hashlib.sha256(original).hexdigest()}):
            result = patcher.render({'jobs.py': original}, *self.sources())
        self.assertEqual(set(result), {'jobs.py'} | {k for k in result if k.startswith('panel_apk_')})
        self.assertEqual(len(result), 3)
        for key, raw in result.items():
            if key != 'jobs.py':
                self.assertTrue(key.endswith(hashlib.sha256(raw).hexdigest() + '.py'))
        self.assertEqual(result['jobs.py'].splitlines()[1:], original.splitlines()[1:])
        native_name = next(k[:-3] for k in result if k.startswith('panel_apk_native_recovery_'))
        route_name = next(k[:-3] for k in result if k.startswith('panel_apk_install_mode_'))
        self.assertIn(('from ' + native_name + ' import install').encode(), result[route_name + '.py'])
        self.assertIn(('from ' + route_name + ' import install').encode(), result['jobs.py'])

    def test_unknown_source_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'unsupported_panel_sources'):
            patcher.render({'jobs.py': b'unknown=1\n'}, *self.sources())

    @unittest.skipUnless(os.environ.get('XENOID_APK_NATIVE_JOBS_FIXTURE'), 'Complete jobs fixture is optional')
    def test_actual_deployed_jobs_render(self):
        source = Path(os.environ['XENOID_APK_NATIVE_JOBS_FIXTURE']).read_bytes()
        result = patcher.render({'jobs.py': source}, *self.sources())
        self.assertEqual(len(result), 3)
        for path, code in result.items():
            compile(code, path, 'exec')


if __name__ == '__main__':
    unittest.main()
