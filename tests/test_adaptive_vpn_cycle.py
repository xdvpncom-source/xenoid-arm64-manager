"""Offline behavior contracts for the editable adaptive VPN workflow.

This module loads the workflow itself, not the legacy qa module imported by
older fixture helpers. Set XENOID_TEST_CYCLE_SOURCE to replay the same scenarios
against an archived workflow. All ads and Android observations here are fakes.
"""
import copy
import importlib.util
import os
from pathlib import Path
import signal
import sys
import time as wall_time
import types
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get("XENOID_TEST_CYCLE_SOURCE", ROOT / "examples/adaptive-vpn-cycle.py"))
PACKAGE = "qa.adaptive"
UP = {"connected": True, "retried": False}
DOWN = {"connected": False, "retried": False,
        "detail": "No connected Android VPN route found for " + PACKAGE}


def load_workflow():
    spec = importlib.util.spec_from_file_location("adaptive_workflow_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"xenoid_device": types.SimpleNamespace(Device=object)}):
        spec.loader.exec_module(module)
    return module


class Clock:
    """Virtual blocking SDK time shares the same hard attempt deadline."""
    def __init__(self, module, deadline=300):
        self.module, self.now, self.deadline = module, 0.0, deadline
        self.sleeps = []

    def monotonic(self):
        return self.now

    def time(self):
        return 1900000000 + self.now

    def sleep(self, seconds):
        if seconds < 0:
            raise AssertionError("negative sleep")
        self.sleeps.append(seconds)
        if self.deadline is not None and self.now + seconds >= self.deadline:
            self.now = self.deadline
            raise self.module.AttemptExpired()
        self.now += seconds


class Device:
    """Small independent SDK fake, including paired WM/accessibility evidence."""
    def __init__(self, module, clock, *, startup_ad=False, receipt=UP,
                 late_popup=False, popup_at=None, invalid_view=None,
                 observation_seconds=0, grant=True, unreadable_at=None,
                 permission_after_popup=False, crash_after_connect=False,
                 requester_valid=True):
        self.module, self.clock = module, clock
        self.startup_ad, self.receipt = startup_ad, receipt
        self.late_popup, self.popup_at, self.popup_injected = late_popup, popup_at, False
        self.invalid_view, self.observation_seconds = invalid_view, observation_seconds
        self.grant = grant
        self.unreadable_at, self.unreadable_seen = unreadable_at, False
        self.permission_after_popup = permission_after_popup
        self.crash_after_connect, self.requester_valid = crash_after_connect, requester_valid
        self.state, self.trace, self.logs = "closed", [], []
        self.clear_count = self.open_count = 0

    def settings(self):
        return {"android_user": 0, "package": PACKAGE}

    def configure_run(self, **options):
        self.trace.append(("configure", self.clock.now))

    def app_package(self):
        return PACKAGE

    def log(self, message):
        self.logs.append(message)

    def app_open(self):
        self.open_count += 1
        self.trace.append(("open", self.clock.now))
        self.state = "main"

    def app_close(self):
        self.trace.append(("close", self.clock.now))
        self.state = "closed"

    def clear_data(self, package, user):
        self.clear_count += 1
        self.trace.append(("clear", self.clock.now))
        if package != PACKAGE or str(user) != "0":
            raise AssertionError("wrong assigned package/user")
        return "Success"

    def inspect_window(self, **options):
        self.clock.sleep(self.observation_seconds)
        if (self.popup_at is not None and self.clock.now >= self.popup_at
                and self.state == "connected" and not self.popup_injected):
            self.popup_injected = True
            self.state = "late_popup"
        self.trace.append(("observe", self.clock.now, self.state))
        is_ad = self.state in ("startup_ad", "late_popup")
        owner = {"vpn": self.module.VPN_PACKAGE, "crash": "android",
                 "home": "com.android.launcher3"}.get(self.state, PACKAGE)
        component = {"vpn": self.module.VPN_CONFIRM, "crash": "Application Error: " + PACKAGE,
                     "home": "com.android.launcher3/.Home"}.get(self.state,
                     PACKAGE + ("/com.google.android.gms.ads.AdActivity" if is_ad else "/.MainActivity"))
        token, wid = ("a789", 3) if self.state == "vpn" else (("a456", 2) if is_ad else ("a123", 1))

        def node(text="", desc="", bounds=(400, 800, 600, 1000), cls="android.widget.Button"):
            return {"text": text, "content_desc": desc, "resource_id": "", "class_name": cls,
                    "bounds": list(bounds), "package": owner, "enabled": True, "clickable": True,
                    "display_id": 0, "window_id": wid, "window_active": True, "window_focused": True,
                    "window_type": "TYPE_APPLICATION"}

        windows = []
        if self.state == "vpn":
            viewport = [100, 600, 980, 1500]
            warning = node("Connection request", bounds=(150, 650, 900, 1200), cls="android.widget.TextView")
            warning.update(resource_id=owner + ":id/warning", clickable=False)
            positive = node("OK", bounds=(700, 1300, 900, 1400))
            positive["resource_id"] = "android:id/button1"
            items = [warning, positive]
            for item in items:
                item.update(window_layer=1, window_bounds=viewport)
            windows = [{"window_id": wid, "window_layer": 1, "window_bounds": viewport,
                        "window_type": "TYPE_APPLICATION", "root_package": owner,
                        "root_node_present_in_XML": True, "window_active": True,
                        "window_focused": True, "display_id": 0}]
        elif self.state == "crash":
            positive = node("Close app", bounds=(700, 1300, 900, 1400))
            positive["resource_id"] = "android:id/aerr_close"
            items = [positive]
        elif is_ad:
            root = node(desc="Test ad", bounds=(0, 0, 1080, 2400), cls="android.widget.FrameLayout")
            root["clickable"] = False
            items = [root, node(desc="Interstitial close button", bounds=(980, 30, 1040, 90),
                                cls="android.widget.ImageButton")]
        else:
            items = [node("Connect" if self.state == "main" else "Connected")]
        proof = {"schema": "xenoid.wm-focus-observation/v1", "exact_match": True,
                 "geometry_match": True, "display_id": 0, "token": token, "user": 0,
                 "package": owner, "component": component, "elapsed_seconds": 0,
                 "hierarchy_state": "available", "active_application_windows": 1}
        view = {"package": owner, "component": component, "stable": True, "truncated": False,
                "display_id": 0, "controls": items, "focus_observation": proof, "windows": windows}
        if (self.unreadable_at is not None and self.clock.now >= self.unreadable_at
                and not self.unreadable_seen):
            self.unreadable_seen = True
            self.trace.append(("unreadable", self.clock.now))
            view["stable"] = False
        if self.invalid_view:
            update = copy.deepcopy(self.invalid_view)
            if "focus_observation" in update:
                proof.update(update.pop("focus_observation"))
            view.update(update)
        return view

    def tap(self, x, y):
        self.trace.append(("tap", self.clock.now, self.state))
        if self.state == "main":
            self.state = ("crash" if self.crash_after_connect else
                          ("startup_ad" if self.startup_ad else "connected"))
        elif self.state in ("startup_ad", "late_popup"):
            self.trace.append(("popup_closed", self.clock.now))
            self.state = "vpn" if self.permission_after_popup else "connected"
        elif self.state == "vpn":
            self.trace.append(("vpn_approved", self.clock.now))
            self.grant, self.state = True, "connected"
        elif self.state == "crash":
            self.trace.append(("crash_closed", self.clock.now))
            self.state = "home"
        else:
            raise AssertionError("unexpected input")

    def check_v2_connection(self):
        result = DOWN if self.state == "startup_ad" else (
            self.receipt(self.clock.now) if callable(self.receipt) else copy.deepcopy(self.receipt))
        self.trace.append(("route", self.clock.now, result))
        if result == UP and self.late_popup and not self.popup_injected:
            self.popup_injected = True
            self.state = "late_popup"
        return result

    def adb(self, args):
        if args == self.module.CRASH_FOCUS_COMMAND:
            ad = self.state in ("startup_ad", "late_popup")
            component = {"vpn": self.module.VPN_CONFIRM, "crash": "Application Error: " + PACKAGE,
                         "home": "com.android.launcher3/.Home"}.get(self.state,
                         PACKAGE + ("/com.google.android.gms.ads.AdActivity" if ad else "/.MainActivity"))
            return "mCurrentFocus=Window{a123 u0 " + component + "}"
        if args[:3] == ["shell", "appops", "get"]:
            return "ACTIVATE_VPN: " + ("allow" if self.grant else "deny")
        if args == ["shell", "am", "get-current-user"]:
            return "0"
        if args[:5] == ["shell", "cmd", "package", "resolve-activity", "--brief"]:
            return "com.android.launcher3/.Home"
        if args[:4] == ["shell", "pm", "list", "packages"]:
            return "package:" + PACKAGE + " uid:10034"
        if args == ["shell", "dumpsys", "connectivity"]:
            return ("Current Networks:\n  NetworkAgentInfo{network{100} ni{MOBILE CONNECTED extra} "
                    "Transports: CELLULAR Capabilities: INTERNET}\nNetwork Requests:\n")
        if args == ["shell", "dumpsys", "activity", "-a", "activities"]:
            activity = "ActivityRecord{b123 u0 com.android.vpndialogs/.ConfirmDialog t99}"
            uid = "10034" if self.requester_valid else "10035"
            return ("Display #0 (activities from top to bottom):\n"
                    "  topResumedActivity=" + activity + "\n  * Hist #0: " + activity + "\n"
                    "    launchedFromUid=" + uid + " launchedFromPackage=" + PACKAGE + " userId=0\n")
        raise AssertionError("unexpected shell read: " + repr(args))


class AdaptiveContracts(unittest.TestCase):
    def setUp(self):
        self.m = load_workflow()
        self.clock = Clock(self.m)
        # Isolate readiness behavior from initial app render delay; do not
        # replace any readiness, route, popup, quiet, or legacy-dwell method.
        for name, value in (("time", self.clock), ("CONNECT_RENDER_SECONDS", 0),
                            ("POST_ACTION_QUIET_SECONDS", 0)):
            p = patch.object(self.m, name, value)
            p.start()
            self.addCleanup(p.stop)

    def cycle(self, **options):
        device = Device(self.m, self.clock, **options)
        cycle = self.m.Cycle(device, PACKAGE)
        cycle.regenerate_after_success = Mock(return_value=False)
        return cycle, device

    def awaiting(self, **options):
        cycle, device = self.cycle(**options)
        device.state = "connected"
        cycle._attempt_deadline = 60
        return cycle, device

    def assert_not_connected_ready(self, cycle):
        try:
            result = cycle.await_connected_ready()
        except (RuntimeError, self.m.AttemptExpired):
            return
        self.assertIsNot(result, True)

    def test_no_ad_positive_route_uses_five_second_quiet_without_legacy_holds(self):
        cycle, device = self.cycle()
        cycle.run()
        self.assertGreaterEqual(self.clock.now, 5)
        self.assertLess(self.clock.now, 10, "ready app must not incur fixed90–120s or10s holds")
        self.assertEqual(device.clear_count, 1)
        cycle.regenerate_after_success.assert_called_once()
        self.assertIn("QA cycle completed successfully", device.logs)

    def test_startup_popup_is_closed_before_waiting_for_actual_tunnel_start(self):
        cycle, device = self.cycle(startup_ad=True)
        cycle.run()
        closed = next(t[1] for t in device.trace if t[0] == "popup_closed")
        self.assertLess(closed, 10, "test startup popup blocks actual tunnel creation")
        self.assertTrue(any(t[0] == "route" and t[2] == UP for t in device.trace))
        self.assertEqual(device.clear_count, 1)
        cycle.regenerate_after_success.assert_called_once()

    def test_false_unknown_malformed_and_retried_route_receipts_never_authorize_success(self):
        for receipt in (DOWN, None, {}, {"connected": 1, "retried": False},
                        {"connected": True, "retried": True}):
            with self.subTest(receipt=receipt):
                self.clock.now = 0
                cycle, device = self.awaiting(receipt=receipt)
                self.assert_not_connected_ready(cycle)
                cycle.regenerate_after_success.assert_not_called()
                self.assertNotIn("QA cycle completed successfully", device.logs)

    def test_incomplete_or_unowned_ui_cannot_turn_route_up_into_success(self):
        for invalid in ({"stable": False}, {"truncated": True},
                        {"focus_observation": {"hierarchy_state": "partial_application_root_missing"}},
                        {"focus_observation": {"exact_match": False}},
                        {"focus_observation": {"user": 1}}):
            with self.subTest(invalid=invalid):
                self.clock.now = 0
                cycle, _ = self.awaiting(invalid_view=invalid)
                self.assert_not_connected_ready(cycle)
                cycle.regenerate_after_success.assert_not_called()

    def test_route_up_without_vpn_grant_is_not_ready(self):
        cycle, _ = self.awaiting(grant=False)
        self.assert_not_connected_ready(cycle)

    def test_popup_on_route_read_boundary_gets_fresh_ui_and_route_before_cleanup(self):
        cycle, device = self.cycle(late_popup=True)
        cycle.run()
        close = next(i for i, t in enumerate(device.trace) if t[0] == "popup_closed")
        cleanup = next(i for i, t in enumerate(device.trace) if t[0] == "clear")
        self.assertLess(close, cleanup)
        self.assertTrue(any(t[0] == "observe" and t[2] == "connected"
                            for t in device.trace[close + 1:cleanup]))
        self.assertTrue(any(t[0] == "route" and t[2] == UP for t in device.trace[close + 1:cleanup]))
        self.assertGreaterEqual(device.trace[cleanup][1] - device.trace[close][1], 5)

    def test_popup_during_quiet_period_resets_quiet_before_success(self):
        cycle, device = self.cycle(popup_at=3)
        cycle.run()
        closed = next(t[1] for t in device.trace if t[0] == "popup_closed")
        cleanup = next(t[1] for t in device.trace if t[0] == "clear")
        self.assertGreaterEqual(cleanup - closed, 5)
        self.assertTrue(device.popup_injected)
        cycle.regenerate_after_success.assert_called_once()

    def test_unreadable_full_observation_at_quiet_boundary_resets_quiet(self):
        cycle, device = self.awaiting(unreadable_at=5)
        self.assertIs(cycle.await_connected_ready(), True)
        failed_read = next(t[1] for t in device.trace if t[0] == "unreadable")
        self.assertGreaterEqual(self.clock.now - failed_read, 5)
        self.assertTrue(device.unreadable_seen)

    def test_vpn_prompt_that_appears_after_popup_close_uses_real_consent_handler(self):
        cycle, device = self.awaiting(grant=False, permission_after_popup=True)
        cycle.vpn_setup = True
        device.state = "startup_ad"
        self.assertIs(cycle.await_connected_ready(), True)
        events = [t[0] for t in device.trace]
        self.assertLess(events.index("popup_closed"), events.index("vpn_approved"))
        self.assertEqual(events.count("vpn_approved"), 1)
        self.assertTrue(device.grant)
        self.assertFalse(cycle.vpn_pending)
        approved = next(t[1] for t in device.trace if t[0] == "vpn_approved")
        self.assertGreaterEqual(self.clock.now - approved, 5)

    def test_full_run_handles_popup_before_consent_then_proves_route_and_regenerates(self):
        cycle, device = self.cycle(startup_ad=True, permission_after_popup=True, grant=False)
        cycle.regenerate_after_success.side_effect = lambda: device.trace.append(("gen", self.clock.now)) or False
        cycle.run()
        events = [t[0] for t in device.trace]
        self.assertEqual(sum(t[0] == "tap" and t[2] == "main" for t in device.trace), 1)
        self.assertEqual(events.count("popup_closed"), 1)
        self.assertEqual(events.count("vpn_approved"), 1)
        close, grant = events.index("popup_closed"), events.index("vpn_approved")
        cleanup, gen = events.index("clear"), events.index("gen")
        self.assertLess(close, grant)
        self.assertLess(grant, cleanup)
        self.assertLess(cleanup, gen)
        self.assertTrue(any(t[0] == "route" and t[2] == UP for t in device.trace[grant + 1:cleanup]))
        self.assertGreaterEqual(device.trace[cleanup][1] - device.trace[grant][1], 5)
        self.assertEqual(device.clear_count, 1)
        cycle.regenerate_after_success.assert_called_once()
        self.assertIn("QA cycle completed successfully", device.logs)

    def test_route_lost_during_quiet_period_never_authorizes_success(self):
        cycle, _ = self.awaiting(receipt=lambda now: UP if now < 3 else DOWN)
        self.assert_not_connected_ready(cycle)

    def test_route_lost_during_final_ui_read_is_not_accepted_from_old_receipt(self):
        cycle, device = self.awaiting()
        inspect = device.inspect_window

        def lose_route_after_read(**options):
            view = inspect(**options)
            positives = sum(t[0] == "route" and t[2] == UP for t in device.trace)
            if positives >= 2:
                device.receipt = DOWN
            return view

        device.inspect_window = lose_route_after_read
        self.assert_not_connected_ready(cycle)

    def test_quiet_starts_when_route_exists_not_when_grant_was_seen(self):
        cycle, _ = self.awaiting(receipt=lambda now: DOWN if now < 4 else UP)
        self.assertIs(cycle.await_connected_ready(), True)
        self.assertGreaterEqual(self.clock.now, 9)
        self.assertLess(self.clock.now, 15)

    def test_readiness_does_not_renew_shared_attempt_deadline(self):
        cycle, _ = self.awaiting(receipt=lambda now: DOWN if now < 6 else UP)
        cycle._attempt_deadline = 7
        self.assert_not_connected_ready(cycle)
        self.assertLessEqual(self.clock.now, 7)

    def test_initial_render_owes_only_remaining_time_and_cannot_extend_deadline(self):
        cycle, device = self.awaiting()
        cycle.connect_at = -2
        with patch.object(self.m, "CONNECT_RENDER_SECONDS", 6):
            self.assertIs(cycle.await_connected_ready(), True)
        first_read = next(t[1] for t in device.trace if t[0] == "observe")
        self.assertEqual(first_read, 4)
        self.assertGreaterEqual(self.clock.now, 9)
        self.clock.now = 0
        cycle, device = self.awaiting()
        cycle.connect_at, cycle._attempt_deadline = 0, 3
        with patch.object(self.m, "CONNECT_RENDER_SECONDS", 6):
            self.assert_not_connected_ready(cycle)
        self.assertEqual(self.clock.now, 3)
        self.assertFalse(any(t[0] in {"observe", "tap", "route"} for t in device.trace))

    def test_handled_readiness_failure_keeps_normal_cleanup_but_never_gen(self):
        cycle, device = self.cycle()
        cycle.await_connected_ready = Mock(side_effect=RuntimeError("fixture readiness failure"))
        with self.assertRaisesRegex(RuntimeError, "fixture readiness failure"):
            cycle.run()
        self.assertEqual(device.clear_count, 1)
        cycle.regenerate_after_success.assert_not_called()

    def test_assigned_crash_close_to_home_fails_before_any_relaunch_or_input(self):
        # A3s actual SDK read of the crash UI outlasts the Connect cooldown.
        cycle, device = self.cycle(crash_after_connect=True, observation_seconds=3)
        with self.assertRaisesRegex(RuntimeError, "assigned app crashed"):
            cycle.run()
        close = next(i for i, t in enumerate(device.trace) if t[0] == "crash_closed")
        self.assertFalse(any(t[0] in {"open", "tap", "route"} for t in device.trace[close + 1:]))
        self.assertEqual(device.open_count, 1)
        self.assertEqual(device.clear_count, 1)
        self.assertTrue(cycle.target_crash)
        cycle.regenerate_after_success.assert_not_called()

    def test_deadline_license_and_unresolved_consent_preserve_data(self):
        for reason in ("deadline", "license", "consent"):
            with self.subTest(reason=reason):
                self.clock.now = 0
                options = ({"startup_ad": True, "permission_after_popup": True,
                            "grant": False, "requester_valid": False} if reason == "consent" else {})
                cycle, device = self.cycle(**options)
                if reason == "deadline":
                    cycle.await_connected_ready = Mock(side_effect=self.m.AttemptExpired())
                    expected = self.m.AttemptExpired
                elif reason == "license":
                    cycle.await_connected_ready = Mock(side_effect=self.m.PlayLicenseRequired())
                    expected = self.m.PlayLicenseRequired
                else:
                    expected = RuntimeError
                with self.assertRaises(expected):
                    cycle.run()
                self.assertEqual(device.clear_count, 0)
                if reason == "consent":
                    self.assertTrue(cycle.vpn_pending)
                    self.assertFalse(any(t[0] == "vpn_approved" for t in device.trace))
                cycle.regenerate_after_success.assert_not_called()

    def test_slow_sdk_observation_cannot_cleanup_or_gen_after_global_expiry(self):
        cycle, device = self.cycle(observation_seconds=301)
        with self.assertRaises(self.m.AttemptExpired):
            cycle.run()
        self.assertEqual(self.clock.now, 300)
        self.assertEqual(device.clear_count, 0)
        self.assertEqual(sum(t[0] == "close" for t in device.trace), 1)
        cycle.regenerate_after_success.assert_not_called()

    def test_main_keeps_three_hundred_second_contract_and_restores_alarm(self):
        self.assertEqual(self.m.ATTEMPT_TIMEOUT_SECONDS, 300)
        self.assertEqual([self.m.RUN_SETTINGS[k] for k in ("timeout", "interval", "repeat_count")], [0, 0, 0])
        device = Mock()
        device.app_package.return_value = PACKAGE
        cycle = Mock()
        cycle.run.side_effect = lambda: wall_time.sleep(2)
        previous = signal.getsignal(signal.SIGALRM)
        # Test the OS interrupt instead of merely raising a mocked exception.
        with patch.object(self.m, "time", wall_time), \
                patch.object(self.m, "ATTEMPT_TIMEOUT_SECONDS", 0.045), \
                patch.object(self.m, "Device", return_value=device), \
                patch.object(self.m, "Cycle", return_value=cycle), \
                patch.object(self.m, "configure_resources"):
            started = wall_time.monotonic()
            with self.assertRaises(SystemExit) as error:
                self.m.main()
            self.assertEqual(error.exception.code, 75)
            self.assertLess(wall_time.monotonic() - started, 1)
        self.assertEqual(signal.getsignal(signal.SIGALRM), previous)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)
        cycle.cleanup.assert_not_called()
        cycle.regenerate_after_success.assert_not_called()

    def test_manual_expiry_winning_before_alarm_cannot_interrupt_slow_deadline_log(self):
        device = Mock()
        pending_at_log, completed_logs = [], []
        previous = signal.getsignal(signal.SIGALRM)

        def expire_before_alarm(_device):
            signal.setitimer(signal.ITIMER_REAL, 0.04)
            raise self.m.AttemptExpired()

        def slow_log(message):
            pending_at_log.append(signal.getitimer(signal.ITIMER_REAL))
            # With the old main(), the competing real signal interrupts this
            # handler and escapes its already-entered AttemptExpired except.
            wall_time.sleep(0.10)
            completed_logs.append(message)

        device.log.side_effect = slow_log
        try:
            with patch.object(self.m, "time", wall_time), \
                    patch.object(self.m, "Device", return_value=device), \
                    patch.object(self.m, "run_attempt", side_effect=expire_before_alarm):
                with self.assertRaises(SystemExit) as error:
                    self.m.main()
            self.assertEqual(error.exception.code, 75)
            self.assertEqual(signal.getsignal(signal.SIGALRM), previous)
            self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
        self.assertEqual(pending_at_log, [(0.0, 0.0)])
        self.assertEqual(len(completed_logs), 1)
        self.assertEqual([call[0] for call in device.method_calls], ["log"])

    def test_manual_readiness_guard_disarms_real_timer_before_raising(self):
        cycle, device = self.awaiting()
        cycle._attempt_deadline = -1
        received, at_raise = [], None
        previous = signal.signal(signal.SIGALRM, lambda signum, frame: received.append(signum))
        try:
            signal.setitimer(signal.ITIMER_REAL, 1)
            try:
                cycle.await_connected_ready()
            except self.m.AttemptExpired:
                at_raise = signal.getitimer(signal.ITIMER_REAL)
            else:
                self.fail("expired monotonic guard did not raise")
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
        self.assertEqual(at_raise, (0.0, 0.0))
        self.assertEqual(received, [])
        self.assertEqual(device.trace, [])
        cycle.regenerate_after_success.assert_not_called()

    def test_real_signal_handler_disarms_repeating_timer_before_raising(self):
        delivered, at_raise = [], None

        def handler(signum, frame):
            delivered.append(signum)
            self.m.expire_attempt(signum, frame)

        previous = signal.signal(signal.SIGALRM, handler)
        try:
            # A one-shot timer is zeroed by the kernel on delivery. A repeating
            # timer distinguishes the handler's own cancellation from that.
            signal.setitimer(signal.ITIMER_REAL, 0.02, 0.02)
            try:
                wall_time.sleep(0.15)
            except self.m.AttemptExpired:
                at_raise = signal.getitimer(signal.ITIMER_REAL)
            else:
                self.fail("real SIGALRM did not raise AttemptExpired")
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
        self.assertEqual(delivered, [signal.SIGALRM])
        self.assertEqual(at_raise, (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
