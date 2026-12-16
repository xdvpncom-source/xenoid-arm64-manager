"""Offline checks for Ubuntu 24.04's systemd 255 graphics bootstrap."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

ADDONS = Path(__file__).resolve().parents[1] / 'addons'
GRAPHICS = ADDONS / 'rootfs-graphics'
V3 = GRAPHICS / 'functional-default/install.py'
V4 = GRAPHICS / 'functional-successor/normal/install.py'
ENTRY = GRAPHICS / 'cpu-vulkan-ds/entry.sh'
COMPOSE = ENTRY.with_name('compose.py')


def load(path):
    spec = importlib.util.spec_from_file_location('fixture_' + path.stem, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


noble = load(ADDONS / 'panel-bootstrap/noble.py')
host = load(ADDONS / 'panel-bootstrap/host.py')
legacy = load(GRAPHICS / 'install-addon.py')
WORKER = 'xenoid-panel-script@2.service'


class Noble(unittest.TestCase):
    def setUp(self):
        no_commands = patch('subprocess.Popen', side_effect=AssertionError('unexpected command'))
        no_commands.start()
        self.addCleanup(no_commands.stop)
        self.provider = load(V3.with_name('preservation.py'))
        noble.adapt_status(self.provider)

    def test_release_chain_and_entrypoint(self):
        self.assertEqual(host.PINS['panel-bootstrap/noble.py'],
                         hashlib.sha256(Path(noble.__file__).read_bytes()).hexdigest())
        # The retained adapter still belongs to the historical DS entry.
        self.assertEqual(noble.ENTRY, hashlib.sha256(ENTRY.read_bytes()).hexdigest())
        entry = noble.checked(ENTRY, noble.ENTRY)
        compose = noble.checked(COMPOSE, noble.COMPOSE)
        self.assertIn(compose, entry)
        self.assertEqual(compose.count('v4, original, spec = cpu.prepare(root)'), 1)
        self.assertEqual(compose.count('    cpu, f, provider, delta = vk.inputs(folder)'), 1)
        for mode in ('--install-only', '--status-ds-default'):
            with patch('subprocess.run', return_value=SimpleNamespace(returncode=7)) as run:
                self.assertEqual(noble.install(ENTRY, mode), 7)
            args = run.call_args.args[0]
            self.assertEqual(args, ['/bin/bash', '-s', '--', str(Path(noble.__file__).resolve()), mode])
            self.assertEqual(run.call_args.kwargs['input'].decode(), entry.replace(
                'python3 -I -B "$stage/compose.py" "$@"',
                'python3 -I -B "$1" --compose "$stage/compose.py" "$2"'))

    def test_temporary_parent_program_is_pinned_and_original_is_retained(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            tools = root / 'tools'
            (tools / 'v3').mkdir(parents=True)
            v3 = tools / 'v3/install.py'
            v4 = tools / 'install.py'
            v3.write_bytes(V3.read_bytes())
            v4.write_bytes(V4.read_bytes())
            original = Mock(return_value=(load(v4), 'reader', 'descriptor'))
            module, reader, descriptor = noble.prepare(root, original)
            original.assert_called_once_with(root)
            self.assertEqual((reader, descriptor), ('reader', 'descriptor'))
            adapted = tools / 'v3/noble-v3.py'
            pin = hashlib.sha256(adapted.read_bytes()).hexdigest()
            self.assertIn(pin, module.main.__code__.co_consts)
            self.assertEqual(module.LEGACY_PROGRAM, noble.V3)
            self.assertEqual(v3.read_bytes(), V3.read_bytes())
            self.assertEqual(v4.read_bytes(), V4.read_bytes())
            with self.assertRaises(FileExistsError):
                noble.prepare(root, original)
            v3.write_bytes(v3.read_bytes() + b'\n')
            with self.assertRaisesRegex(RuntimeError, 'installer_digest'):
                noble.prepare(root, original)
            with self.assertRaisesRegex(RuntimeError, 'unsupported_parent'):
                noble.prepare(root, lambda _: (SimpleNamespace(LEGACY_PROGRAM='other'), None, None))

    def test_adapter_refuses_changed_layout(self):
        v3, v4 = noble.checked(V3, noble.V3), noble.checked(V4, noble.V4)
        for args in ((v3 + v3, v4), (v3, v4.replace('prior = load', 'prior=load'))):
            with self.assertRaisesRegex(RuntimeError, 'installer_layout'):
                noble.adapt(*args)

    def test_complete_inventory_filters_and_sorts_only_panel_service_units(self):
        one = dict(unit_file='xenoid-panel-script@.service', state='disabled')
        two = dict(unit_file=WORKER, state='enabled')
        inventory = [two, dict(unit_file='other.service'), dict(unit_file='xenoid-panel-script@1.timer'), one]
        with patch.object(self.provider, 'command', return_value=json.dumps(inventory).encode()) as command:
            self.assertEqual(self.provider.sdk_enablement(), [one, two])
            command.assert_called_once_with(
                ['systemctl', 'list-unit-files', '--all', '--no-pager', '--output=json'], maximum=1048576)
            command.return_value = b'[{"unit_file":"other.service"}]'
            self.assertEqual(self.provider.sdk_enablement(), [])

    def test_malformed_or_oversized_inventory_and_incomplete_query(self):
        for rows in ([], {}, [None], [{}], [{'unit_file': 1}],
                     [dict(unit_file=f'xenoid-panel-script@{i}.service') for i in range(130)]):
            with patch.object(self.provider, 'command', return_value=json.dumps(rows).encode()):
                with self.assertRaisesRegex(ValueError, 'unit_inventory|sdk_enablement_scope'):
                    self.provider.sdk_enablement()
        with patch.object(self.provider, 'read_command', return_value=dict(
                error=None, completionKnown=True, exitCode=1, stderr=b'', stdout=b'[]')):
            with self.assertRaisesRegex(ValueError, 'readonly_command_incomplete'):
                self.provider.sdk_enablement()

    def quiescent(self, *, change_timer=None, change_service=None, busy=False):
        v3, _ = noble.adapt(noble.checked(V3, noble.V3), noble.checked(V4, noble.V4))
        ns = dict(__file__=str(V3), __name__='fixture_v3')
        exec(compile(v3, 'adapted_v3.py', 'exec'), ns)
        active = dict.fromkeys((*legacy.TIMERS, *legacy.SERVICES, WORKER), 'inactive')
        if busy:
            active[WORKER] = 'activating'
        obj = SimpleNamespace(O=legacy, P=self.provider, host=SimpleNamespace(units=lambda: active))
        events = []

        def show(args, **kw):
            self.assertEqual(args[:2], ['/usr/bin/systemctl', 'show'])
            self.assertTrue(kw['check'] and kw['capture_output'] and kw['text'])
            timer = args[2]
            self.assertIn(timer, legacy.TIMERS)
            events.append(timer)
            props = dict(Id=timer, ActiveState='inactive', SubState='dead', LoadState='loaded',
                         Triggers=timer[:-6] + '.service', Job='')
            if change_timer and len(events) == 5:
                props.update(change_timer)
            return SimpleNamespace(stdout='\n'.join(f'{k}={v}' for k, v in props.items()), stderr='')

        def services(args, **kw):
            self.assertEqual(args[:2], ['systemctl', 'show'])
            self.assertEqual(args[2:-1], sorted([*legacy.SERVICES, WORKER]))
            events.append('services')
            rows = []
            for name in args[2:-1]:
                props = dict(Id=name, ActiveState='inactive', ControlPID='0', MainPID='0', Job='')
                if change_service and name == WORKER:
                    props.update(change_service)
                rows.append('\n'.join(f'{k}={v}' for k, v in props.items()))
            return '\n\n'.join(rows).encode()

        with patch('subprocess.run', side_effect=show), patch.object(self.provider, 'command', side_effect=services), \
                patch('os.path.lexists', return_value=False):
            ns['Host'].quiescent(obj)
        return events

    def test_timers_verified_twice_around_original_service_pid_check(self):
        self.assertEqual(self.quiescent(), [*sorted(legacy.TIMERS), 'services', *sorted(legacy.TIMERS)])

    def test_timer_drift_on_second_observation_and_live_worker_refused(self):
        for change in (dict(Triggers='wrong.service'), dict(Job='12'), dict(ActiveState='active'),
                       dict(SubState='waiting'), dict(LoadState='error'), dict(ControlPID='5')):
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, 'timer_not_stopped'):
                self.quiescent(change_timer=change)
        for field in ('MainPID', 'ControlPID', 'Job'):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'reader_pid_or_job_not_closed'):
                self.quiescent(change_service={field: '7'})
        with self.assertRaisesRegex(RuntimeError, 'readers_not_quiescent'):
            self.quiescent(busy=True)


class HostSelection(unittest.TestCase):
    def setUp(self):
        self.root = Path('/fixture')
        self.original = ['/bin/bash', '/fixture/entry.sh']
        self.alternate = ['/usr/bin/python3', '-I', '-B', '/fixture/panel-bootstrap/noble.py',
                          '/fixture/entry.sh']
        self.receipt = dict(ok=True, patchId=host.DS, default='ds', phase='complete', staged=True,
                            changed=False, existingInstancesChanged=False, rollbackAvailable=True,
                            futureInstancesOnly=True, stoppedDefaultSelectionsChanged=0, stoppedInheritors=0)
        self.version = self.mock('subprocess.check_output', return_value=b'systemd 255 (255.4)\n')
        self.mock('subprocess.Popen', side_effect=AssertionError('unexpected command'))
        self.mock('os.path.lexists', return_value=False)
        self.mock('time.sleep')
        self.mock_object('read', return_value=b'fixture')
        self.mock_object('verify_sources')
        self.fresh = self.mock_object('verify_fresh')

    def mock(self, name, **kwargs):
        p = patch(name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def mock_object(self, name, **kwargs):
        p = patch.object(host, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def test_fresh_entry_handles_noble_and_selects_yuv_directly(self):
        events = []
        journals = set()

        def run(argv, stage):
            if stage.startswith('yuv_'):
                events.append((stage, argv))
                if stage == 'yuv_install':
                    journals.update(host.HOME / name / 'state.json' for name in
                                    ('functional-cpu-vulkan-ds', 'functional-mesa-yuv'))
                return dict(self.receipt, patchId=host.YUV, default='yuv')
            return dict(installed=True, timer='active', sha256=host.PINS[
                'model-ram/xenoid-model-ram' if stage.startswith('ram_') else 'boot-health/boot_health.py'])

        with patch('os.path.lexists', side_effect=journals.__contains__), patch.object(host, 'run', side_effect=run):
            self.assertEqual(host.prepare(self.root, False)['patchId'], host.YUV)
        self.fresh.assert_called_once()
        self.version.assert_not_called()
        self.assertEqual(events, [
            ('yuv_install', self.original + ['--install-only']),
            ('yuv_status', self.original + ['--status-yuv-default']),
            ('yuv_readback', self.original + ['--status-yuv-default']),
        ])

    def test_partial_fresh_install_never_enters_ds_upgrade(self):
        with patch.object(host, 'run', return_value=self.receipt) as run:
            with self.assertRaisesRegex(RuntimeError, 'missing_install_receipt'):
                host.prepare(self.root, False)
            run.assert_called_once_with(self.original + ['--install-only'], 'yuv_install')

    def test_check_only_and_partial_hosts_do_not_install(self):
        with patch.object(host, 'run') as command:
            with self.assertRaisesRegex(RuntimeError, 'missing_ds_receipt'):
                host.prepare(self.root, True)
            self.fresh.side_effect = RuntimeError('incomplete_host')
            with self.assertRaisesRegex(RuntimeError, 'incomplete_host'):
                host.prepare(self.root, False)
            command.assert_not_called()

    def test_unrelated_status_failures_are_never_retried_or_reinstalled(self):
        for generation in ('ds', 'yuv'):
            stage = generation + '_status'
            reason = stage + '_readonly_command_incomplete'
            def exists(path):
                return generation == 'yuv' or path != host.HOME / 'functional-mesa-yuv/state.json'
            with patch('os.path.lexists', side_effect=exists), patch.object(host, 'run', side_effect=RuntimeError(reason)) as run:
                with self.assertRaisesRegex(RuntimeError, reason):
                    host.prepare(self.root, False)
                run.assert_called_once_with(self.original + ['--status-' + generation + '-default'], stage)
        self.fresh.assert_not_called()
        self.version.assert_not_called()

    def test_busy_retries_only_read_only_status(self):
        with patch.object(host, 'run', side_effect=[RuntimeError('ds_status_busy'), self.receipt]) as run:
            self.assertEqual(host.ds_status(self.alternate, 'ds_status'), 0)
            self.assertEqual(run.call_args_list, [call(self.alternate + ['--status-ds-default'], 'ds_status')] * 2)


if __name__ == '__main__':
    unittest.main()
