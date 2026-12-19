"""Exercise the APK option through UI, HTTP validation, queueing and routing.

Small baseline excerpts keep this test independent of the private panel bundle.
Set XENOID_APK_PANEL_FIXTURE to a directory of complete baseline snapshots to
also validate the renderer against that release. No network or guest is used.
"""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / 'addons' / 'apk-install-mode'


def load(name):
    spec = importlib.util.spec_from_file_location('install_mode_' + name, STAGE / (name + '.py'))
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


patcher = load('patch')


class RemoteError(Exception):
    pass


class InputError(Exception):
    pass


with patch.dict(sys.modules, {
        'remote': SimpleNamespace(RemoteError=RemoteError),
        'apk_replacement': SimpleNamespace(replace_step=Mock()),
        '__APK_RECOVERY_MODULE__': SimpleNamespace(install=Mock())}):
    routing = load('routing')


# Byte-exact excerpts from the supported release, with unrelated methods omitted.
APP = r'''def build_routes():
    def deploy_apk(apk_id):
        selection = object_body()
        if set(selection) not in ({"percent"}, {"targets"}):
            raise WebError("Select either a fleet percentage or explicit target devices")
        data = control("apk.deploy", {"apk_id": apk_id, **selection})
        return jsonify(data), 202 if data.get("job") else 200
    return deploy_apk
'''

CONTROLLER = r'''class Controller:
    def deploy_apk(self, data):
        if ("percent" in data) == ("targets" in data):
            raise InputError("Choose either a percentage or explicit devices")
        percent = integer(data["percent"], "percent", 0, 100) if "percent" in data else None
        if percent is None and not isinstance(data["targets"], list):
            raise InputError("Select at least one registered device")
        return self.jobs.submit_apk(required_id(data, "apk_id"), percent, self.apks, data.get("targets"))
'''

JOBS = r'''from panel_apk_recovery_9c949cb5840449541ba37eefc668b22ffdd6b0bddef5479c1bf752f5ce732c82 import install as install_apk_with_readback
class Jobs:
    def submit_apk(self, apk_id, percent, library, selection=None):
        with self.guard:
            apk = self.storage.get_apk(apk_id, private=True)
            if apk is None:
                raise InputError("Uploaded APK was not found", 404)
            if apk["job_id"] is not None and apk["job_id"] in self.events:
                raise InputError("This APK already has an active deployment", 409)
            hosts = self.storage.hosts()
            if selection is None:
                selected, target_count, total_count = select_targets(hosts, apk["sha256"], percent)
            else:
                requested = self._target_mapping({"targets": selection})
                available = {(h["id"], d["id"]): d for h in hosts for d in h["devices"]}
                selected = {}
                for host_id, device_ids in requested.items():
                    if not device_ids:
                        raise InputError("Choose explicit device IDs on each selected host")
                    selected[host_id] = {}
                    for device_id in device_ids:
                        device = available.get((host_id, device_id))
                        if (not device or not INSTANCE_ID.fullmatch(device.get("instance_id") or "")
                                or not RESOURCE_TAG.fullmatch(device.get("resource_tag") or "")):
                            raise InputError(f"Host {host_id}, device {device_id} lacks a verified identity. "
                                             "Refresh inventory.", 409)
                        selected[host_id][device_id] = {k: device[k] for k in ("instance_id", "resource_tag")}
                target_count = sum(len(ids) for ids in requested.values())
                total_count = len(available)
            targets = {host_id: sorted(devices) for host_id, devices in sorted(selected.items())}
            deployment = {"id": apk_id, "percent": percent if selection is None else apk["percent"],
                          "selection_mode": "percent" if selection is None else "devices",
                          "selected_count": target_count, "total_count": total_count,
                          "targets": [{"host_id": host, "device_ids": ids} for host, ids in targets.items()]}
            job = None
            if targets:
                source = library.path(apk["blob"])
                if not source.is_file():
                    raise InputError("The uploaded APK file is missing", 409)
                job = self._submit("apk_install", targets, {"source": source, "apk_id": apk_id, "sha256": apk["sha256"],
                                                             "identities": selected}, apk_deployment=deployment)
            else:
                self.storage.set_apk_deployment(deployment)
            return {"apk": self.storage.get_apk(apk_id), "job": job,
                    "selected_count": target_count, "total_count": total_count}
'''

UI = r'''function reset() {
  $('apk-selection-mode').value = 'percent';
}
async function deployApk(event) {
  const form = event.target;
  if (!form.dataset.apkId) return;
  event.preventDefault();
  if (form.dataset.submitting) return;
  let selection;
  if ($('apk-selection-mode').value === 'devices') {
    const groups = new Map();
    for (const { host, device } of selectedEntries()) {
      if (!groups.has(host.id)) groups.set(host.id, []);
      groups.get(host.id).push(Number(device.id));
    }
    if (!groups.size) { errorAt('apk-list-error', 'دستگاهی برای نصب انتخاب کن.'); return; }
    selection = { targets: Array.from(groups, ([id, device_ids]) => ({ host_id: Number(id), device_ids })) };
  } else {
    const percent = form.elements.percent.valueAsNumber;
    if (!Number.isInteger(percent) || percent < 0 || percent > 100) return;
    selection = { percent };
  }
  form.dataset.submitting = '1';
  const done = busy(form.querySelector('button[type="submit"]'), 'در حال ثبت…');
  errorAt('apk-list-error');
  try {
    const response = await api(`/api/apks/${encodeURIComponent(form.dataset.apkId)}/deploy`, { method: 'POST', body: selection });
    if (response.job) {
      openJob(response.job.id);
      printJob(response.job);
      say(`نصب برای ${numbers.format(response.selected_count)} دستگاه صف شد.`);
      schedulePoll(0);
    } else {
      await refreshApks();
      say('درصد ثبت شد. تعداد دستگاه‌های هدف صفر است.');
    }
  } catch (error) { errorAt('apk-list-error', error.message); }
  finally { delete form.dataset.submitting; done(); syncApkForm(form); }
}
'''

HTML = r'''<script src="/static/live-app-6ed4aa6ce3e38f42.js"></script>
                <div id="apk-picked" hidden></div>
'''


def render_fixture():
    originals = {'app.py': APP, 'controller.py': CONTROLLER, 'jobs.py': JOBS,
                 patcher.UI: UI, 'static/index.html': HTML}
    originals = {k: v.encode() for k, v in originals.items()}
    pins = {k: hashlib.sha256(v).hexdigest() for k, v in originals.items()}
    with patch.object(patcher, 'PINNED', pins):
        return patcher.render(originals, (STAGE / 'routing.py').read_bytes())


class Routing(unittest.TestCase):
    def setUp(self):
        self.jobs, self.ssh, self.log = Mock(), Mock(), Mock()
        self.identity = {'instance_id': 'instance', 'resource_tag': 'resource'}
        self.previous = {'apk_id': 1}
        self.old = {'sha256': 'a' * 64}
        self.new = {'sha256': 'b' * 64}
        self.proof = {'ok': True, 'previous_package': 'org.example.qa', 'user': 0}
        self.replace = self.start_patch('replace_step', return_value=self.proof)
        self.recovery = self.start_patch('install_with_recovery', return_value=('recovered', True))

    def start_patch(self, name, **kwargs):
        p = patch.object(routing, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def call(self, parameters):
        return routing.install(self.jobs, self.ssh, 41, 5, self.identity, self.previous,
                               self.old, self.new, parameters, '/tmp/package.apk', self.log)

    def test_existing_default_and_explicit_recovery_are_preserved(self):
        for parameters in ({}, {'allow_recovery': True}):
            with self.subTest(parameters=parameters):
                self.assertEqual(self.call(parameters), ('recovered', True))
                self.assertIs(self.recovery.call_args.args[8], parameters)
        self.replace.assert_not_called()
        self.jobs._fleet.assert_not_called()

    def test_native_success_uses_original_sequence(self):
        self.assertEqual(self.call({'allow_recovery': False}), (self.proof, False))
        self.replace.assert_called_once_with(self.ssh, 5, self.identity, self.old, self.new)
        self.jobs._fleet.assert_called_once_with(
            self.ssh, ['run', '5', '--', 'app', 'install', '/tmp/package.apk'], self.log,
            launcher='/usr/local/bin/xenoid-fleet')
        self.recovery.assert_not_called()

    def test_native_timeout_propagates_without_recovery_or_repeat(self):
        error = RemoteError('rootd_command_timeout')
        self.jobs._fleet.side_effect = error
        with self.assertRaises(RemoteError) as found:
            self.call({'allow_recovery': False})
        self.assertIs(found.exception, error)
        self.jobs._fleet.assert_called_once()
        self.recovery.assert_not_called()

    def test_pending_retirement_stops_before_native_install(self):
        error = RemoteError('Superseded APK cleanup is pending: superseded_apk_regeneration_pending')
        self.replace.side_effect = error
        with self.assertRaises(RemoteError) as found:
            self.call({'allow_recovery': False})
        self.assertIs(found.exception, error)
        self.jobs._fleet.assert_not_called()
        self.recovery.assert_not_called()

    def test_missing_old_package_uses_native_instead_of_fresh_recovery(self):
        self.proof['previous_package'] = None
        self.assertEqual(self.call({'allow_recovery': False}), (self.proof, False))
        self.jobs._fleet.assert_called_once()
        self.recovery.assert_not_called()

    def test_same_apk_install_does_not_run_retirement(self):
        self.old = None
        self.assertEqual(self.call({'allow_recovery': False}), (None, False))
        self.replace.assert_not_called()
        self.jobs._fleet.assert_called_once()
        self.recovery.assert_not_called()

    def test_non_booleans_fail_before_any_remote_operation(self):
        for value in (0, 1, None, '', 'false', [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(RemoteError, 'boolean'):
                self.call({'allow_recovery': value})
        self.replace.assert_not_called()
        self.jobs._fleet.assert_not_called()
        self.recovery.assert_not_called()


def integer(value, _field, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise InputError('invalid integer')
    return value


def boolean(value, _name):
    if type(value) is not bool:
        raise InputError('invalid Boolean')
    return value


def only_method(raw, classname, method, globals_):
    tree = ast.parse(raw)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == classname)
    cls.body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == method]
    exec(compile(ast.Module(body=[cls], type_ignores=[]), '<panel method>', 'exec'), globals_)
    return globals_[classname]


class RequestPipeline(unittest.TestCase):
    def setUp(self):
        self.rendered = render_fixture()
        self.namespace = {'InputError': InputError, 'integer': integer, 'boolean': boolean,
                          'required_id': lambda data, field: integer(data[field], field, 1, 100000),
                          'INSTANCE_ID': re.compile('.+'), 'RESOURCE_TAG': re.compile('.+')}
        self.select = Mock(return_value=({41: {5: {'instance_id': 'i5', 'resource_tag': 'r5'}}}, 1, 3))
        self.namespace['select_targets'] = self.select
        Jobs = only_method(self.rendered['jobs.py'], 'Jobs', 'submit_apk', self.namespace)
        self.jobs = Jobs()
        self.jobs.guard = threading.RLock()
        self.jobs.events = {}
        apk = {'id': 8, 'job_id': None, 'sha256': 'b' * 64, 'blob': 'blob', 'percent': 100}
        self.jobs.storage = Mock()
        self.jobs.storage.get_apk.return_value = apk
        self.jobs.storage.hosts.return_value = [
            {'id': 41, 'devices': [{'id': d, 'instance_id': 'i' + str(d), 'resource_tag': 'r' + str(d)}
                                   for d in (5, 6)]},
            {'id': 42, 'devices': [{'id': 1, 'instance_id': 'i1', 'resource_tag': 'r1'}]}]
        self.jobs._target_mapping = Mock(return_value={41: [5]})
        self.jobs._submit = Mock(return_value={'id': 'job'})
        Controller = only_method(self.rendered['controller.py'], 'Controller', 'deploy_apk', self.namespace)
        self.controller = Controller()
        self.controller.jobs = self.jobs
        self.controller.apks = Mock()
        self.controller.apks.path.return_value.is_file.return_value = True
        self.control = Mock(side_effect=lambda method, data: self.controller.deploy_apk(data))
        app_globals = {'WebError': InputError, 'control': self.control, 'jsonify': lambda result: result,
                       'object_body': lambda: self.body}
        exec(compile(self.rendered['app.py'], '<web endpoint>', 'exec'), app_globals)
        self.endpoint = app_globals['build_routes']()

    def test_native_only_reaches_queue_for_percent_and_explicit_targets(self):
        for selection in ({'percent': 35}, {'targets': [{'host_id': 41, 'device_ids': [5]}]}):
            with self.subTest(selection=selection):
                self.body = {**selection, 'allow_recovery': False}
                result, status = self.endpoint(8)
                self.assertEqual(status, 202)
                self.assertEqual(result['selected_count'], 1)
                args = self.jobs._submit.call_args.args
                self.assertEqual(args[:2], ('apk_install', {41: [5]}))
                self.assertIs(args[2]['allow_recovery'], False)
                self.assertEqual(args[2]['identities'], {41: {5: {'instance_id': 'i5', 'resource_tag': 'r5'}}})
                self.body['allow_recovery'] = True
                self.assertIs(args[2]['allow_recovery'], False)

    def test_legacy_request_keeps_recovery_enabled(self):
        self.body = {'percent': 35}
        self.endpoint(8)
        self.assertIs(self.jobs._submit.call_args.args[2]['allow_recovery'], True)

    def test_web_rejects_malformed_flags_and_extra_fields_before_control(self):
        for value in ('false', None, 0, 1, [], {}):
            self.body = {'percent': 35, 'allow_recovery': value}
            with self.subTest(value=value), self.assertRaises(InputError):
                self.endpoint(8)
        for body in ({'allow_recovery': False}, {'percent': 1, 'targets': []},
                     {'percent': 1, 'unknown': True}):
            self.body = body
            with self.subTest(body=body), self.assertRaises(InputError):
                self.endpoint(8)
        self.control.assert_not_called()
        self.jobs._submit.assert_not_called()

    def test_controller_rejects_invalid_flag_from_local_client(self):
        for value in (None, 'false', 0, 1):
            with self.subTest(value=value), self.assertRaises(InputError):
                self.controller.deploy_apk({'apk_id': 8, 'percent': 35, 'allow_recovery': value})
        self.jobs._submit.assert_not_called()

    def test_queue_rejects_invalid_flag_from_direct_caller(self):
        for value in (None, 'false', 0, 1):
            with self.subTest(value=value), self.assertRaises(InputError):
                self.jobs.submit_apk(8, 35, self.controller.apks, allow_recovery=value)
        self.jobs.storage.get_apk.assert_not_called()
        self.jobs._submit.assert_not_called()


class Rendering(unittest.TestCase):
    def test_unsupported_baseline_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'unsupported_panel_sources'):
            patcher.render({}, (STAGE / 'routing.py').read_bytes())

    def test_ui_module_and_routing_are_content_addressed(self):
        output = render_fixture()
        ui = next(k for k in output if k.endswith('.js'))
        route = next(k for k in output if k.startswith('panel_apk_install_mode_'))
        self.assertEqual(ui, 'static/live-app-' + hashlib.sha256(output[ui]).hexdigest()[:16] + '.js')
        self.assertEqual(route, 'panel_apk_install_mode_' + hashlib.sha256(output[route]).hexdigest() + '.py')
        self.assertIn(('/' + ui).encode(), output['static/index.html'])
        self.assertIn(('from ' + route[:-3] + ' import install').encode(), output['jobs.py'])
        self.assertIn(b'id="apk-native-only" type="checkbox"', output['static/index.html'])

    @unittest.skipUnless(shutil.which('node'), 'Node is not installed')
    def test_ui_sends_frozen_flag_for_both_target_modes_and_resets_it(self):
        output = render_fixture()
        source = output[next(k for k in output if k.endswith('.js'))].decode()
        harness = r'''
const modes = { 'apk-selection-mode': {value: 'devices'}, 'apk-native-only': {checked: true} };
const $ = id => modes[id];
const errorAt = (...args) => {};
const busy = (...args) => () => {};
const syncApkForm = (...args) => {};
const refreshApks = async () => {};
const say = (...args) => {};
const selectedEntries = () => [{host:{id:41}, device:{id:5}}];
let requests = [];
const api = async (url, request) => {
  modes['apk-native-only'].checked = false;
  requests.push(request.body);
  return {};
};
async function main() {
 for (let mode of ['devices', 'percent']) {
  modes['apk-selection-mode'].value = mode;
  modes['apk-native-only'].checked = true;
  const form = {dataset:{apkId:'8'},elements:{percent:{valueAsNumber:35}},querySelector:()=>({})};
  await deployApk({target:form,preventDefault:()=>{}});
 }
 modes['apk-native-only'].checked = true;
 reset();
 console.log(JSON.stringify({requests,reset:modes['apk-native-only'].checked}));
}
main();
'''
        proc = subprocess.run(['node', '-e', source + harness], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(proc.stdout), {'requests': [
            {'targets': [{'host_id': 41, 'device_ids': [5]}], 'allow_recovery': False},
            {'percent': 35, 'allow_recovery': False}], 'reset': False})

    @unittest.skipUnless(os.environ.get('XENOID_APK_PANEL_FIXTURE'), 'Complete panel fixtures are optional')
    def test_actual_supported_release_renders(self):
        fixtures = Path(os.environ['XENOID_APK_PANEL_FIXTURE'])
        original = {k: (fixtures / Path(k).name).read_bytes() for k in patcher.PINNED}
        rendered = patcher.render(original, (STAGE / 'routing.py').read_bytes())
        for name in ('app.py', 'controller.py', 'jobs.py'):
            self.assertNotEqual(rendered[name], original[name])
        self.assertNotIn(patcher.UI, rendered)


if __name__ == '__main__':
    unittest.main()

