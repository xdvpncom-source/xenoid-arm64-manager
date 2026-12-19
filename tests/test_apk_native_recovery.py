"""Exercise native recovery and its read-only probe without Android or SSH."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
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


def response(state='installed', path=PATH, pid=123):
    return {'ok': True, 'device_id': 5, 'binding': dict(IDENTITY), 'package': PACKAGE,
            'sha256': SHA, 'result': state, 'path': None if state == 'absent' else path,
            'actual_sha256': None if state == 'absent' else ('c' * 64 if state == 'mismatch' else SHA),
            'update_time': None if state == 'absent' else '2026-12-19 01:00:00', 'runtime_pid': pid}


def request(pid=None):
    return {'device_id': 5, 'binding': dict(IDENTITY), 'package': PACKAGE,
            'sha256': SHA, 'runtime_pid': pid}


class NativeController(unittest.TestCase):
    def setUp(self):
        self.jobs, self.ssh, self.log = Mock(), Mock(), Mock()
        self.previous = {'apk_id': 7, 'sha256': 'c' * 64}
        self.identity = dict(IDENTITY)
        self.old = {'sha256': 'c' * 64}
        self.new = {'sha256': SHA}
        self.proof = {'ok': True, 'previous_package': PACKAGE, 'user': 0}
        self.jobs.storage.installed_apk_binding.return_value = self.previous
        self.retire = self.replace('replace_step', return_value=self.proof)
        self.manifest = self.replace('manifest_name', return_value=PACKAGE)
        self.probe = self.replace('probe', return_value=response())
        sleeping = patch.object(ctl.time, 'sleep')
        self.sleep = sleeping.start()
        self.addCleanup(sleeping.stop)
        self.target = '/tmp/xenoid-fleet-apk.0123456789/package.apk'

    def replace(self, name, **kwargs):
        p = patch.object(ctl, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def call(self):
        return ctl.install(self.jobs, self.ssh, 41, 5, self.identity, self.previous,
                           self.old, self.new, {'source': '/tmp/original.apk'}, self.target, self.log)

    def timeout(self):
        result = SimpleNamespace(code=1, stdout=json.dumps({
            'ok': False, 'source': self.target, 'error': 'rootd_command_timeout',
            'errorCode': 'rootd_command_timeout'}).encode())
        self.ssh.root.return_value = result
        def fail(connection, *_args, **_kwargs):
            connection.root(['native installer'])
            raise RemoteError('native timeout')
        self.jobs._fleet.side_effect = fail

    def assert_one_native_call(self):
        self.jobs._fleet.assert_called_once()
        self.assertEqual(self.jobs._fleet.call_args.args[1],
                         ['run', '5', '--', 'app', 'install', self.target])
        self.assertEqual(self.jobs._fleet.call_args.kwargs['launcher'], '/usr/local/bin/xenoid-fleet')

    def test_native_success_uses_one_install_and_no_post_readback(self):
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_one_native_call()
        self.probe.assert_called_once()

    def test_pending_retirement_retries_preparation_then_one_native_install(self):
        self.retire.side_effect = [RemoteError(ctl.PENDING), RemoteError(ctl.PENDING), self.proof]
        self.assertEqual(self.call(), (self.proof, False))
        self.assertEqual(self.retire.call_count, 3)
        self.assert_one_native_call()
        self.sleep.assert_any_call(1)
        self.sleep.assert_any_call(2)

    def test_retirement_exhaustion_never_starts_install(self):
        self.retire.side_effect = RemoteError(ctl.PENDING)
        with self.assertRaisesRegex(RemoteError, 'superseded_apk_regeneration_pending'):
            self.call()
        self.assertEqual(self.retire.call_count, len(ctl.DELAYS) + 1)
        self.jobs._fleet.assert_not_called()
        self.probe.assert_not_called()

    def test_changed_binding_during_retirement_never_starts_install(self):
        self.retire.side_effect = RemoteError(ctl.PENDING)
        self.jobs.storage.installed_apk_binding.return_value = None
        with self.assertRaisesRegex(RemoteError, 'binding changed'):
            self.call()
        self.jobs._fleet.assert_not_called()

    def test_native_timeout_late_completion_requires_new_path(self):
        self.timeout()
        self.probe.side_effect = [response(), response(path=NEW_PATH)]
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_one_native_call()
        self.ssh.root.assert_called_once()
        self.assertEqual(self.probe.call_args.args[1]['runtime_pid'], 123)

    def test_same_existing_artifact_does_not_confirm_timeout(self):
        self.timeout()
        with self.assertRaisesRegex(RemoteError, 'timeout remains unconfirmed'):
            self.call()
        self.assert_one_native_call()
        self.assertEqual(self.probe.call_count, 1 + len(ctl.DELAYS))
        self.ssh.root.assert_called_once()

    def test_absent_baseline_can_confirm_new_exact_install(self):
        self.timeout()
        self.probe.side_effect = [response('absent'), response()]
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_one_native_call()

    def test_mismatch_and_absent_after_timeout_do_not_confirm(self):
        for after in (response('absent'), response('mismatch', NEW_PATH)):
            with self.subTest(after=after['result']):
                self.jobs._fleet.reset_mock()
                self.timeout()
                self.probe.side_effect = [response()] + [after] * len(ctl.DELAYS)
                with self.assertRaisesRegex(RemoteError, 'timeout remains unconfirmed'):
                    self.call()
                self.assert_one_native_call()

    def test_unavailable_baseline_still_native_but_never_confirms_timeout(self):
        self.timeout()
        self.probe.side_effect = RemoteError('initial readback unavailable')
        with self.assertRaisesRegex(RemoteError, 'without initial readback'):
            self.call()
        self.assert_one_native_call()
        self.probe.assert_called_once()

    def test_other_native_error_propagates_without_readback_retry(self):
        self.jobs._fleet.side_effect = RemoteError('rootd rejected')
        with self.assertRaisesRegex(RemoteError, 'rootd rejected'):
            self.call()
        self.assert_one_native_call()
        self.probe.assert_called_once()

    def test_cancellation_always_propagates(self):
        for operation in (self.retire, self.probe, self.jobs._fleet):
            with self.subTest(operation=operation):
                self.retire.reset_mock(side_effect=True)
                self.probe.reset_mock(side_effect=True)
                self.jobs._fleet.reset_mock(side_effect=True)
                operation.side_effect = Cancelled('cancelled')
                with self.assertRaises(Cancelled):
                    self.call()

    def test_binding_changes_after_timeout_never_acknowledge(self):
        self.timeout()
        self.jobs.storage.installed_apk_binding.side_effect = [self.previous] * 3 + [None]
        with self.assertRaisesRegex(RemoteError, 'binding changed'):
            self.call()
        self.assert_one_native_call()
        self.probe.assert_called_once()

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

    def test_binding_change_during_baseline_prevents_native(self):
        def baseline(*_args):
            self.jobs.storage.installed_apk_binding.return_value = None
            return response()
        self.probe.side_effect = baseline
        with self.assertRaisesRegex(RemoteError, 'binding changed'):
            self.call()
        self.jobs._fleet.assert_not_called()

    def test_unavailable_baseline_does_not_block_known_native_success(self):
        self.probe.side_effect = RemoteError('read unavailable')
        self.assertEqual(self.call(), (self.proof, False))
        self.assert_one_native_call()

    def test_confirmed_runtime_change_prevents_native_or_late_acknowledgement(self):
        self.probe.side_effect = ctl.DeviceChanged('runtime_changed')
        with self.assertRaises(ctl.DeviceChanged):
            self.call()
        self.jobs._fleet.assert_not_called()
        self.timeout()
        self.probe.side_effect = [response(), ctl.DeviceChanged('runtime_changed')]
        with self.assertRaises(ctl.DeviceChanged):
            self.call()
        self.assert_one_native_call()

    def test_default_and_true_router_use_native_recovery_but_false_stays_native_only(self):
        router_source = (ROOT / 'addons/apk-install-mode/routing.py').read_bytes()
        fake = SimpleNamespace(install=Mock(return_value=('native-recovery', False)))
        with patch.dict(sys.modules, {
                '__APK_RECOVERY_MODULE__': fake,
                'remote': SimpleNamespace(RemoteError=RemoteError),
                'apk_replacement': SimpleNamespace(replace_step=Mock(return_value=self.proof))}):
            route = {}
            exec(compile(router_source, 'routing.py', 'exec'), route)
        args = (self.jobs, self.ssh, 41, 5, dict(IDENTITY), self.previous, self.old, self.new)
        for parameters in ({}, {'allow_recovery': True}):
            self.assertEqual(route['install'](*args, parameters, self.target, self.log),
                             ('native-recovery', False))
        for bad in (0, 1, None, 'false'):
            with self.assertRaises(RemoteError):
                route['install'](*args, {'allow_recovery': bad}, self.target, self.log)
        self.assertEqual(fake.install.call_count, 2)
        self.assertEqual(route['install'](*args, {'allow_recovery': False}, self.target, self.log),
                         (self.proof, False))
        self.assert_one_native_call()
        self.assertEqual(fake.install.call_count, 2)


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
                ('path', '/data/app/ org.example.qa-x/base.apk'), ('result', 'unknown')):
            with self.subTest(key=key, bad=bad):
                obj = response()
                obj[key] = bad
                self.ssh.root.return_value.stdout = json.dumps(obj).encode()
                with self.assertRaises(RemoteError):
                    ctl.probe(self.ssh, request(123))

    def test_absent_response_cannot_hide_a_path_or_hash(self):
        for key, bad in (('path', PATH), ('actual_sha256', SHA), ('update_time', 'now')):
            obj = response('absent')
            obj[key] = bad
            self.ssh.root.return_value.stdout = json.dumps(obj).encode()
            with self.subTest(key=key), self.assertRaises(RemoteError):
                ctl.probe(self.ssh, request())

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

    def test_absent_probe_requires_complete_package_listing(self):
        self.answer[('pm', 'list', 'packages', '-f', '-u', '--user', '0')] = \
            'package:/system/framework/framework-res.apk=android'
        self.assertEqual(probe.Probe(self.manager, request()).inspect(), response('absent'))
        self.assertFalse(any(c[0] in ('sha256sum', 'dumpsys') for c in self.calls))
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


class Rendering(unittest.TestCase):
    def sources(self):
        return ((STAGE / 'controller.py').read_bytes(), (STAGE / 'probe.py').read_bytes(),
                (ROOT / 'addons/apk-install-mode/routing.py').read_bytes())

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
