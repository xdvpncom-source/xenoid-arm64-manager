"""Bounded recovery uses verified native X controls or a focus-guarded Back key."""
import copy
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

import test_assigned_vpn_continue as support

m = support.m
PACKAGE = "org.example.vpn"
MAIN = PACKAGE + "/org.example.MainActivity"
AD = PACKAGE + "/com.google.android.gms.ads.AdActivity"
STORE = "com.android.vending/com.google.android.finsky.activities.MainActivity"


def window(component=AD, token="a123"):
    package = component.partition("/")[0]
    root = dict(display_id=0, window_id=4, window_layer=0, window_type="TYPE_APPLICATION",
                window_active=True, window_focused=True, window_bounds=[0, 0, 1080, 2400],
                root_package=package, root_node_present_in_XML=True)
    proof = dict(schema="xenoid.wm-focus-observation/v1", exact_match=True, geometry_match=True,
                 basis="independent_wm_focus_pair", token=token, user=0, display_id=0,
                 package=package, component=component, geometry=[1080, 2400, 0],
                 elapsed_seconds=.1, hierarchy_state="available",
                 active_application_windows=1, application_windows=1)
    return dict(package=package, component=component, display_id=0, stable=True, truncated=False,
                windows=[root], focus_observation=proof, controls=[], navigation_controls=[])


def node(w, cls, box, *, text="", description="", clickable=False, index=0):
    root = w["windows"][0]
    return dict({k: v for k, v in root.items() if not k.startswith("root_")},
                class_name=cls, bounds=box, package=w["package"], text=text,
                content_desc=description, clickable=clickable, enabled=True,
                resource_id="", index=index)


def multiple_close_window():
    w = window()
    w["controls"] = [
        node(w, "android.widget.ImageButton", [990, 5, 1060, 75],
             description="Interstitial close button", clickable=True, index=8),
        node(w, "android.widget.TextView", [450, 2150, 630, 2210], text="Close"),
        node(w, "android.widget.Button", [100, 1900, 980, 2050], text="Install", clickable=True),
    ]
    return w


class Device(support.Device):
    def __init__(self, clock):
        super().__init__(clock)
        self.adb_calls = []
        self.reply = "KEY_SENT\n"
        self.adb_error = None
        self.opens = 0

    def adb(self, args, timeout=None):
        self.adb_calls.append((args, timeout))
        if self.adb_error:
            raise self.adb_error
        return self.reply

    def app_open(self):
        self.opens += 1


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.clock = support.Clock()
        self.enterContext(support.patch.object(m, "time", self.clock))
        self.device = Device(self.clock)
        self.cycle = object.__new__(m.Cycle)
        for key, value in dict(device=self.device, package=PACKAGE, main=MAIN, user="current",
                               vpn_setup=True, last_action=float("-inf"),
                               missing_ad_back_sent=set(), back_sent={},
                               hint=None, last_screen=None).items():
            setattr(self.cycle, key, value)
        self.checks = []
        self.cycle.verify_action_identity = lambda *a: self.checks.append(a)
        self.cycle.has_focus = lambda *a, **k: True
        self.fresh = window()
        self.cycle.observe = lambda: copy.deepcopy(self.fresh)

    def test_multiple_close_labels_select_only_the_verified_native_x(self):
        w = multiple_close_window()
        marker = self.cycle.close_marker(w)
        self.assertIsNotNone(marker)
        self.assertEqual(marker[2], (990, 5, 1060, 75))
        self.assertEqual(marker[3], ("interstitial close button",))
        self.assertEqual(self.cycle.native_close(w, marker)[1], (1025, 40))

    def test_two_distinct_verified_native_x_buttons_are_ambiguous(self):
        w = multiple_close_window()
        w["controls"].append(node(w, "android.widget.ImageButton", [20, 5, 90, 75],
                                  description="Interstitial close button", clickable=True))
        self.assertIsNone(self.cycle.close_marker(w))

    def test_lower_close_caption_does_not_hide_overlapping_install_control(self):
        w = multiple_close_window()
        w["controls"].append(node(w, "android.widget.Button", [970, 0, 1080, 100],
                                  text="Install", clickable=True))
        self.assertIsNone(self.cycle.close_marker(w))

    def test_higher_window_still_blocks_native_x_selection(self):
        w = multiple_close_window()
        top = dict(w["windows"][0], window_id=5, window_layer=9, window_type="TYPE_SYSTEM",
                   root_package="android", window_bounds=[970, 0, 1080, 100])
        w["windows"].append(top)
        self.assertIsNone(self.cycle.close_marker(w))

    def test_countdown_or_disabled_x_never_becomes_a_native_close(self):
        for field, value in (("enabled", False), ("content_desc", "Close in 5")):
            w = multiple_close_window(); w["controls"][0][field] = value
            marker = self.cycle.close_marker(w)
            self.assertTrue(marker is None or marker[2] != (990, 5, 1060, 75))

    def test_stalled_complete_ad_hierarchy_uses_one_guarded_back_after_grace(self):
        w = window(); self.fresh = w
        self.assertFalse(self.cycle.recover_stalled_ad(w, 200))
        self.clock.now = m.AD_STALL_SECONDS - .01
        self.assertFalse(self.cycle.recover_stalled_ad(w, 200))
        self.assertFalse(self.device.adb_calls)
        self.clock.now = m.AD_STALL_SECONDS
        self.assertTrue(self.cycle.recover_stalled_ad(w, 200))
        self.assertEqual(len(self.device.adb_calls), 1)
        self.assertEqual(self.checks[0][0], "stalled-ad-back")
        self.assertFalse(self.device.taps)
        self.clock.now += 3
        self.cycle.recover_stalled_ad(w, 200)
        self.assertEqual(len(self.device.adb_calls), 1)
        self.clock.now += m.RECOVERY_SETTLE_SECONDS
        with self.assertRaisesRegex(RuntimeError, "remained after bounded"):
            self.cycle.recover_stalled_ad(w, 200)
        self.assertEqual(len(self.device.adb_calls), 1)

    def test_changed_ad_discards_old_recovery_target(self):
        w = window(); self.cycle.recover_stalled_ad(w, 200)
        self.clock.now = m.AD_STALL_SECONDS
        self.fresh = window(token="b456")
        self.cycle.recover_stalled_ad(w, 200)
        self.assertFalse(self.device.adb_calls)

    def test_ad_identity_failure_prevents_recovery_input(self):
        w = window(); self.cycle.recover_stalled_ad(w, 200)
        self.clock.now = m.AD_STALL_SECONDS
        self.cycle.verify_action_identity = lambda *a: (_ for _ in ()).throw(RuntimeError("changed"))
        with self.assertRaisesRegex(RuntimeError, "changed"):
            self.cycle.recover_stalled_ad(w, 200)
        self.assertFalse(self.device.adb_calls)

    def test_unconfirmed_ad_key_is_consumed_and_never_replayed(self):
        w = window(); self.fresh = w
        self.cycle.recover_stalled_ad(w, 200); self.clock.now = m.AD_STALL_SECONDS
        self.device.adb_error = TimeoutError("reply lost")
        with self.assertRaisesRegex(RuntimeError, "not confirmed"):
            self.cycle.recover_stalled_ad(w, 200)
        self.device.adb_error = None
        self.clock.now += 1
        self.cycle.recover_stalled_ad(w, 200)
        self.assertEqual(len(self.device.adb_calls), 1)

    def test_prior_unreadable_navigation_is_not_replayed_as_stall_recovery(self):
        w = window(); self.cycle.recover_stalled_ad(w, 200)
        self.clock.now = m.AD_STALL_SECONDS
        self.cycle.missing_ad_back_sent.add("a123")
        with self.assertRaisesRegex(RuntimeError, "limit reached"):
            self.cycle.recover_stalled_ad(w, 200)
        self.assertFalse(self.device.adb_calls)

    def test_store_needs_stable_focus_then_sends_only_one_back(self):
        w = window(STORE); self.fresh = w
        self.cycle.recover_store(w, 200)
        self.clock.now = 2; self.cycle.recover_store(w, 200)
        self.assertFalse(self.device.adb_calls)
        self.clock.now = m.STORE_GRACE_SECONDS; self.cycle.recover_store(w, 200)
        self.assertEqual(len(self.device.adb_calls), 1)
        self.assertEqual(self.cycle.store_return_pending, "a123")
        self.clock.now += 1; self.cycle.recover_store(w, 200)
        self.assertEqual(len(self.device.adb_calls), 1)
        self.clock.now += m.RECOVERY_SETTLE_SECONDS
        with self.assertRaisesRegex(RuntimeError, "Play Store remained"):
            self.cycle.recover_store(w, 200)

    def test_store_changed_focus_does_not_receive_a_key(self):
        w = window(STORE); self.cycle.recover_store(w, 200)
        self.clock.now = 4; self.fresh = window(MAIN, "b456")
        self.cycle.recover_store(w, 200)
        self.assertFalse(self.device.adb_calls)

    def test_store_unknown_reply_is_consumed_without_repeating_the_key(self):
        w = window(STORE); self.fresh = w
        self.cycle.recover_store(w, 200); self.clock.now = 4
        self.device.adb_error = TimeoutError("reply lost")
        with self.assertRaisesRegex(RuntimeError, "not confirmed"):
            self.cycle.recover_store(w, 200)
        self.device.adb_error = None; self.clock.now += 1
        self.cycle.recover_store(w, 200)
        self.assertEqual(len(self.device.adb_calls), 1)

    def test_store_guard_skip_does_not_authorize_a_launcher_reopen(self):
        w = window(STORE); self.fresh = w
        self.cycle.recover_store(w, 200); self.clock.now = 4
        self.device.reply = "KEY_SKIPPED"
        self.cycle.recover_store(w, 200)
        self.assertIsNone(self.cycle.store_return_pending)
        self.assertFalse(self.cycle.recover_store_return(window(m.LAUNCHER), 200))
        self.assertFalse(self.device.opens)

    def test_distinct_store_redirects_are_bounded(self):
        for token in ("a123", "b456"):
            w = window(STORE, token); self.fresh = w
            self.cycle.recover_store(w, 200); self.clock.now += 4
            self.cycle.recover_store(w, 200); self.clock.now += 4
        w = window(STORE, "c789"); self.fresh = w
        self.cycle.recover_store(w, 200); self.clock.now += 4
        with self.assertRaisesRegex(RuntimeError, "limit reached"):
            self.cycle.recover_store(w, 200)
        self.assertEqual(len(self.device.adb_calls), 2)

    def test_store_rejects_foreign_user_display_and_unverified_startup(self):
        for field, value in (("user", 10), ("display_id", 1), ("basis", "legacy"), ("elapsed_seconds", 61)):
            w = window(STORE); w["focus_observation"][field] = value
            self.assertIsNone(self.cycle.store_focus_key(w))
        self.cycle.vpn_setup = False
        self.assertIsNone(self.cycle.store_focus_key(window(STORE)))

    def test_store_reopen_is_bound_to_verified_launcher_and_once_per_run(self):
        self.cycle.store_return_pending = "a123"
        w = window(m.LAUNCHER, "b456"); self.fresh = w
        self.assertTrue(self.cycle.recover_store_return(w, 200))
        self.assertEqual(self.device.opens, 1)
        self.assertIsNone(self.cycle.store_return_pending)
        self.cycle.store_return_pending = "c789"
        with self.assertRaisesRegex(RuntimeError, "limit reached"):
            self.cycle.recover_store_return(w, 200)
        self.assertEqual(self.device.opens, 1)

    def test_no_reopen_if_launcher_changes_or_deadline_is_short(self):
        self.cycle.store_return_pending = "a123"
        w = window(m.LAUNCHER, "b456"); self.fresh = window(MAIN, "c789")
        self.cycle.recover_store_return(w, 200)
        self.assertEqual(self.device.opens, 0)
        self.fresh = w; self.clock.now = 195
        self.cycle.recover_store_return(w, 200)
        self.assertEqual(self.device.opens, 0)

    def test_guard_checks_current_user_and_window_inside_android_command(self):
        self.cycle.guarded_recovery_back(("a123", (1080, 2400, 0), AD, 0, 0))
        args, timeout = self.device.adb_calls[-1]
        self.assertEqual(timeout, 8)
        command = shlex.split(args[1])
        self.assertEqual(command[:6], ["timeout", "-s", "KILL", "5", "sh", "-c"])
        body, name, expected = command[6:]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = {
                "am": '#!/bin/sh\nprintf "%s\\n" "$TEST_USER"\n',
                "dumpsys": '#!/bin/sh\nprintf "%s\\n" "$TEST_FOCUS"\n',
                "input": '#!/bin/sh\nprintf "%s\\n" "$*" >> "$TEST_KEYS"\n',
            }
            for filename, text in scripts.items():
                p = root / filename; p.write_text(text); p.chmod(0o700)
            log = root / "keys"
            env = dict(os.environ, PATH=str(root)+os.pathsep+os.environ.get("PATH", ""), TEST_KEYS=str(log))
            for user, focus, wanted in (("0", "mCurrentFocus="+expected, "KEY_SENT"),
                                        ("10", "mCurrentFocus="+expected, "KEY_SKIPPED"),
                                        ("0", "mCurrentFocus=Window{ffff u0 "+AD+"}", "KEY_SKIPPED")):
                log.unlink(missing_ok=True)
                env.update(TEST_USER=user, TEST_FOCUS=focus)
                result = subprocess.run(["/bin/sh", "-c", body, name, expected], env=env,
                                        capture_output=True, text=True, timeout=5, check=True)
                self.assertEqual(result.stdout.strip(), wanted)
                self.assertEqual(log.read_text().strip() if log.exists() else None,
                                 "keyevent 4" if wanted == "KEY_SENT" else None)

    def test_guard_rejects_non_recovery_windows_and_shell_metacharacters(self):
        for component in (MAIN, AD + "; id", "org.other/org.other.Main"):
            with self.assertRaisesRegex(RuntimeError, "Invalid recovery foreground"):
                self.cycle.guarded_recovery_back(("a123", (1080, 2400, 0), component, 0, 0))
        self.assertFalse(self.device.adb_calls)


if __name__ == "__main__":
    unittest.main()
