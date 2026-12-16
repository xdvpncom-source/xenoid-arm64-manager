"""Verify the one-core Mesa default without contacting an Android device."""
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qa"))
import qa_resource_runtime as runtime


DEBUG = "debug.mesa.lp.num.threads"
VENDOR = "vendor.mesa.lp.num.threads"
DEFAULT = "mesa.lp.num.threads"
READS = [["getprop", key] for key in (DEBUG, VENDOR, DEFAULT)]
APPLY = READS + [["setprop", DEBUG, "1"], ["getprop", DEBUG]]


class MesaThreadsTests(unittest.TestCase):
    def setUp(self):
        self.manager = object()
        self.broker = SimpleNamespace(container_id="a" * 64, native_display_exec=Mock())
        self.owned = {"Id": self.broker.container_id, "State": {"Running": True},
                      "HostConfig": {"NanoCpus": 1_000_000_000}}
        self.deadline = time.monotonic() + 30

    def ensure(self, *outputs):
        self.broker.native_display_exec.side_effect = [SimpleNamespace(stdout=out) for out in outputs]
        return runtime.ensure_mesa_threads(self.broker, self.manager, self.owned, deadline=self.deadline)

    def expected(self, commands):
        return [call(self.manager, argv, deadline=self.deadline, check=True) for argv in commands]

    def test_only_owned_running_one_core_runtime_can_be_read_or_modified(self):
        original = self.owned
        for change in ({"Id": "b" * 64}, {"State": {}}, {"State": {"Running": False}},
                       {"State": {"Running": 1}}, {"HostConfig": {}},
                       {"HostConfig": {"NanoCpus": 0}}, {"HostConfig": {"NanoCpus": 2_000_000_000}}):
            with self.subTest(change=change):
                self.owned = {**original, **change}
                with self.assertRaises(ValueError):
                    self.ensure()
        for invalid in ("a" * 63, "g" * 64):
            with self.subTest(container=invalid):
                self.broker.container_id = invalid
                self.owned = {**original, "Id": invalid}
                with self.assertRaises(ValueError):
                    self.ensure()
        self.broker.native_display_exec.assert_not_called()

    def test_empty_defaults_are_written_once_and_verified(self):
        self.assertIs(self.ensure(b"\n", b"", b"\n", b"", b"1\n")["changed"], True)
        self.assertIs(self.ensure(b"1\n")["changed"], False)
        self.assertEqual(self.broker.native_display_exec.call_args_list, self.expected(APPLY + READS[:1]))

    def test_existing_debug_value_is_preserved(self):
        self.deadline = None
        for value in (b"0\n", b"4\n", b"custom\n"):
            with self.subTest(value=value):
                self.broker.native_display_exec.reset_mock()
                self.assertIs(self.ensure(value)["changed"], False)
                self.assertEqual(self.broker.native_display_exec.call_args_list, self.expected(READS[:1]))

    def test_existing_vendor_or_default_property_prevents_override(self):
        for vendor, default in ((b"2\n", b""), (b"", b"0\n")):
            with self.subTest(vendor=vendor, default=default):
                self.broker.native_display_exec.reset_mock()
                self.assertIs(self.ensure(b"\n", vendor, default)["changed"], False)
                reads = self.broker.native_display_exec.call_args_list
                self.assertIn(reads, [self.expected(READS), self.expected(READS[:2])] if vendor
                              else [self.expected(READS)])

    def test_unconfirmed_write_fails_without_retry(self):
        for value in (b"\n", b"2\n", b"1\n2\n"):
            with self.subTest(value=value):
                self.broker.native_display_exec.reset_mock()
                with self.assertRaises(ValueError):
                    self.ensure(b"", b"", b"", b"", value)
                self.assertEqual(self.broker.native_display_exec.call_args_list, self.expected(APPLY))


class RendererTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.manager = SimpleNamespace(context=SimpleNamespace(state_root=self.root))
        self.owned = {"Id": "b" * 64, "State": {"Running": True}, "HostConfig": {"NanoCpus": 10**9}}
        self.broker = SimpleNamespace(container_id=self.owned['Id'], native_display_exec=Mock())
        self.patch = self.root / "graphics-patch" / "graphics-patch.json"
        self.patch.parent.mkdir()
        self.save(runtime.DS_PATCH, runtime.DS_SELECTION)

    def save(self, patch, selection):
        import json
        self.patch.write_text(json.dumps({"patchId": patch, "selectionManifestSha256": selection}))
        self.patch.chmod(0o600)

    def ensure(self, *outputs):
        self.broker.native_display_exec.side_effect = [SimpleNamespace(stdout=out) for out in outputs]
        return runtime.ensure_qa_renderer(self.broker, self.manager, self.owned, deadline=120)

    def test_selects_existing_vulkan_driver_only_for_qualified_pair_and_reads_back(self):
        result = self.ensure(b'mesa', b'lvp', b'', b'1', b'', b'skiavk')
        self.assertTrue(result['changed'])
        self.assertEqual([x.args[1] for x in self.broker.native_display_exec.call_args_list][-2:],
                         [['setprop', 'debug.hwui.renderer', 'skiavk'], ['getprop', 'debug.hwui.renderer']])
        with self.assertRaisesRegex(ValueError, 'unconfirmed'):
            self.ensure(b'mesa', b'lvp', b'', b'1', b'', b'')

    def test_renderer_overrides_and_existing_selections_are_preserved(self):
        for props in ((b'mesa', b'lvp', b'skiagl'), (b'mesa', b'lvp', b'skiavk', b'1'),
                      (b'other',), (b'mesa', b'other')):
            self.assertFalse(self.ensure(*props)['changed'])
        self.assertTrue(all(x.args[1][0]=='getprop' for x in self.broker.native_display_exec.call_args_list))

    def test_unrelated_patch_and_foreign_owner_never_get_a_command(self):
        self.broker.container_id = '9' * 64
        with self.assertRaisesRegex(ValueError, 'owner'):
            self.ensure()
        self.save('other', runtime.DS_SELECTION)
        self.assertFalse(self.ensure()['changed'])
        self.save(runtime.DS_PATCH, 'other')
        self.assertFalse(self.ensure()['changed'])
        self.patch.unlink()
        self.assertFalse(self.ensure()['changed'])
        self.broker.native_display_exec.assert_not_called()
