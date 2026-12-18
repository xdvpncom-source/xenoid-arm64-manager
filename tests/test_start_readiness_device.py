"""Offline tests of the device readiness actions and their safety boundaries."""
import importlib.util
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "addons" / "start-readiness" / "device.py"
SPEC = importlib.util.spec_from_file_location("start_readiness_device", SOURCE)
device = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(device)


class Guest:
    """Only the five operations supported by process() are available."""

    def __init__(self, *, protected=False, after_boot=False, after_open=False,
                 granted=False, failure=None):
        self.window = protected
        self.after_boot = after_boot
        self.after_open = after_open
        self.has_grant = granted
        self.failure = failure
        self.calls = []

    def _record(self, name):
        self.calls.append(name)
        if self.failure == name:
            raise RuntimeError(name + " failed")

    def guard(self):
        self._record("guard")

    def protected(self):
        self._record("protected")
        return self.window

    def reboot(self):
        self._record("reboot")
        self.window = self.after_boot

    def open_app(self):
        self._record("open_app")
        self.window = self.after_open

    def granted(self):
        self._record("granted")
        return self.has_grant


class TestDeviceReadiness(unittest.TestCase):
    def assert_actions(self, guest, *expected):
        # Additional validation between operations is allowed.
        self.assertEqual(guest.calls[:1], ["guard"])
        self.assertEqual([x for x in guest.calls if x != "guard"], list(expected))

    def assert_grant_check(self, guest, *before_grant):
        if guest.has_grant:
            self.assert_actions(guest, *before_grant, "granted", "protected")
        else:
            self.assert_actions(guest, *before_grant, "granted")

    def test_failed_guard_prevents_every_action(self):
        for action in ("reboot", "open", "poll"):
            with self.subTest(action=action):
                guest = Guest(failure="guard")
                with self.assertRaises(RuntimeError):
                    device.process(guest, action, True)
                self.assertEqual(guest.calls, ["guard"])

    def test_protected_before_reboot_leaves_device_untouched(self):
        for vpn in (True, False):
            with self.subTest(vpn=vpn):
                guest = Guest(protected=True, granted=True)
                self.assertEqual(device.process(guest, "reboot", vpn), "protected_before")
                self.assert_actions(guest, "protected")

    def test_failed_reboot_never_opens_or_checks_grant(self):
        guest = Guest(failure="reboot")
        with self.assertRaises(RuntimeError):
            device.process(guest, "reboot", True)
        self.assert_actions(guest, "protected", "reboot")

    def test_protected_after_reboot_blocks_readiness_even_if_granted(self):
        for vpn in (True, False):
            with self.subTest(vpn=vpn):
                guest = Guest(after_boot=True, granted=True)
                self.assertEqual(device.process(guest, "reboot", vpn), "protected_after")
                self.assert_actions(guest, "protected", "reboot", "protected")

    def test_vpn_reboot_opens_once_before_reading_grant(self):
        for granted, result in ((True, "ready"), (False, "consent")):
            with self.subTest(granted=granted):
                guest = Guest(granted=granted)
                self.assertEqual(device.process(guest, "reboot", True), result)
                self.assert_grant_check(guest, "protected", "reboot", "protected", "open_app")

    def test_non_vpn_actions_do_not_open_or_read_vpn_grants(self):
        for action, expected in (("reboot", ("protected", "reboot", "protected")),
                                 ("open", ("protected",))):
            with self.subTest(action=action):
                guest = Guest()
                self.assertEqual(device.process(guest, action, False), "ready")
                self.assert_actions(guest, *expected)

    def test_open_never_reboots_when_protected(self):
        guest = Guest(protected=True, granted=True)
        self.assertEqual(device.process(guest, "open", True), "protected_after")
        self.assert_actions(guest, "protected")

    def test_open_only_checks_the_grant_after_opening(self):
        for granted, result in ((True, "ready"), (False, "consent")):
            with self.subTest(granted=granted):
                guest = Guest(granted=granted)
                self.assertEqual(device.process(guest, "open", True), result)
                self.assert_grant_check(guest, "protected", "open_app")

    def test_new_protected_window_after_open_blocks_an_existing_grant(self):
        guest = Guest(after_open=True, granted=True)
        self.assertEqual(device.process(guest, "open", True), "consent")
        self.assert_grant_check(guest, "protected", "open_app")

    def test_failed_open_cannot_report_ready_or_retry(self):
        guest = Guest(failure="open_app", granted=True)
        with self.assertRaises(RuntimeError):
            device.process(guest, "open", True)
        self.assert_actions(guest, "protected", "open_app")

    def test_poll_waits_for_real_grant_and_clear_window_without_reopening(self):
        guest = Guest()
        self.assertEqual(device.process(guest, "open", True), "consent")
        self.assert_actions(guest, "protected", "open_app", "granted")
        for protected, granted, expected in ((False, False, "consent"),
                                              (True, True, "consent"),
                                              (False, True, "ready")):
            with self.subTest(protected=protected, granted=granted):
                guest.calls.clear()
                guest.window = protected
                guest.has_grant = granted
                self.assertEqual(device.process(guest, "poll", True), expected)
                if protected:
                    self.assert_actions(guest, "protected")
                else:
                    self.assert_grant_check(guest, "protected")

    def test_unavailable_grant_is_not_read_as_confirmation(self):
        guest = Guest(failure="granted")
        with self.assertRaises(RuntimeError):
            device.process(guest, "poll", True)
        self.assert_actions(guest, "protected", "granted")

    def test_unknown_action_does_not_run_other_actions(self):
        guest = Guest()
        with self.assertRaises(RuntimeError):
            device.process(guest, "unknown", True)
        self.assertTrue(all(call == "guard" for call in guest.calls))


if __name__ == "__main__":
    unittest.main()
