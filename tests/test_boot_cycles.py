"""Exercise the timer policy and rollback boundaries without touching Docker."""

from contextlib import ExitStack, nullcontext
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

FILE = Path(__file__).resolve().parents[1] / "addons/boot-health/boot_health.py"
spec = importlib.util.spec_from_file_location("boot_cycles", FILE)
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)

CID = "a" * 64
START = "2026-01-02T03:04:05.001Z"
BINDING = ("test", {"name": "placeholder"})
OBS = {"Id": CID, "State": {"StartedAt": START}}


def plan(action):
    return {"ok": True, "resumed": False, "dryRun": action != "applied", "plan": {
        "runtimeAction": "restart" if action == "applied" else action,
        "imageAction": "reuse-selected", "bootSeedAction": "none", "resolution": "complete",
        "identityAction": "inspect", "protectionAction": "reconcile", "cameraAction": "reuse",
        "artifactTargets": [], "deployComponents": [], "recreateReasons": [], "blockers": [],
    }}


class Timers(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.object(h, "STATE", self.root))
        stack.enter_context(patch.object(h.subprocess, "Popen", side_effect=AssertionError("unexpected command")))
        self.observe = stack.enter_context(patch.object(h, "observe", return_value=("stale", OBS)))
        # Only the test fixture has an unprivileged file owner.
        stack.enter_context(patch.object(h, "read_safe", side_effect=Path.read_bytes))
        self.invoke = stack.enter_context(patch.object(h, "invoke"))
        self.invoke.side_effect = [plan("restart"), plan("applied"), plan("reuse")]
        self.manager = stack.enter_context(patch.object(h, "runtime_manager")).return_value
        self.manager.forward_daemon_port.return_value = {"ok": True, "already": True}
        self.fleet = Mock()
        self.fleet.call.return_value = Mock(returncode=0, stdout=h.json.dumps(dict(
            ok=True, bootstrap=dict(ok=True, ready=True, transportReady=True, controlReady=True))))
        self.transport = self.manager.daemon_client.return_value.bootstrap_status
        self.transport.return_value = {"state": "ready", "ok": True}
        self.initial = {"state": "transport_ready", "components": {
            k: {"state": "pending"} for k in ("location", "proxy", "camera", "keybox")}}
        self.ready = stack.enter_context(patch.object(h, "check_components"))
        self.check = stack.enter_context(patch.object(h, "check_runtime"))
        self.same = ((CID, "image", START, 42, "volume", 8, 201), [])
        self.snap = stack.enter_context(patch.object(h, "snapshot", return_value=self.same))
        self.backup = stack.enter_context(patch.object(h, "backup"))
        stack.enter_context(patch.object(h, "lock", return_value=nullcontext()))
        for key in ["PANEL", "GRAPHICS", "HOME"]:
            stack.enter_context(patch.object(h, key, self.root))

    def call(self, mode="watch"):
        return h.consider("1", BINDING, self.fleet, mode)

    def test_skip_ineligible_and_check_only(self):
        for status in ("current", "untracked", "stopped"):
            self.observe.return_value = (status, None)
            self.assertEqual(self.call(), status)
        self.observe.return_value = ("stale", OBS)
        self.assertEqual(self.call("check"), "stale")
        self.assertEqual(list(self.root.iterdir()), [])
        self.invoke.assert_not_called()

    def test_two_matching_observations_and_one_recovery(self):
        self.assertEqual(self.call(), "waiting")
        self.assertEqual(self.call(), "waiting")
        self.invoke.assert_not_called()
        seen = self.root / "1.observed"
        h.os.utime(seen, (1, 1))
        self.assertEqual(self.call(), "recovered")
        self.assertEqual(self.call(), "needs-review")
        self.backup.assert_called_once()
        self.check.assert_called_once()
        self.assertEqual([x.args[2] for x in self.invoke.call_args_list], [True, False, True])

    def test_different_start_resets_observation_delay(self):
        self.assertEqual(self.call(), "waiting")
        h.os.utime(self.root / "1.observed", (1, 1))
        self.observe.return_value = ("stale", dict(OBS, State={"StartedAt": "next"}))
        self.assertEqual(self.call(), "waiting")
        self.invoke.assert_not_called()

    def test_busy_or_unexpected_plan_blocks_action(self):
        self.snap.side_effect = h.Refused("worker-busy")
        with self.assertRaises(h.Refused):
            self.call("repair")
        self.invoke.assert_not_called()
        self.snap.side_effect = None
        self.invoke.side_effect = [plan("recreate")]
        with self.assertRaises(h.Refused):
            self.call("repair")
        self.backup.assert_not_called()

    def test_ownership_or_volume_change_between_plan_and_apply(self):
        self.snap.side_effect = [self.same, (("other",), [])]
        with self.assertRaises(h.Refused):
            self.call("repair")
        self.assertEqual(self.invoke.call_count, 1)
        self.assertFalse((self.root / "1.attempt").exists())

    def test_backup_error_never_runs_up(self):
        self.backup.side_effect = OSError("no space")
        with self.assertRaises(OSError):
            self.call("repair")
        self.assertEqual(self.invoke.call_count, 1)
        self.assertFalse((self.root / "1.attempt").exists())

    def test_failed_up_latches_against_repeat(self):
        self.invoke.side_effect = [plan("restart"), h.Refused("incomplete-up")]
        with self.assertRaises(h.Refused):
            self.call("repair")
        self.assertEqual(self.call(), "needs-review")
        self.check.assert_not_called()

    def test_no_success_if_postcheck_fails(self):
        self.check.side_effect = h.Refused("boot-check-failed")
        with self.assertRaises(h.Refused):
            self.call("repair")
        self.assertEqual(self.invoke.call_count, 2)

    def test_current_does_not_hide_failed_postcheck(self):
        self.check.side_effect = h.Refused("boot-check-failed")
        with self.assertRaises(h.Refused):
            self.call("repair")
        self.observe.return_value = ("current", OBS)
        for mode in ("check", "watch", "repair"):
            self.assertEqual(self.call(mode), "needs-review")
        self.assertEqual(self.invoke.call_count, 2)

    def test_successful_attempt_accepts_current_only(self):
        self.assertEqual(self.call("repair"), "recovered")
        self.observe.return_value = ("current", OBS)
        self.assertEqual(self.call("check"), "current")
        self.observe.return_value = ("stale", OBS)
        self.assertEqual(self.call("repair"), "needs-review")

    def test_component_drift_blocks_up(self):
        self.ready.side_effect = h.Refused("components-not-ready")
        with self.assertRaises(h.Refused):
            self.call("repair")
        self.assertEqual(self.invoke.call_count, 1)
        self.backup.assert_not_called()

    def test_only_boot_recovery_is_eligible(self):
        runtime = {k: True for k in (
            "rootfsGraphicsPatchMatches", "rootfsGraphicsImageCompatible", "ownershipValid",
            "integrationIdentityValid", "storageValid", "createSpecMatches", "networkMatches", "volumeMatches")}
        runtime.update(state="running", storageMigrationRequired=False, bootSeedRequired=False)
        parts = {k: {"state": "matching"} for k in (
            "daemon", "identity", "location", "proxy", "keybox", "camera", "google")}
        parts["google"]["bindingReady"] = True
        parts["graphics"] = {"ok": True}
        parts["deploy"] = {k: {"state": "matching"} for k in ("input", "glesRenderer")}
        parts["protection"] = dict(state="drift", replacementRequired=False, maintenanceRequired=False)
        observed = dict(runtime=runtime, components=parts, artifactTargets=[])
        self.assertTrue(h.compatible(observed))
        for obj, change in [(parts["google"], dict(bindingReady=False)), (runtime, dict(bootSeedRequired=True)),
                            (parts["deploy"]["input"], dict(state="unknown")),
                            (parts["protection"], dict(maintenanceRequired=True)),
                            (observed, dict(artifactTargets=["input"]))]:
            with patch.dict(obj, change):
                self.assertFalse(h.compatible(observed))

    def test_restore_only_the_same_management_lease(self):
        self.manager.forward_daemon_port.return_value = {"ok": True, "reconciled": True}
        self.assertEqual(self.call("repair"), "recovered")
        self.manager.forward_daemon_port.assert_called_once_with(expected_runtime=(CID, 42, START))

    def test_link_conflict_stops_before_up(self):
        self.manager.forward_daemon_port.return_value = {"ok": False}
        with self.assertRaisesRegex(h.Refused, "management-link"):
            self.call("repair")
        self.invoke.assert_not_called()
        self.assertFalse((self.root / "1.attempt").exists())

    def test_no_link_changes_for_check_or_current(self):
        self.assertEqual(self.call("check"), "stale")
        self.observe.return_value = ("current", OBS)
        self.assertEqual(self.call("watch"), "current")
        self.manager.forward_daemon_port.assert_not_called()

    def test_transport_ready_must_return_to_a_strict_preview(self):
        self.transport.side_effect = [self.initial, self.initial, self.transport.return_value]
        cold = plan("restart")
        cold["plan"]["locationAction"] = "converge"
        self.invoke.side_effect = [cold, plan("restart"), plan("applied"), plan("reuse")]
        self.assertEqual(self.call("repair"), "recovered")
        self.fleet.call.assert_called_once_with(["daemon", "ensure"], device_id="1", capture=True)
        self.assertEqual([x.args[2] for x in self.invoke.call_args_list], [True, True, False, True])
        self.assertEqual(self.ready.call_count, 2)

    def test_unresolved_component_drift_cannot_run_up(self):
        self.transport.side_effect = [self.initial, self.initial, self.transport.return_value]
        cold = plan("restart")
        cold["plan"]["locationAction"] = "converge"
        self.invoke.side_effect = [cold, cold]
        with self.assertRaisesRegex(h.Refused, "unexpected-plan"):
            self.call("repair")
        self.assertTrue(all(x.args[2] for x in self.invoke.call_args_list))
        self.assertEqual(self.call("watch"), "needs-review")

    def test_daemon_error_is_retained_and_never_ignored(self):
        self.transport.return_value = self.initial
        self.fleet.call.return_value = Mock(returncode=1)
        with self.assertRaisesRegex(h.Refused, "bootstrap-failed"):
            self.call("repair")
        self.assertEqual(self.invoke.call_count, 1)
        self.assertEqual(self.call("check"), "needs-review")

    def test_partial_bootstrap_is_not_assumed_safe(self):
        self.initial["components"].pop("camera")
        self.transport.return_value = self.initial
        with self.assertRaisesRegex(h.Refused, "unexpected-bootstrap-state"):
            self.call("repair")
        self.fleet.call.assert_not_called()
        self.invoke.assert_not_called()

    def test_backup_before_component_startup(self):
        self.transport.return_value = self.initial
        self.backup.side_effect = OSError("no space")
        with self.assertRaises(OSError):
            self.call("repair")
        self.fleet.call.assert_not_called()

    def test_incomplete_reuse_is_an_error(self):
        self.invoke.side_effect = [plan("restart"), plan("applied"), plan("restart")]
        with self.assertRaisesRegex(h.Refused, "reuse"):
            self.call("repair")


if __name__ == "__main__":
    unittest.main()
