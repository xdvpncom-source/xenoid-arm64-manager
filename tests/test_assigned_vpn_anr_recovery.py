"""Bounded recovery for a verified ANR of the assigned app only."""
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
        self.error = None

    def app_package(self):
        return PACKAGE

    def app_tap(self, resource):
        assert resource == m.ANR_WAIT
        self.waits += 1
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


if __name__ == "__main__":
    unittest.main()
