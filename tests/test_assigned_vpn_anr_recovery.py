"""Bounded, owner-specific recovery for assigned-app and Play Store ANRs."""
import types
import unittest
from unittest.mock import patch

import test_assigned_vpn_connection as support

m = support.vpn
PACKAGE = support.PACKAGE


class Device:
    def __init__(self):
        self.closed = 0
        self.waits = 0
        self.system_closes = 0
        self.error = None
        self.on_tap = lambda resource: None

    def app_package(self):
        return PACKAGE

    def app_tap(self, resource):
        assert resource in (m.ANR_WAIT, m.ANR_CLOSE)
        if resource == m.ANR_WAIT:
            self.waits += 1
        else:
            self.system_closes += 1
        self.on_tap(resource)
        if self.error:
            raise self.error
        return True

    def app_close(self):
        self.closed += 1
        if self.error:
            raise self.error


class AnrRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.clock = support.Clock()
        self.enterContext(patch.object(m, "time", self.clock))
        self.device = Device()
        self.identity = ("/data/app/test/base.apk", 10123, "42")
        self.current_identity = self.identity
        self.pid = "1234"
        self.store_pid = "5678"
        self.focus = f"mCurrentFocus=Window{{abc u0 Application Not Responding: {PACKAGE}}}"
        self.logs = []
        self.reopened = []
        self.check = types.SimpleNamespace(identity=self.identity, previous=("old", 0), next_read=7)
        self.check._identity = lambda: self.current_identity
        self.check._shell = self.shell
        self.cycle = types.SimpleNamespace(
            package=PACKAGE, device=self.device, check=self.check, attempt=None,
            read_focus=lambda stage: self.focus, log=self.logs.append,
            reopen=self.reopened.append, connect_count=0, retry_observation=("old", 0))
        self.enterContext(patch.object(m, "AssignedVpnCheck", lambda cycle: self.check))
        self.target = ((0, 0, 1080, 2400), (100, 1200, 900, 1400), (1080, 2400, 0))

    def shell(self, *args):
        if args == ("pidof", PACKAGE):
            return self.pid
        if args == ("pidof", m.ANR_STORE):
            return self.store_pid
        raise AssertionError(args)

    def recover(self, target=None, deadline=100):
        with patch.object(m, "_anr_wait_target", return_value=target):
            return m.recover_anr(self.cycle, deadline)

    def test_missing_wait_hierarchy_restarts_owned_app(self):
        self.assertTrue(self.recover())
        self.assertEqual((self.device.closed, self.device.waits), (1, 0))
        self.assertEqual(self.reopened, [100])
        self.assertIsNone(self.check.previous)
        self.assertIsNone(self.cycle.retry_observation)
        self.assertEqual(self.check.next_read, float("-inf"))
        self.assertGreaterEqual(self.clock.now, 3)

    def test_failed_wait_read_can_use_independent_focus_restart(self):
        with patch.object(m, "_anr_wait_target", side_effect=m.FocusReadFailed):
            self.assertTrue(m.recover_anr(self.cycle, 100))
        self.assertEqual(self.device.closed, 1)

    def test_wait_is_attempted_once_then_persistent_anr_restarts(self):
        self.assertTrue(self.recover(self.target))
        self.assertEqual((self.device.waits, self.device.closed), (1, 0))
        self.assertTrue(self.recover(self.target))
        self.assertEqual((self.device.waits, self.device.closed), (1, 1))

    def test_unknown_wait_ack_is_not_replayed(self):
        self.device.error = RuntimeError("reply missing")
        self.assertTrue(self.recover(self.target))
        self.assertEqual(self.device.waits, 1)
        self.device.error = None
        self.assertTrue(self.recover(self.target))
        self.assertEqual((self.device.waits, self.device.closed), (1, 1))

    def test_unknown_restart_ack_is_not_replayed_in_this_attempt(self):
        self.device.error = RuntimeError("reply missing")
        with self.assertRaises(RuntimeError):
            self.recover()
        self.device.error = None
        self.assertFalse(self.recover())
        self.assertEqual(self.device.closed, 1)

    def test_active_assigned_tunnel_does_not_make_anr_permanent(self):
        # A persistent owned ANR is itself the restart reason. The normal
        # session must establish fresh route proof after reopening.
        self.assertTrue(self.recover())
        self.assertEqual(self.device.closed, 1)

    def test_reopened_attempt_cannot_restart_again(self):
        self.cycle.reopened = True
        self.assertFalse(self.recover())
        self.assertEqual(self.device.closed, 0)

    def test_other_package_anr_is_not_eligible(self):
        self.focus = self.focus.replace(PACKAGE, "org.unrelated")
        self.assertFalse(self.recover())
        self.assertEqual(self.device.closed, 0)

    def test_changed_identity_blocks_all_actions(self):
        other = types.SimpleNamespace(identity=("different", 10124, "1"))
        with patch.object(m, "AssignedVpnCheck", return_value=other):
            self.assertFalse(self.recover(self.target))
        self.assertEqual((self.device.waits, self.device.closed), (0, 0))

    def test_changed_pid_after_wait_blocks_restart(self):
        self.cycle.anr_waited_pid = "9999"
        self.assertFalse(self.recover())
        self.assertEqual(self.device.closed, 0)

    def test_connection_attempt_pid_must_match(self):
        self.cycle.attempt = ("9999", 1000)
        self.assertFalse(self.recover())
        self.assertEqual(self.device.closed, 0)

    def test_new_focus_during_quiet_period_blocks_restart(self):
        def sleep(seconds):
            self.clock.now += seconds
            self.focus = f"mCurrentFocus=Window{{def u0 {PACKAGE}/{PACKAGE}.Home}}"
        self.clock.sleep = sleep
        self.assertFalse(self.recover())
        self.assertEqual(self.device.closed, 0)

    def test_identity_change_during_quiet_period_blocks_restart(self):
        def sleep(seconds):
            self.clock.now += seconds
            self.current_identity = ("changed", 10124, "1")
        self.clock.sleep = sleep
        self.assertFalse(self.recover())
        self.assertEqual(self.device.closed, 0)

    def test_insufficient_original_budget_never_restarts(self):
        self.assertFalse(self.recover(deadline=m.RETRY_RESERVE + 3))
        self.assertEqual((self.device.waits, self.device.closed), (0, 0))

    def test_observed_permission_underlay_does_not_hide_owned_anr(self):
        self.focus += ("\nmFocusedApp=ActivityRecord{c123 u0 "
                       "com.android.permissioncontroller/.permission.ui.GrantPermissionsActivity t22}")
        self.assertIsNone(m._anr_focus(self.focus, PACKAGE))
        self.assertTrue(self.recover())
        self.assertEqual((self.device.closed, self.device.waits), (1, 0))

    def test_crash_guard_routes_observed_owned_anr_to_recovery(self):
        self.focus += ("\nmFocusedApp=ActivityRecord{c123 u0 "
                       "com.android.permissioncontroller/.permission.ui.GrantPermissionsActivity t22}")
        self.cycle.deadline = 100
        with patch.object(m, "_anr_wait_target", return_value=None):
            with self.assertRaises(m.ResumeObservation):
                m.Cycle.check_target_crash(self.cycle)
        self.assertEqual(self.device.closed, 1)

    def test_unrelated_or_wrong_user_underlay_never_authorizes_owned_restart(self):
        current = self.focus
        for component in ("org.foreign/.Home", "com.android.permissioncontroller/.Other"):
            with self.subTest(component=component):
                self.focus = current + f"\nmFocusedApp=ActivityRecord{{c123 u0 {component} t22}}"
                self.assertFalse(self.recover())
        self.focus = current + ("\nmFocusedApp=ActivityRecord{c123 u10 "
                                "com.android.permissioncontroller/.permission.ui.GrantPermissionsActivity t22}")
        self.assertFalse(self.recover())
        self.assertEqual(self.device.closed, 0)

    def store_focus(self):
        self.focus = (f"mCurrentFocus=Window{{abc u0 {m.ANR_PREFIX}{m.ANR_STORE}}}\n"
                      f"mFocusedApp=ActivityRecord{{def u0 {m.ANR_STORE}/"
                      "com.google.android.finsky.unauthenticated.activity.UnauthenticatedMainActivity t922}")

    def clear_dialog(self, resource):
        self.focus = f"mCurrentFocus=Window{{def u0 {PACKAGE}/{PACKAGE}.Home}}"

    def recover_store(self, target=True, deadline=100):
        with patch.object(m, "_anr_control_target", return_value=self.target if target else None):
            return m.recover_store_anr(self.cycle, deadline)

    def test_store_system_close_preserves_assigned_process_and_budgets(self):
        self.store_focus()
        self.device.on_tap = self.clear_dialog
        self.cycle.connect_count = m.MAX_CONNECTS
        self.assertTrue(self.recover_store())
        self.assertEqual((self.device.system_closes, self.device.closed), (1, 0))
        self.assertEqual(self.reopened, [100])
        self.assertEqual(self.cycle.connect_count, m.MAX_CONNECTS)
        self.assertIsNone(self.check.previous)
        self.assertIsNone(self.cycle.retry_observation)
        self.assertFalse(self.recover_store())
        self.assertEqual(self.device.system_closes, 1)

    def test_unknown_store_close_ack_is_observed_without_replay(self):
        self.store_focus()
        self.device.on_tap = self.clear_dialog
        self.device.error = RuntimeError("reply missing after input")
        self.assertTrue(self.recover_store())
        self.assertEqual((self.device.system_closes, self.device.closed), (1, 0))
        self.assertEqual(self.reopened, [100])

    def test_persistent_store_anr_is_bounded_even_with_unknown_ack(self):
        self.store_focus()
        self.device.error = RuntimeError("reply missing")
        self.assertFalse(self.recover_store())
        self.assertEqual(self.clock.now, m.RECOVERY_SETTLE_SECONDS)
        self.device.error = None
        self.assertFalse(self.recover_store())
        self.assertEqual((self.device.system_closes, self.device.closed), (1, 0))
        self.assertEqual(self.reopened, [])

    def test_missing_store_close_hierarchy_never_closes_assigned_app(self):
        self.store_focus()
        self.assertFalse(self.recover_store(target=False))
        self.assertEqual((self.device.system_closes, self.device.closed), (0, 0))

    def test_store_wrong_owner_pid_or_budget_blocks_input(self):
        for change in ("foreign", "pid", "budget"):
            with self.subTest(change=change):
                self.store_focus()
                self.store_pid = "5678"
                deadline = 100
                if change == "foreign":
                    self.focus = self.focus.replace(m.ANR_STORE, "org.unrelated")
                elif change == "pid":
                    self.store_pid = "5678 9012"
                else:
                    deadline = m.RETRY_RESERVE + m.RECOVERY_SETTLE_SECONDS
                self.assertFalse(self.recover_store(deadline=deadline))
        self.assertEqual((self.device.system_closes, self.device.closed), (0, 0))

    def test_store_process_or_assignment_change_during_proof_blocks_input(self):
        self.store_focus()
        def changed(*args):
            self.store_pid = "9012"
            return self.target
        with patch.object(m, "_anr_control_target", side_effect=changed):
            self.assertFalse(m.recover_store_anr(self.cycle, 100))
        self.assertEqual(self.device.system_closes, 0)

    def test_unreadable_post_close_focus_does_not_claim_recovery(self):
        self.store_focus()
        self.device.on_tap = lambda resource: setattr(self, "focus", "mCurrentFocus=null")
        self.assertFalse(self.recover_store())
        self.assertEqual(self.reopened, [])

    def test_changed_assigned_process_after_store_close_blocks_reopen(self):
        self.store_focus()
        def changed(resource):
            self.clear_dialog(resource)
            self.pid = "9012"
        self.device.on_tap = changed
        self.assertFalse(self.recover_store())
        self.assertEqual(self.reopened, [])


class AnrControlProofTests(unittest.TestCase):
    def setUp(self):
        self.window = support.snapshot("android", m.ANR_PREFIX + PACKAGE)
        self.window["focus_observation"]["token"] = "abc"
        root = self.window["windows"][0]
        root["window_type"] = "TYPE_SYSTEM"
        self.button = self.window["controls"][1]
        self.button.update(resource_id=m.ANR_WAIT, window_type="TYPE_SYSTEM")
        self.cycle = types.SimpleNamespace(package=PACKAGE, observe=lambda: self.window,
                                          canonical_component=m.Cycle.canonical_component)
        self.cycle.paired_focus = lambda w: m.Cycle.paired_focus(self.cycle, w)

    def test_exact_system_root_control_is_required(self):
        self.assertIsNotNone(m._anr_wait_target(self.cycle, "abc"))
        self.assertIsNone(m._anr_wait_target(self.cycle, "bad"))
        self.assertIsNone(m._anr_control_target(self.cycle, "abc", m.ANR_STORE, m.ANR_WAIT))
        self.assertIsNone(m._anr_control_target(self.cycle, "abc", PACKAGE, m.ANR_CLOSE))

    def test_stale_ambiguous_or_foreign_system_controls_are_rejected(self):
        self.window["focus_observation"]["elapsed_seconds"] = m.ANR_READ_LIMIT + 1
        self.assertIsNone(m._anr_wait_target(self.cycle, "abc"))
        self.window["focus_observation"]["elapsed_seconds"] = 0.1
        self.window["controls"].append(dict(self.button))
        self.assertIsNone(m._anr_wait_target(self.cycle, "abc"))
        self.window["controls"].pop()
        self.window["windows"][0]["root_package"] = PACKAGE
        self.assertIsNone(m._anr_wait_target(self.cycle, "abc"))


if __name__ == "__main__":
    unittest.main()
