"""Offline tests for single-device APK recovery, including lost install replies."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / "addons" / "apk-recovery" / "device.py"
SPEC = importlib.util.spec_from_file_location("apk_recovery_device", SOURCE)
device = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(device)

PACKAGE = "org.example.current"
OLD = "org.example.previous"
APK = "/data/app/org.example.current/base.apk"
DIGEST = "a" * 64


class Guest:
    def __init__(self):
        self.files = {"org.example.unrelated": "/data/app/other/base.apk"}
        self.digest = DIGEST
        self.events = []
        self.busy = False
        self.unsafe = False
        self.outcome = "success"
        self.waits = []
        self.on_wait = None
        self.installer = device.INSTALLER

    def guard(self):
        self.events.append("guard")
        if self.unsafe:
            raise RuntimeError("guard failed")

    def packages(self):
        self.events.append("packages")
        return dict(self.files)

    def hash(self, path):
        self.events.append("hash")
        if path != APK or self.files.get(PACKAGE) != APK:
            raise AssertionError("unexpected APK path")
        if self.digest is None:
            raise RuntimeError("unreadable APK")
        return self.digest

    def active(self):
        self.events.append("active")
        return self.busy

    def verify_installer(self, package):
        self.events.append("installer")
        if package != PACKAGE:
            raise AssertionError("unexpected package")
        if self.installer != device.INSTALLER:
            raise RuntimeError("installer_mismatch")

    def install(self):
        self.events.append("install")
        if self.events.count("install") > 1:
            raise AssertionError("duplicate install")
        if self.outcome == "rejected":
            raise RuntimeError("install failed")
        if self.outcome == "timeout":
            raise TimeoutError("no response")
        if self.outcome != "missing":
            self.files[PACKAGE] = APK
        if self.outcome == "lost_reply":
            raise TimeoutError("committed, response lost")
        if self.outcome == "guard_changed":
            self.unsafe = True

    def sleep(self, seconds):
        self.waits.append(seconds)
        if len(self.waits) > 100:
            raise AssertionError("unbounded wait")
        if self.on_wait:
            self.on_wait()


class TestDeviceRecovery(unittest.TestCase):
    def attempt(self, guest, mode="fresh", old=None):
        request = {"mode": mode, "package": PACKAGE, "old_package": old, "sha256": DIGEST}
        return device.recover(guest, request, sleep=guest.sleep)

    def test_fresh_guarded_install_and_post_install_digest(self):
        guest = Guest()
        self.assertEqual(self.attempt(guest), "installed")
        index = guest.events.index("install")
        self.assertIn("guard", guest.events[:index])
        self.assertIn("packages", guest.events[:index])
        self.assertIn("guard", guest.events[index + 1:])
        self.assertIn("hash", guest.events[index + 1:])
        self.assertIn("installer", guest.events[index + 1:])

    def test_guard_rejects_before_or_after_install(self):
        for unsafe in (True, False):
            with self.subTest(unsafe_before=unsafe):
                guest = Guest()
                guest.unsafe = unsafe
                guest.outcome = "guard_changed"
                with self.assertRaises(RuntimeError):
                    self.attempt(guest)
                self.assertEqual(guest.events.count("install"), 0 if unsafe else 1)

    def test_exact_existing_apk_is_idempotent(self):
        for mode in ("fresh", "pending", "timeout", "verify"):
            with self.subTest(mode=mode):
                guest = Guest()
                guest.files[PACKAGE] = APK
                self.assertEqual(self.attempt(guest, mode, OLD), "already_installed")
                self.assertIn("hash", guest.events)
                self.assertIn("installer", guest.events)
                self.assertNotIn("install", guest.events)

    def test_verify_never_installs_a_missing_package(self):
        guest = Guest()
        with self.assertRaises(RuntimeError):
            self.attempt(guest, "verify")
        self.assertNotIn("install", guest.events)

    def test_old_package_even_if_retained_blocks_install(self):
        for path in ("/data/app/previous/base.apk", None):
            with self.subTest(path=path):
                guest = Guest()
                guest.files[OLD] = path
                with self.assertRaises(RuntimeError):
                    self.attempt(guest, "pending", OLD)
                self.assertNotIn("install", guest.events)

    def test_pending_with_old_package_absent_installs_only_once(self):
        guest = Guest()
        self.assertEqual(self.attempt(guest, "pending", OLD), "installed")
        self.assertEqual(self.attempt(guest, "verify", OLD), "already_installed")
        self.assertEqual(guest.events.count("install"), 1)

    def test_retained_target_or_wrong_or_unreadable_digest_blocks_install(self):
        for path, digest in ((None, DIGEST), (APK, "b" * 64), (APK, None)):
            with self.subTest(path=path, digest=digest):
                guest = Guest()
                guest.files[PACKAGE] = path
                guest.digest = digest
                with self.assertRaises(RuntimeError):
                    self.attempt(guest, "timeout")
                self.assertNotIn("install", guest.events)

    def test_busy_session_defers_after_bounded_wait(self):
        guest = Guest()
        guest.busy = True
        with self.assertRaises(RuntimeError):
            self.attempt(guest, "timeout")
        self.assertTrue(guest.waits)
        self.assertNotIn("install", guest.events)

    def test_prior_session_commits_during_wait(self):
        guest = Guest()
        guest.busy = True

        def finish():
            guest.busy = False
            guest.files[PACKAGE] = APK

        guest.on_wait = finish
        self.assertEqual(self.attempt(guest, "timeout"), "already_installed")
        self.assertIn("hash", guest.events)
        self.assertNotIn("install", guest.events)

    def test_timeout_mode_can_install_once_after_confirmed_absence(self):
        guest = Guest()
        self.assertEqual(self.attempt(guest, "timeout"), "installed")
        before = guest.events[:guest.events.index("install")]
        self.assertIn("active", before)
        self.assertIn("packages", before)

    def test_lost_reply_is_resolved_by_digest_without_resending(self):
        guest = Guest()
        guest.outcome = "lost_reply"
        self.assertIn(self.attempt(guest), ("installed", "already_installed"))
        self.assertEqual(guest.events.count("install"), 1)
        self.assertIn("hash", guest.events[guest.events.index("install") + 1:])
        self.assertIn("installer", guest.events[guest.events.index("install") + 1:])

    def test_existing_bytes_with_wrong_installer_are_not_accepted_or_reinstalled(self):
        for mode in ("fresh", "pending", "timeout", "verify"):
            for installer in (None, "null", "com.android.shell", "org.example.other"):
                with self.subTest(mode=mode, installer=installer):
                    guest = Guest()
                    guest.files[PACKAGE] = APK
                    guest.installer = installer
                    with self.assertRaisesRegex(RuntimeError, "installer_mismatch"):
                        self.attempt(guest, mode)
                    self.assertNotIn("install", guest.events)

    def test_completed_install_with_wrong_installer_is_not_success(self):
        for outcome in ("success", "lost_reply"):
            with self.subTest(outcome=outcome):
                guest = Guest()
                guest.installer = "com.android.shell"
                guest.outcome = outcome
                with self.assertRaisesRegex(RuntimeError, "installer_mismatch"):
                    self.attempt(guest)
                self.assertEqual(guest.events.count("install"), 1)

    def test_timed_out_install_that_commits_later_must_have_expected_installer(self):
        for installer in (device.INSTALLER, "com.android.shell"):
            with self.subTest(installer=installer):
                guest = Guest()
                guest.outcome = "timeout"
                guest.installer = installer
                guest.on_wait = lambda: guest.files.update({PACKAGE: APK})
                if installer == device.INSTALLER:
                    self.assertEqual(self.attempt(guest), "installed")
                else:
                    with self.assertRaisesRegex(RuntimeError, "installer_mismatch"):
                        self.attempt(guest)
                self.assertEqual(guest.events.count("install"), 1)

    def test_failed_or_unverified_install_is_never_repeated(self):
        for outcome, digest in (("timeout", DIGEST), ("rejected", DIGEST),
                                ("missing", DIGEST), ("success", "b" * 64),
                                ("lost_reply", "b" * 64)):
            with self.subTest(outcome=outcome, digest=digest):
                guest = Guest()
                guest.outcome = outcome
                guest.digest = digest
                with self.assertRaises(RuntimeError):
                    self.attempt(guest)
                self.assertEqual(guest.events.count("install"), 1)


class TestInstallerReadback(unittest.TestCase):
    def test_exact_package_record_is_required(self):
        guest = object.__new__(device.Guest)
        wanted = "package:" + PACKAGE + " installer=" + device.INSTALLER
        unrelated = "package:" + PACKAGE + ".debug installer=com.android.shell"
        for listing in (wanted, unrelated + "\n" + wanted, wanted.replace(" ", "\t")):
            with self.subTest(listing=listing):
                guest.android = Mock(return_value=listing)
                guest.verify_installer(PACKAGE)
                guest.android.assert_called_once_with("pm", "list", "packages", "-i",
                                                      "--user", "0", PACKAGE)

    def test_missing_duplicate_wrong_and_malformed_installer_records_fail(self):
        guest = object.__new__(device.Guest)
        wanted = "package:" + PACKAGE + " installer=" + device.INSTALLER
        for listing in ("", wanted + "\n" + wanted,
                        wanted.replace(PACKAGE + " ", PACKAGE + ".debug "),
                        wanted.replace(device.INSTALLER, "null"),
                        wanted.replace(device.INSTALLER, "com.android.shell"),
                        "package:" + PACKAGE, wanted + " extra", "unreadable"):
            with self.subTest(listing=listing):
                guest.android = Mock(return_value=listing)
                with self.assertRaisesRegex(RuntimeError, "installer_mismatch"):
                    guest.verify_installer(PACKAGE)

    def test_read_error_propagates(self):
        guest = object.__new__(device.Guest)
        guest.android = Mock(side_effect=RuntimeError("android_command_failed"))
        with self.assertRaisesRegex(RuntimeError, "android_command_failed"):
            guest.verify_installer(PACKAGE)

if __name__ == "__main__":
    unittest.main()
