"""Exercise the offline patcher without distributing a controller checkout."""
import contextlib
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('patch_panel', ROOT / 'addons/prebuilt/patch_panel.py')
panel = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(panel)

CREATE = (ROOT / 'control/panel_device_create.py').read_text()
CLIENT = (b'def prepare(ssh, log): log.append("cache"); return dict(ok=True, mode="seed")\n'
          b'def prepare_tools(ssh, log): log.append("tools")\n')
GRAPHICS = panel.GRAPHICS.decode().strip()
BASE = f'''
class Jobs:
    def _device_capacity(self, ssh, requested, log):
        recommended = ssh["recommended_count"]
        if (type(recommended) is not int or not 0 <= recommended <= 100):
            raise RuntimeError("invalid report")
        count = recommended if requested == "auto" else requested
        if requested == "auto" and ssh.get("swap_capacity_ok") is not True:
            raise RuntimeError("swap")
        return count

    def capacity_for_install(self, ssh, required_devices, log):
        return self._device_capacity(ssh, required_devices, log)

    def _install(self, host, ssh, log):
        command = INSTALL_COMMAND
        log.append(command)

    def _create_devices(self, host, ssh, log, proxy_default=None, qa_graphics=None):
        {GRAPHICS}
        self.command = ["-c", PANEL_DEVICE_CREATE, INSTALL_VERSION, "1"]
        log.append("create")

    def run(self, action, host, ssh, log, missing=True, graphics=None):
        parameters = {{"qa_graphics": graphics}}
        if action in ("install", "check"):
            if action == "install":
                {GRAPHICS}
                log.append("inventory")
            if missing:
                self._create_devices(host, ssh, log, parameters.get("proxy_default"), parameters.get("qa_graphics"))
        elif action == "create":
            self._create_devices(host, ssh, log, qa_graphics=graphics)
'''.encode()
HAL = BASE.replace(b'                log.append("inventory")',
                   b'                if not host.get("devices"):\n'
                   b'                    from panel_hal_' + b'1' * 64 + b' import prepare as prepare_hal_cache\n'
                   b'                    prepare_hal_cache(ssh, log)\n'
                   b'                log.append("inventory")')


class PanelPatch(unittest.TestCase):
    def setUp(self):
        pins = patch.multiple(panel, DS_ONLY=panel.sha(BASE), HAL_VERSIONS={panel.sha(HAL)})
        pins.start()
        self.addCleanup(pins.stop)

    def jobs(self, source=CREATE):
        name, raw = panel.render(HAL, CLIENT)
        module = types.ModuleType(name[:-3])
        exec(CLIENT, vars(module))
        installed = patch.dict(sys.modules, {module.__name__: module})
        installed.start()
        self.addCleanup(installed.stop)
        scope = dict(ensure_graphics_host=lambda _, ssh, log, **kw: log.append('graphics'),
                     GRAPHICS_BOOTSTRAP_DESCRIPTOR_SHA256='pin', RemoteError=RuntimeError,
                     hashlib=hashlib, PANEL_DEVICE_CREATE=source, INSTALL_VERSION='test',
                     validate_qa_graphics=lambda p: dict(renderer_label=p.get('renderer_label', 'Mali-G78')),
                     INSTALL_COMMAND='install')
        exec(raw, scope)
        return scope['Jobs'](), module

    def test_both_upgrade_paths_are_identical(self):
        name, jobs = panel.render(BASE, CLIENT)
        self.assertEqual((name, jobs), panel.render(HAL, CLIENT))
        self.assertEqual(name, 'panel_prebuilt_' + hashlib.sha256(CLIENT).hexdigest() + '.py')
        self.assertNotIn(b'hal_cache', jobs)
        self.assertEqual(jobs.count(name[:-3].encode()), 3)

    def test_capacity_recommendation_is_not_a_panel_count(self):
        jobs, _ = self.jobs()
        report = dict(recommended_count=124, swap_capacity_ok=True)
        for requested, wanted in ((1, 1), (100, 100), ('auto', 100)):
            self.assertEqual(jobs._device_capacity(report, requested, None), wanted)
            self.assertEqual(jobs.capacity_for_install(report, requested, None), wanted)
        self.assertEqual(jobs.capacity_for_install(report, 0, None), 0)
        with self.assertRaisesRegex(RuntimeError, '1 to 100'):
            jobs._device_capacity(report, 0, None)
        for value in (0, 7, 100, 101, 1000):
            report['recommended_count'] = value
            self.assertEqual(jobs._device_capacity(report, 'auto', None), min(value, 100))
        report['swap_capacity_ok'] = False
        with self.assertRaisesRegex(RuntimeError, 'swap'):
            jobs.capacity_for_install(report, 'auto', None)
        self.assertEqual(jobs.capacity_for_install(report, 1, None), 1)

    def test_capacity_rejects_invalid_report_and_explicit_counts(self):
        jobs, _ = self.jobs()
        for calculate in (jobs._device_capacity, jobs.capacity_for_install):
            for value in (-1, True, 1.5, '1', None):
                with self.assertRaisesRegex(RuntimeError, 'invalid report'):
                    calculate(dict(recommended_count=value), 1, None)
            for value in (-1, False, 101, 1.5, '1', None):
                with self.assertRaisesRegex(RuntimeError, 'Device count'):
                    calculate(dict(recommended_count=124), value, None)

    def test_prepare_tools_only_before_fresh_install(self):
        jobs, module = self.jobs()
        for devices in ([], [1]):
            for installed in (False, True):
                with self.subTest(devices=devices, installed=installed):
                    events = []
                    jobs._install(dict(devices=devices, installed=installed), None, events)
                    self.assertEqual(events, ['install'] if installed or devices else ['tools', 'install'])
        events = []
        with patch.object(module, 'prepare_tools', side_effect=RuntimeError('tool failure')):
            with self.assertRaisesRegex(RuntimeError, 'tool failure'):
                jobs._install({}, None, events)
        self.assertEqual(events, [])

    def test_prepare_once_only_after_graphics_and_only_on_empty_hosts(self):
        jobs, _ = self.jobs()
        for action, missing, expected in (
                ('install', False, ['graphics', 'cache', 'inventory']),
                ('install', True, ['graphics', 'cache', 'inventory', 'graphics', 'create']),
                ('create', True, ['graphics', 'cache', 'create']),
                ('check', False, [])):
            for devices in ([], [1]):
                with self.subTest(action=action, missing=missing, devices=devices):
                    events = []
                    jobs.run(action, dict(id=1, devices=devices), None, events, missing)
                    self.assertEqual(events, [e for e in expected if not devices or e != 'cache'])

    def test_cache_error_prevents_creation(self):
        jobs, module = self.jobs()
        with patch.object(module, 'prepare', side_effect=RuntimeError('cache failure')):
            for action in ('install', 'create'):
                events = []
                with self.assertRaisesRegex(RuntimeError, 'cache failure'):
                    jobs.run(action, dict(id=1), None, events)
                self.assertEqual(events, ['graphics'])

    def test_adapter_only_for_confirmed_new_host(self):
        jobs, module = self.jobs()
        for action in ('install', 'create'):
            for mode in ('seed', 'cached', 'existing'):
                with patch.object(module, 'prepare', return_value=dict(ok=True, mode=mode)) as prepare:
                    jobs.run(action, dict(id=1), None, [])
                    prepare.assert_called_once()
                    self.assertEqual('--skip-build' in jobs.command[1], mode != 'existing')
                    jobs.run(action, dict(id=1, devices=[1]), None, [])
                    self.assertEqual(jobs.command[1], CREATE)
            for reply in (dict(ok=False, mode='cached'), dict(ok=True, mode='trial'), None):
                with patch.object(module, 'prepare', return_value=reply), self.assertRaises(RuntimeError):
                    jobs.run(action, dict(id=1), None, [])

    def test_pinned_adapter_preserves_proxy_and_all_other_commands(self):
        jobs, _ = self.jobs()
        jobs.run('install', dict(id=1), None, [])
        scope = {'__name__': 'test_create'}
        exec(jobs.command[1], scope)

        class Upstream:
            def require(self, device_id, arguments):
                return device_id, arguments

            def validated_profile(self, profile):
                return contextlib.nullcontext(profile)

        fleet = dict(VERSION='test', Upstream=Upstream, FleetError=RuntimeError,
                     ProxyDefault=types.SimpleNamespace(load=lambda: None),
                     device_ids=lambda selector: [selector], device_lock=contextlib.nullcontext,
                     qa_reconcile=lambda *a, **k: None, graphics_reconcile=lambda *a: None)
        seen = []
        scope.update(runpy=types.SimpleNamespace(run_path=lambda _: fleet),
                     os=types.SimpleNamespace(umask=lambda _: None),
                     create=lambda _, upstream, *args: seen.append(upstream))
        self.assertEqual(scope['main']('test', '-', '1'), 0)
        for command in (['up'], ['up', '--initial-proxy-file', 'file', '--initial-proxy-kind', 'endpoint',
                                 '--initial-proxy-name=example', '--no-initial-proxy-udp'],
                        ['up', '--skip-build'], ['device', 'apply', 'profile'], ['config', 'set', 'up']):
            expected = list(command)
            if command[0] == 'up' and '--skip-build' not in command:
                expected.append('--skip-build')
            original = list(command)
            self.assertEqual(seen[0].require('1', command), ('1', expected))
            self.assertEqual(command, original)
            self.assertEqual(Upstream().require('1', command), ('1', original))
        jobs, _ = self.jobs(CREATE + '\n')
        with self.assertRaisesRegex(RuntimeError, 'Unsupported panel'):
            jobs.run('create', dict(id=1), None, [])

    def test_nondefault_renderer_rejected_only_for_managed_creation(self):
        jobs, module = self.jobs()
        for action in ('install', 'create'):
            for label in ('custom', None, 'native'):
                graphics = dict(renderer_label=label)
                with self.assertRaisesRegex(RuntimeError, 'Mali-G78'):
                    jobs.run(action, dict(id=1), None, [], graphics=graphics)
                with patch.object(module, 'prepare', return_value=dict(ok=True, mode='existing')):
                    jobs.run(action, dict(id=1), None, [], graphics=graphics)
                    self.assertEqual(jobs.command[1], CREATE)
                jobs.run(action, dict(id=1, devices=[1]), None, [], graphics=graphics)
                self.assertEqual(jobs.command[1], CREATE)

    def test_reject_drift_or_missing_entry_point(self):
        for raw in (BASE + b'\n', HAL.replace(b'panel_hal_1', b'panel_hal_2')):
            with self.assertRaisesRegex(RuntimeError, 'unsupported_panel_jobs'):
                panel.render(raw, CLIENT)
        with self.assertRaisesRegex(RuntimeError, 'missing_prepare'):
            panel.render(BASE, b'pass\n')
        with self.assertRaisesRegex(RuntimeError, 'missing_prepare_tools'):
            panel.render(BASE, b'def prepare(ssh, log): pass\n')

    def test_stage_does_not_import_or_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, client, output = root / 'jobs.py', root / 'panel.py', root / 'new'
            source.write_bytes(BASE)
            client.write_bytes(b'raise RuntimeError("no imports")\n' + CLIENT)
            report = panel.stage(source, client, output)
            self.assertEqual(source.read_bytes(), BASE)
            self.assertEqual((output / report['client']).read_bytes(), client.read_bytes())
            self.assertEqual(panel.sha((output / 'jobs.py').read_bytes()), report['jobs'])
            with self.assertRaises(FileExistsError):
                panel.stage(source, client, output)


if __name__ == '__main__':
    unittest.main()
