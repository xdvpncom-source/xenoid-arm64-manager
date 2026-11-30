import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('cpu_doctor_under_test', HERE / 'cpu-doctor.py')
cpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cpu)


class Tests(unittest.TestCase):
    def setUp(self):
        self.budget = cpu.load_budget()
        self.report = {'schema': 'dev.xenoid.doctor/v1', 'ok': True, 'full': False,
                       'runtimeRequired': True, 'sections': {'runtime': {'acceptance': {
                           'checks': {key: {'accepted': True} for key in cpu.CHECKS}}}}}
        self.raw = json.dumps(self.report, indent=2) + '\n'
        self.calls = []
        builder = lambda: None
        self.modules = {'backend': types.SimpleNamespace(RuntimeManager=object),
                        'live_observe': types.SimpleNamespace(LiveAcceptance=object),
                        'doctor': types.SimpleNamespace(build_doctor_report=builder),
                        'cli': types.SimpleNamespace(__file__='qualified-cli.py',
                                                     build_doctor_report=builder,
                                                     main=self.cli)}

    def cli(self, args):
        self.calls.append(args)
        print(self.raw, end='')
        return 0 if self.report['ok'] else 1

    def execute(self):
        @contextlib.contextmanager
        def context(*args):
            yield {'schema': self.budget.POLICY, 'ordinaryLiveDeadlineSeconds': 300,
                   'acceptancePredicatesChanged': False, 'calls': []}
        with patch.object(self.budget, 'qualify_sources', return_value={
                'backend': {'path': '/not-emitted', 'sha256': 'a' * 64}}), \
             patch.object(self.budget, 'natural_budget', side_effect=context), \
             patch.object(Path, 'read_bytes', return_value=b'qualified-cli'), \
             patch.object(cpu, 'CLI_SHA256', cpu.digest(b'qualified-cli')):
            return cpu.execute('phone-1', Path('/selected-project'), self.modules, self.budget)

    def test_original_api_report_and_exit_are_preserved(self):
        envelope, code = self.execute()
        self.assertEqual(code, 0)
        self.assertEqual(envelope['doctor'], self.report)
        self.assertEqual(self.calls, [['--instance', 'phone-1', 'doctor', '--require-runtime']])
        p = envelope['diagnosticPolicy']
        self.assertTrue(p['acceptanceKeysPreserved'])
        self.assertEqual(p['acceptanceCheckCount'], 41)
        self.assertEqual(p['reportRawSha256'], cpu.digest(self.raw.encode()))
        self.assertFalse(p['unmodifiedDefaultDoctorClaim'])
        self.assertNotIn('/not-emitted', json.dumps(envelope))

    def test_failed_checks_and_exit_are_never_promoted(self):
        self.report['ok'] = False
        self.report['sections']['runtime']['acceptance']['checks']['coldProfile'] = {
            'accepted': False, 'error': 'cold_profile_mismatch'}
        self.raw = json.dumps(self.report) + '\n'
        envelope, code = self.execute()
        self.assertEqual(code, 1)
        self.assertFalse(envelope['doctor']['ok'])
        self.assertEqual(envelope['doctor'], self.report)

    def test_process_environment_is_restored(self):
        with patch.dict(os.environ, {'XENOID_PROJECT': '/previous'}):
            self.execute()
            self.assertEqual(os.environ['XENOID_PROJECT'], '/previous')

    def test_source_mismatch_refuses_before_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            path = project / 'src/xenoid/backend.py'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'foreign-source')
            with self.assertRaisesRegex(ValueError, 'backend_source_changed'):
                cpu.load_owner(project, self.budget)
        self.assertEqual(self.calls, [])

    def test_changed_helper_is_rejected(self):
        with patch.object(Path, 'read_bytes', return_value=b'foreign-budget'):
            with self.assertRaisesRegex(ValueError, 'budget_helper_source_changed'):
                cpu.load_budget()

    def test_no_full_lifecycle_or_timeout_override_arguments(self):
        for flag in ['--full', '--up', '--timeout']:
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    cpu.main(['--project-root', '/', '--instance', 'phone-1', flag])
            self.assertEqual(error.exception.code, 2)

    def test_main_refusal_emits_no_fake_doctor(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(cpu, 'load_owner', side_effect=ValueError('native_source_changed')), \
             contextlib.redirect_stdout(io.StringIO()) as stream:
            code = cpu.main(['--project-root', folder, '--instance', 'phone-1'])
        self.assertEqual(code, 2)
        envelope = json.loads(stream.getvalue())
        self.assertIsNone(envelope['doctor'])
        self.assertFalse(envelope['diagnosticPolicy']['qualified'])


@unittest.skipUnless(os.environ.get('XENOID_TEST_PROJECT'), 'set XENOID_TEST_PROJECT to the qualified native checkout')
class OriginalOwner(unittest.TestCase):
    def test_real_cli_main_runs_only_ordinary_runtime_doctor(self):
        budget = cpu.load_budget()
        project = Path(os.environ['XENOID_TEST_PROJECT']).resolve()
        modules = cpu.load_owner(project, budget)
        owner = modules['cli']
        report = {'schema': 'dev.xenoid.doctor/v1', 'full': False,
                  'runtimeRequired': True, 'ok': False, 'sections': {}}
        def build(*args, **kwargs):
            self.assertEqual(kwargs, {'full': False, 'require_runtime': True})
            return report
        context = types.SimpleNamespace(instance_id='test-instance')
        with patch.object(owner, 'build_doctor_report', build), \
             patch.object(modules['doctor'], 'build_doctor_report', build), \
             patch.object(owner, 'resolve_project_root', return_value=project), \
             patch.object(owner, 'resolve_instance', return_value=(context, object(), object())):
            envelope, code = cpu.execute('phone-1', project, modules, budget)
        self.assertEqual(code, 1)
        self.assertEqual(envelope['doctor'], report)
        self.assertTrue(envelope['diagnosticPolicy']['ordinaryShape'])

    def test_real_cli_dispatch_and_deadline_are_unchanged(self):
        budget = cpu.load_budget()
        modules = cpu.load_owner(Path(os.environ['XENOID_TEST_PROJECT']).resolve(), budget)
        live = modules['live_observe']
        with patch.object(live.time, 'monotonic', return_value=100):
            class Manager:
                def cold_profile_status(self, *, timeout=30):
                    self.timeout = timeout
                    return {'ok': False, 'error': 'actual_mismatch'}
            manager = Manager()
            before = vars(live.LiveAcceptance)['_call']
            with budget.natural_budget(live.LiveAcceptance, Manager):
                result = live.LiveAcceptance._call(manager.cold_profile_status, live._Budget(107))
                self.assertEqual(manager.timeout, 7)
                self.assertEqual(result['error'], 'actual_mismatch')
                with self.assertRaises(live._DeadlineExpired):
                    live.LiveAcceptance._call(manager.cold_profile_status, live._Budget(99))
            self.assertIs(vars(live.LiveAcceptance)['_call'], before)
        original = modules['cli'].cmd_doctor
        fake_report = {'ok': False, 'sentinel': 'original-owner-report'}
        with patch.object(modules['cli'], 'build_doctor_report', return_value=fake_report) as builder, \
             patch.object(modules['cli'], 'print_json') as printer:
            code = original(types.SimpleNamespace(context='context', config='config', lease='lease',
                                                  full=False, require_runtime=True, out=None))
        self.assertEqual(code, 1)
        builder.assert_called_once_with('context', 'config', 'lease', full=False, require_runtime=True)
        printer.assert_called_once_with(fake_report)


if __name__ == '__main__':
    unittest.main()
