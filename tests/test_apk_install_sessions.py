"""Offline tests for canceling only a proved stale native APK install session."""
import copy
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / "addons/apk-installer-consistency/sessions.py"
DIGEST = "a" * 64
PACKAGE = "org.example.vpn"
SIZE = 81234
SESSION = "334167843"
STAGE = "/data/app/vmdl" + SESSION + ".tmp/base.apk"
NOW = 1798284484773
EXPECTED = {"sha256": DIGEST, "size": SIZE, "package": PACKAGE}


class RemoteError(Exception):
    pass


class Cancelled(RemoteError):
    pass


def load():
    spec = importlib.util.spec_from_file_location("apk_sessions_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"remote": SimpleNamespace(RemoteError=RemoteError, Cancelled=Cancelled)}):
        spec.loader.exec_module(module)
    return module


def record(session=SESSION, **updates):
    fields = {
        "userId": "0", "mOriginalInstallerUid": "0",
        "mOriginalInstallerPackageName": "com.android.vending",
        "installerPackageName": "com.android.vending", "mInstallerUid": "0",
        "createdMillis": str(NOW - 900000), "updatedMillis": str(NOW - 800000),
        "stageDir": "/data/app/vmdl" + session + ".tmp",
        "appPackageName": "null", "isMultiPackage": "false", "isStaged": "false",
        "mDestroyed": "false", "mStageDirInUse": "true", "mProgress": "0.9",
        "mCommitted": "true", "mParentSessionId": "-1", "mChildSessionIds": "[]",
    }
    fields.update(updates)
    return "  Active Session " + session + ":\n    " + " ".join(
        str(key) + "=" + str(value) for key, value in fields.items()) + "\n"


def listing(*records):
    return "Active install sessions:\n" + "".join(records) + (
        "Finalized install sessions:\nHistorical install sessions:\n")


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class Android:
    def __init__(self):
        self.initial = listing(record())
        self.second = None
        self.released = listing()
        self.after_abandon = []
        self.after_stability = []
        self.now = str(NOW)
        self.path = STAGE
        self.info = "regular file|" + str(SIZE)
        self.digest = DIGEST
        self.calls = []
        self.reads = 0
        self.abandoned = 0
        self.abandon_error = False
        self.cancelled = False
        self.guard_calls = 0
        self.guard_failure = None
        self.first_verify_hook = None
        self.second_verify_hook = None

    def guard(self):
        self.guard_calls += 1
        if self.guard_failure == self.guard_calls:
            raise RemoteError("runtime changed")

    def __call__(self, *args, timeout=None):
        self.calls.append((args, timeout))
        if args == ("dumpsys", "package", "installs"):
            self.reads += 1
            if self.abandoned:
                if self.after_abandon:
                    return self.after_abandon.pop(0)
                return self.released
            if self.reads > 2 and self.after_stability:
                return self.after_stability.pop(0)
            return self.initial if self.reads == 1 or self.second is None else self.second
        if args == ("date", "+%s%3N"):
            return self.now
        if args == ("readlink", "-f", STAGE):
            return self.path
        if args == ("stat", "-c", "%F|%s", STAGE):
            return self.info
        if args == ("sha256sum", STAGE):
            output = self.digest + "  " + STAGE
            hook = self.first_verify_hook if self.reads == 1 else self.second_verify_hook
            if hook:
                hook()
            return output
        if args == ("pm", "install-abandon", SESSION):
            self.abandoned += 1
            if self.cancelled:
                raise Cancelled("cancelled")
            if self.abandon_error:
                raise RemoteError("lost reply")
            return "Success"
        raise AssertionError("Unexpected Android command " + repr(args))


class StaleSessions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load()

    def setUp(self):
        self.android = Android()
        self.clock = Clock()
        self.enterContext(patch.object(self.module, "time", self.clock))

    def run_recovery(self):
        return self.module.recover_stale_session(self.android, self.android.guard, copy.deepcopy(EXPECTED))

    def assert_no_mutation(self):
        self.assertEqual(self.android.abandoned, 0)
        self.assertFalse(any(args[:1] == ("rm",) or args[:2] == ("pm", "install")
                             for args, _ in self.android.calls))

    def test_exact_stale_session_is_abandoned_once_and_release_verified(self):
        self.assertTrue(self.run_recovery())
        self.assertEqual(self.android.abandoned, 1)
        self.assertGreaterEqual(self.clock.now, 5)
        self.assertEqual(sum(args == ("sha256sum", STAGE) for args, _ in self.android.calls), 2)

    def test_no_live_sessions_returns_false(self):
        for text in (listing(), listing(record(mDestroyed="true", mStageDirInUse="false"))):
            with self.subTest(text=text):
                self.android = Android()
                self.android.initial = text
                self.assertFalse(self.run_recovery())
                self.assert_no_mutation()

    def test_unrelated_or_multiple_sessions_are_not_abandoned(self):
        for change in (
            {"mOriginalInstallerPackageName": "org.other.store"},
            {"mOriginalInstallerUid": "1000"}, {"mInstallerUid": "1000"},
            {"userId": "10"}, {"isStaged": "true"}, {"isMultiPackage": "true"},
            {"stageDir": "/data/app/vmdl000.tmp"}, {"appPackageName": "org.other.app"},
            {"mCommitted": "false"}, {"mParentSessionId": "123"},
            {"mChildSessionIds": "[55]"},
        ):
            with self.subTest(change=change):
                self.android = Android()
                self.android.initial = listing(record(**change))
                with self.assertRaises(RemoteError):
                    self.run_recovery()
                self.assert_no_mutation()
        self.android = Android()
        self.android.initial = listing(record(), record("45"))
        with self.assertRaisesRegex(RemoteError, "Multiple"):
            self.run_recovery()
        self.assert_no_mutation()

    def test_recent_future_or_unrecognized_age_is_not_abandoned(self):
        for change in (
            {"createdMillis": str(NOW - 1000), "updatedMillis": str(NOW - 500)},
            {"updatedMillis": str(NOW - 500)},
            {"updatedMillis": str(NOW + 1)}, {"createdMillis": "NaN"},
            {"createdMillis": str(NOW - 100), "updatedMillis": str(NOW - 200)},
        ):
            with self.subTest(change=change):
                self.android = Android()
                self.android.initial = listing(record(**change))
                with self.assertRaises(RemoteError):
                    self.run_recovery()
                self.assert_no_mutation()

    def test_malformed_or_duplicate_records_are_not_abandoned(self):
        for text in (
            "Active install sessions:\ntruncated",
            listing(record()).replace("mDestroyed=false", ""),
            listing(record()).replace("isStaged=false", "isStaged=unknown"),
            listing(record(), record()),
            listing(record()).replace("mInstallerUid=0", "mInstallerUid=0 mInstallerUid=0"),
            listing(record()).replace("Active Session " + SESSION, "Active Session -4"),
            listing(record()).replace("Active install sessions:\n", "Active install sessions:\nunknown\n"),
        ):
            with self.subTest(text=text):
                self.android = Android()
                self.android.initial = text
                with self.assertRaises(RemoteError):
                    self.run_recovery()
                self.assert_no_mutation()

    def test_matching_hash_size_and_regular_path_are_required_on_both_samples(self):
        for field, value in (("path", "/other/file.apk"), ("info", "symbolic link|" + str(SIZE)),
                             ("info", "regular file|1"), ("digest", "b" * 64)):
            for second in (False, True):
                with self.subTest(field=field, second=second):
                    self.android = Android()
                    if second:
                        self.android.first_verify_hook = lambda f=field, v=value: setattr(self.android, f, v)
                    else:
                        setattr(self.android, field, value)
                    with self.assertRaises(RemoteError):
                        self.run_recovery()
                    self.assert_no_mutation()

    def test_changing_session_progress_or_identity_cannot_be_abandoned(self):
        for change in ({"mProgress": "0.99"}, {"updatedMillis": str(NOW - 700000)},
                       {"mOriginalInstallerPackageName": "org.other.store"}):
            with self.subTest(change=change):
                self.android = Android()
                self.android.second = listing(record(**change))
                with self.assertRaisesRegex(RemoteError, "changed"):
                    self.run_recovery()
                self.assert_no_mutation()

    def test_completion_during_stability_wait_needs_no_abandon(self):
        self.android.second = listing()
        self.assertTrue(self.run_recovery())
        self.assert_no_mutation()

    def test_lost_abandon_response_uses_readback_without_replay(self):
        self.android.abandon_error = True
        self.assertTrue(self.run_recovery())
        self.assertEqual(self.android.abandoned, 1)

    def test_operator_cancellation_is_propagated_without_more_reads(self):
        self.android.cancelled = True
        with self.assertRaises(Cancelled):
            self.run_recovery()
        self.assertEqual(self.android.abandoned, 1)
        self.assertEqual(self.android.reads, 2)

    def test_destroyed_session_must_release_stage_directory(self):
        self.android.after_abandon = [listing(record(mDestroyed="true", mStageDirInUse="true")),
                                      listing(record(mDestroyed="true", mStageDirInUse="false"))]
        self.assertTrue(self.run_recovery())
        self.assertEqual(self.android.abandoned, 1)
        self.assertEqual(self.clock.sleeps, [5, 1])

    def test_still_in_use_after_abandon_stops_at_deadline(self):
        self.android.released = listing(record(mDestroyed="true", mStageDirInUse="true"))
        with self.assertRaises(self.module.SessionStillInUse) as raised:
            self.run_recovery()
        self.assertEqual(self.android.abandoned, 1)
        self.assertEqual(self.clock.now, 35)
        error = raised.exception
        self.assertEqual((error.session_id, error.created, error.path),
                         (SESSION, NOW - 900000, STAGE))
        self.assertEqual((error.sha256, error.size), (DIGEST, SIZE))

    def test_existing_abandoned_in_use_session_does_not_repeat_abandon(self):
        self.android.initial = listing(record(mDestroyed="true", mStageDirInUse="true"))
        with self.assertRaises(self.module.SessionStillInUse):
            self.run_recovery()
        self.assertEqual(self.android.abandoned, 0)
        self.assertEqual(sum(args == ("sha256sum", STAGE) for args, _ in self.android.calls), 2)

    def test_existing_abandoned_session_can_release_while_waiting(self):
        self.android.initial = listing(record(mDestroyed="true", mStageDirInUse="true"))
        self.android.after_stability = [self.android.initial, listing()]
        self.assertTrue(self.run_recovery())
        self.assert_no_mutation()

    def test_unabandoned_active_session_never_produces_restart_evidence(self):
        self.android.released = self.android.initial
        with self.assertRaises(RemoteError) as raised:
            self.run_recovery()
        self.assertNotIsInstance(raised.exception, self.module.SessionStillInUse)
        self.assertEqual(self.android.abandoned, 1)

    def test_changed_owner_after_abandon_never_produces_restart_evidence(self):
        self.android.released = listing(record(mDestroyed="true",
                                               mOriginalInstallerPackageName="org.other.store"))
        with self.assertRaises(RemoteError) as raised:
            self.run_recovery()
        self.assertNotIsInstance(raised.exception, self.module.SessionStillInUse)

    def test_new_session_appearing_after_abandon_is_preserved(self):
        self.android.released = listing(record("45"))
        with self.assertRaisesRegex(RemoteError, "Another"):
            self.run_recovery()
        self.assertEqual(self.android.abandoned, 1)

    def test_reused_session_id_with_another_creation_time_is_rejected(self):
        self.android.released = listing(record(createdMillis=str(NOW - 500000)))
        with self.assertRaisesRegex(RemoteError, "identity changed"):
            self.run_recovery()
        self.assertEqual(self.android.abandoned, 1)

    def test_runtime_changes_are_never_ignored(self):
        for count in (1, 2, 3, 5, 7):
            with self.subTest(guard=count):
                self.android = Android()
                self.android.guard_failure = count
                with self.assertRaisesRegex(RemoteError, "runtime changed"):
                    self.run_recovery()

    def test_prefixed_parameter_names_cannot_supply_required_owner(self):
        self.android.initial = listing(record()).replace("mInstallerUid=0", "params.mInstallerUid=0")
        with self.assertRaisesRegex(RemoteError, "ambiguous"):
            self.run_recovery()
        self.assert_no_mutation()

    def test_parameter_installer_null_does_not_conflict_with_original_owner(self):
        self.android.initial = listing(record()).replace(
            "installerPackageName=com.android.vending", "installerPackageName=null")
        self.assertTrue(self.run_recovery())
        self.assertEqual(self.android.abandoned, 1)

    def stalled_proof(self):
        return self.module.SessionStillInUse(SESSION, NOW - 900000, STAGE, EXPECTED)

    def test_final_stalled_session_check_verifies_same_abandoned_apk(self):
        self.android.initial = listing(record(mDestroyed="true", mStageDirInUse="true"))
        result = self.module.verify_stalled_session(
            self.android, self.android.guard, copy.deepcopy(EXPECTED), self.stalled_proof())
        self.assertIsNone(result)
        self.assertGreaterEqual(self.android.guard_calls, 3)
        self.assertEqual(sum(args == ("sha256sum", STAGE) for args, _ in self.android.calls), 1)
        self.assert_no_mutation()

    def test_final_stalled_session_check_rejects_changed_session_id_or_created_time(self):
        for field in ("session_id", "created", "path"):
            with self.subTest(field=field):
                self.android = Android()
                self.android.initial = listing(record(mDestroyed="true", mStageDirInUse="true"))
                proof = self.stalled_proof()
                setattr(proof, field, {
                    "session_id": "45", "created": NOW - 999999, "path": "/data/app/vmdl45.tmp/base.apk",
                }[field])
                with self.assertRaises(RemoteError):
                    self.module.verify_stalled_session(
                        self.android, self.android.guard, copy.deepcopy(EXPECTED), proof)
                self.assert_no_mutation()

    def test_final_stalled_session_check_rejects_changed_apk_hash_or_path(self):
        for field, value in (("digest", "b" * 64), ("path", "/other/package.apk"),
                             ("info", "regular file|1")):
            with self.subTest(field=field):
                self.android = Android()
                self.android.initial = listing(record(mDestroyed="true", mStageDirInUse="true"))
                setattr(self.android, field, value)
                with self.assertRaises(RemoteError):
                    self.module.verify_stalled_session(
                        self.android, self.android.guard, copy.deepcopy(EXPECTED), self.stalled_proof())
                self.assert_no_mutation()

    def test_final_stalled_session_check_requires_abandoned_and_still_in_use(self):
        for text in (listing(), listing(record(mDestroyed="false", mStageDirInUse="true")),
                     listing(record(mDestroyed="true", mStageDirInUse="false")),
                     listing(record(mDestroyed="true"), record("45", mDestroyed="true"))):
            with self.subTest(text=text):
                self.android = Android()
                self.android.initial = text
                with self.assertRaises(RemoteError):
                    self.module.verify_stalled_session(
                        self.android, self.android.guard, copy.deepcopy(EXPECTED), self.stalled_proof())
                self.assert_no_mutation()

    def test_final_stalled_session_check_propagates_runtime_change(self):
        self.android.initial = listing(record(mDestroyed="true", mStageDirInUse="true"))
        self.android.guard_failure = 3
        with self.assertRaisesRegex(RemoteError, "runtime changed"):
            self.module.verify_stalled_session(
                self.android, self.android.guard, copy.deepcopy(EXPECTED), self.stalled_proof())
        self.assert_no_mutation()

    def test_recent_valid_session_requests_wait_without_abandon(self):
        self.android.initial = listing(record(
            createdMillis=str(NOW - 1000), updatedMillis=str(NOW - 500)))
        with self.assertRaises(self.module.SessionRecent) as raised:
            self.run_recovery()
        self.assertEqual(raised.exception.wait_seconds, 299.5)
        self.assert_no_mutation()

    def test_future_clock_error_never_requests_recent_session_wait(self):
        self.android.initial = listing(record(updatedMillis=str(NOW + 1)))
        with self.assertRaises(RemoteError) as raised:
            self.run_recovery()
        self.assertNotIsInstance(raised.exception, self.module.SessionRecent)
        self.assert_no_mutation()


if __name__ == "__main__":
    unittest.main()
