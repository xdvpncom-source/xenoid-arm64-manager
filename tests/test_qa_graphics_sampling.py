"""Offline sampling gate checks. Run the actual guest shell against local stubs."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'qa'))
import qa_resource_runtime as runtime

PROP = 'debug.mesa.gallivm.perf'
VALUE = 'no_aos_sampling'
LIBS = {
    '/vendor/lib64/libgallium_dri.so': '0691564be7dc6eba340602873fd26b2f9e3f1c51d33adf69196342d05f090941',
    '/vendor/lib64/hw/vulkan.lvp.so': 'dba72650e7a9b0f6e5b1ae5a1f1f0d8a2094b9a1d56624d3d325297e0456a596',
}
YUV_PATCH = '0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2'
YUV_SELECTION = '072829c9ffa10ef96f6db026ec3aa8b3b26d604f06f6dbd7217b915d3b3d01ef'
YUV_LIBS = {
    '/vendor/lib64/egl/libEGL_mesa.so': '6390727db5a8272309c6d55f1df30231ae16d50aec1b0c6b77d0302bf806da97',
    '/vendor/lib64/hw/vulkan.lvp.so': '391e519473e14f2778e147ab3e1a1da0360c83f5663e249b24e939268a9afb97',
    '/vendor/lib64/libgallium_dri.so': 'd71b5c7d7ec4dac7eafd233fe8b08a76c45b7b4c38495513a7d77d907a96325b',
}
PROPS = {'sys.boot_completed': '1', 'ro.hardware.egl': 'mesa', 'ro.hardware.vulkan': 'lvp'}
OVERRIDES = ('debug.hwui.renderer', 'debug.mesa.lp.num.threads', PROP,
             'vendor.mesa.gallivm.perf', 'mesa.gallivm.perf',
             'vendor.mesa.lp.num.threads', 'mesa.lp.num.threads')

STUB = r'''#!/bin/sh
set -eu
tool=${0##*/}
printf '%s %s\n' "$tool" "$*" >> trace
case "$tool" in
    getprop)
        test "$#" = 1
        if test -f "prop.$1"; then cat "prop.$1"; else echo; fi ;;
    setprop)
        test "$#" = 2
        test "$1" = debug.mesa.gallivm.perf
        test "$2" = no_aos_sampling
        if ! test -f discard; then printf '%s\n' "$2" > "prop.$1"; fi ;;
    sha256sum)
        test "$#" = 1
        case "$1" in
            /vendor/lib64/libgallium_dri.so|/vendor/lib64/hw/vulkan.lvp.so|/vendor/lib64/egl/libEGL_mesa.so) ;;
            *) exit 2 ;;
        esac
        if test -f during_hash; then echo manual > prop.debug.mesa.gallivm.perf; fi
        printf '%s  %s\n' "$(cat "${1##*/}.sha")" "$1" ;;
esac
'''


class SamplingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.manager = SimpleNamespace(context=SimpleNamespace(state_root=root))
        self.owned = dict(Id='a' * 64, State={'Running': True}, HostConfig={'NanoCpus': 10**9})
        self.broker = SimpleNamespace(container_id=self.owned['Id'], native_display_exec=Mock(side_effect=self.execute))
        self.deadline = time.monotonic() + 60
        self.selection = root / 'graphics-patch/graphics-patch.json'
        self.selection.parent.mkdir(mode=0o700)
        self.selection.write_text(json.dumps(dict(patchId=runtime.DS_PATCH, selectionManifestSha256=runtime.DS_SELECTION)))
        self.selection.chmod(0o600)
        self.guest = root / 'guest'
        self.guest.mkdir()
        for name in ('getprop', 'setprop', 'sha256sum'):
            (self.guest / name).write_text(STUB)
            (self.guest / name).chmod(0o700)
        for key, value in PROPS.items():
            (self.guest / ('prop.' + key)).write_text(value + '\n')
        self.drivers(LIBS)
        self.trace = self.guest / 'trace'
        self.target = self.guest / ('prop.' + PROP)

    def drivers(self, libs):
        for path, digest in libs.items():
            (self.guest / (Path(path).name + '.sha')).write_text(digest)

    def execute(self, manager, args, *, deadline, check):
        self.assertIs(manager, self.manager)
        self.assertEqual(deadline, self.deadline)
        self.assertIs(check, True)
        self.assertEqual(args[:2], ['sh', '-c'])
        self.assertEqual(len(args), 3)
        result = subprocess.run(args, cwd=self.guest, env={'PATH': str(self.guest) + ':/usr/bin:/bin'},
                                capture_output=True, timeout=5)
        if result.returncode:
            raise RuntimeError(result.stderr.decode() or 'guest check failed')
        return result

    def apply(self):
        return runtime.ensure_ds_sampling(self.broker, self.manager, self.owned, deadline=self.deadline)

    def test_only_exact_selection_reaches_the_guest(self):
        selected = json.loads(self.selection.read_text())
        for key in selected:
            self.selection.write_text(json.dumps({**selected, key: '0' * 64}))
            self.assertIs(self.apply()['changed'], False)
        self.selection.unlink()
        self.assertIs(self.apply()['changed'], False)
        self.broker.native_display_exec.assert_not_called()

    def test_selection_must_be_private_and_regular(self):
        self.selection.chmod(0o644)
        with self.assertRaises(ValueError):
            self.apply()
        self.selection.chmod(0o600)
        real = self.selection.rename(self.selection.with_name('real.json'))
        self.selection.symlink_to(real)
        with self.assertRaises(ValueError):
            self.apply()
        self.broker.native_display_exec.assert_not_called()

    def test_yuv_receipts_require_all_three_drivers_and_remain_unchanged(self):
        self.drivers(YUV_LIBS)
        for field in ('selectionManifestSha256', 'versionedManifestSha256'):
            with self.subTest(field=field):
                receipt = json.dumps({'patchId': YUV_PATCH, field: YUV_SELECTION})
                self.selection.write_text(receipt)
                self.trace.write_text('')
                self.assertIs(self.apply()['changed'], True)
                lines = self.trace.read_text().splitlines()
                before = lines[:lines.index('setprop ' + PROP + ' ' + VALUE)]
                self.assertCountEqual([row for row in before if row.startswith('sha256sum ')],
                                      ['sha256sum ' + name for name in YUV_LIBS])
                self.assertIs(self.apply()['changed'], False)
                self.assertEqual(self.trace.read_text().count('setprop '), 1)
                self.assertEqual(self.selection.read_text(), receipt)
                self.assertEqual(list(self.selection.parent.iterdir()), [self.selection])
                self.target.unlink()

    def test_yuv_rejects_mismatched_drivers_and_preserves_overrides(self):
        self.selection.write_text(json.dumps(dict(patchId=YUV_PATCH, selectionManifestSha256=YUV_SELECTION)))
        for name in YUV_LIBS:
            with self.subTest(name=name):
                self.drivers({**YUV_LIBS, name: LIBS.get(name, '0' * 64)})
                self.assertIs(self.apply()['changed'], False)
        self.drivers(YUV_LIBS)
        for key in OVERRIDES:
            with self.subTest(key=key):
                prop = self.guest / ('prop.' + key)
                prop.write_text('manual')
                self.assertIs(self.apply()['changed'], False)
                self.assertEqual(prop.read_text(), 'manual')
                prop.unlink()
        self.selection.write_text(json.dumps(dict(patchId=runtime.DS_PATCH, selectionManifestSha256=runtime.DS_SELECTION)))
        self.assertIs(self.apply()['changed'], False)
        self.assertNotIn('setprop ', self.trace.read_text())

    def test_unbound_crossed_or_mixed_receipts_never_reach_guest(self):
        for receipt in (
                dict(patchId=YUV_PATCH),
                dict(patchId=YUV_PATCH, selectionManifestSha256=runtime.DS_SELECTION),
                dict(patchId=YUV_PATCH, versionedManifestSha256=runtime.DS_SELECTION),
                dict(patchId=runtime.DS_PATCH, selectionManifestSha256=YUV_SELECTION),
                dict(patchId=runtime.DS_PATCH, versionedManifestSha256=runtime.DS_SELECTION),
                dict(patchId=runtime.DS_PATCH, selectionManifestSha256=runtime.DS_SELECTION,
                     versionedManifestSha256=YUV_SELECTION),
                dict(patchId=YUV_PATCH, selectionManifestSha256=YUV_SELECTION,
                     versionedManifestSha256=runtime.DS_SELECTION),
                dict(patchId=YUV_PATCH, selectionManifestSha256=YUV_SELECTION,
                     versionedManifestSha256=YUV_SELECTION)):
            with self.subTest(receipt=receipt):
                self.selection.write_text(json.dumps(receipt))
                self.assertIs(self.apply()['changed'], False)
        self.broker.native_display_exec.assert_not_called()

    def test_reject_stale_stopped_or_non_single_core_before_exec(self):
        for changes in (dict(Id='b' * 64), dict(State={'Running': False}),
                        dict(HostConfig={'NanoCpus': 2 * 10**9}), dict(HostConfig={})):
            with self.subTest(changes=changes), patch.dict(self.owned, changes):
                with self.assertRaises(ValueError):
                    self.apply()
        self.broker.native_display_exec.assert_not_called()

    def test_verified_write_readback_and_idempotence(self):
        self.assertIs(self.apply()['changed'], True)
        self.broker.native_display_exec.assert_called_once()
        self.assertEqual(self.target.read_text().strip(), VALUE)
        lines = self.trace.read_text().splitlines()
        index = lines.index('setprop ' + PROP + ' ' + VALUE)
        for name in (*PROPS, *OVERRIDES):
            self.assertIn('getprop ' + name, lines[:index])
        self.assertCountEqual([row for row in lines[:index] if row.startswith('sha256sum ')],
                              ['sha256sum ' + name for name in LIBS])
        self.assertIn('getprop ' + PROP, lines[index+1:])
        self.assertIs(self.apply()['changed'], False)
        self.assertEqual(self.broker.native_display_exec.call_count, 2)
        self.assertEqual(self.trace.read_text().count('setprop '), 1)

    def test_incompatible_guest_and_manual_settings_never_get_a_write(self):
        invalid = {'prop.' + k: 'manual' for k in (*PROPS, *OVERRIDES)}
        invalid.update({Path(lib).name + '.sha': '0' * 64 for lib in LIBS})
        for name, value in invalid.items():
            with self.subTest(name=name):
                path = self.guest / name
                previous = path.read_bytes() if path.exists() else None
                path.write_text(value + '\n')
                self.trace.write_text('')
                self.broker.native_display_exec.reset_mock()
                self.assertIs(self.apply()['changed'], False)
                self.broker.native_display_exec.assert_called_once()
                self.assertNotIn('setprop ', self.trace.read_text())
                self.assertEqual(path.read_text().strip(), value)
                if previous is None:
                    path.unlink()
                else:
                    path.write_bytes(previous)

    def test_override_appearing_during_hash_check_is_preserved(self):
        (self.guest / 'during_hash').touch()
        self.assertIs(self.apply()['changed'], False)
        self.assertEqual(self.target.read_text().strip(), 'manual')
        self.assertNotIn('setprop ', self.trace.read_text())

    def test_silent_property_failure_never_commits_or_retries(self):
        (self.guest / 'discard').touch()
        with self.assertRaises((ValueError, RuntimeError)):
            self.apply()
        self.broker.native_display_exec.assert_called_once()
        self.assertFalse(self.target.exists())
        self.assertEqual(self.trace.read_text().count('setprop '), 1)

    def test_only_explicit_verified_native_step_selects_sampling(self):
        from contextlib import nullcontext
        import qa_fresh6a
        import qa_control_routes
        cfg = runtime.validate_config(dict(fps=60, render_fps=15, scale=None, dpi=420))
        manager = self.manager
        manager.cfg = SimpleNamespace(cold_profile={"build": {"model": "Pixel 6a", "device": "bluejay"}})
        manager.context.instance_id = 'guest'
        manager.context.resource_tag = 'owned'
        manager._owned_container_record = lambda **kwargs: (self.owned, None)
        self.broker.owned_manager = lambda: nullcontext(manager)
        good = dict(ok=True, container_id=self.owned['Id'], configured_pacing_verified=True)
        for force, result, called in (
                (False, good, False),
                (True, dict(good, configured_pacing_verified=False), False),
                (True, dict(good, container_id='b' * 64), False),
                (True, dict(good, ok=False), False),
                (True, good, True)):
            with self.subTest(force=force, result=result), tempfile.TemporaryDirectory() as state, \
                    patch.object(runtime, 'STATE', Path(state)), \
                    patch.object(runtime, 'pending_profile', return_value=False), \
                    patch.object(runtime, 'effective_config', side_effect=lambda config, *_: config), \
                    patch.object(runtime, 'ensure_host_vm_guard', return_value={}), \
                    patch.object(runtime, 'ensure_memory_headroom', return_value={}), \
                    patch.object(runtime, 'native_proxy_maintenance', side_effect=lambda m, o, c, d, **kw: d), \
                    patch.object(qa_control_routes, 'ensure_control_routes', return_value={}), \
                    patch.object(qa_fresh6a, 'ensure_runtime', return_value=dict(result)), \
                    patch.object(runtime, 'ensure_ds_sampling', return_value={'changed': True}) as select:
                out = runtime.reconcile_owned('phone-1', cfg, manager, force=force, broker=self.broker)
                self.assertIs(select.called, called)
                self.assertIs('ds_sampling' in out['display'], called)
