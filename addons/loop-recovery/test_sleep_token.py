import contextlib
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


# The panel assembles the same two modules into a single remote program.
sleep = types.ModuleType("sleep_recovery")
for source in ("play.py", "sleep_token.py"):
    path = Path(__file__).with_name(source)
    exec(compile(path.read_text(), str(path), "exec"), vars(sleep))

STALE = """mWakefulness=Awake
    mCurrentFocus=null
    mFocusedApp=ActivityRecord{abc123 u0 com.foxivpn.company/com.xdvpn.app.MainActivity} t282}
  mSleeping=true
  mSleepTokens={-1415261878={"keyguard", display 0, acquire at 2445444621 (71350645 ms ago)}}
    showing=false
    inputRestricted=false
    secure=true
    screenState=SCREEN_STATE_ON
    mIsShowing=false
    mSimSecure=false
    mInputRestricted=false
"""
AGAIN = STALE.replace("71350645", "71352645")
READY = (AGAIN.replace("mCurrentFocus=null", "mCurrentFocus=Window{f2 u0 com.android.launcher3/.Launcher}")
         .replace("mSleeping=true", "mSleeping=false")
         .replace('mSleepTokens={-1415261878={"keyguard", display 0, acquire at 2445444621 (71352645 ms ago)}}',
                  'mSleepTokens={}\n  topResumedActivity=ActivityRecord{e1 u0 com.android.launcher3/.Launcher t283}'))


class SleepTokenTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.gate = self.folder / "3.lock"
        self.gate.touch(mode=0o600)
        self.config = dict(shared_app=True, identity_reservations=True, verify_apk=True, repeat_count=0,
                           run_id="run", expected_container_id="1" * 64)
        self.row = ("run", "running", 7, json.dumps(self.config))
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE runs (id,state,iteration,config,current);
            CREATE TABLE regeneration_receipts (run_id,iteration,operation_key,document);
            CREATE TABLE events (seq INTEGER PRIMARY KEY,run_id,iteration,message,level);
        """)
        self.db.execute("INSERT INTO runs VALUES (?,?,?,?,1)", self.row)
        for i in (5, 6, 7):
            self.event(i, "output", sleep.sleep_unreadable)
            self.event(i, "output", sleep.sleep_failure + " | foreground=unknown | component=unknown")
            self.event(i, "error", f"Iteration {i} failed (retry requested); next attempt in 1s")
        self.host = Mock()
        self.active = self.host.trusted_device.return_value
        self.broker = self.host.Broker.return_value
        self.broker.owned_manager.return_value = contextlib.nullcontext(self.active)
        self.active._owned_container_record.return_value = (
            dict(Id=self.config["expected_container_id"], State={"Running": True}), None)
        self.active._observe_pending_operations.return_value = dict(regeneration=None, convergence=None)
        self.active._pending_proxy_restore = None
        self.active._userspace_runtime_epoch.side_effect = lambda **_: str(self.active.soft_reboot.call_count)
        self.active.soft_reboot.return_value = dict(ok=True)
        self.active.daemon_client.return_value.health.return_value = dict(ok=True)
        self.active.docker_base_cmd.return_value = ["docker"]
        self.gfx = types.SimpleNamespace(STATE=self.folder, OWNER=os.geteuid(), pending=Mock(return_value=False))
        cli = types.SimpleNamespace(command_timeout=contextlib.nullcontext)
        self.clock = 10
        self.pause = self.boundary
        self.patches = contextlib.ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch.dict(sys.modules, qa_graphics=self.gfx, xenoid=types.SimpleNamespace(cli=cli)))
        self.patches.enter_context(patch.object(sleep.time, "sleep", side_effect=self.advance))
        self.patches.enter_context(patch.object(sleep.time, "monotonic", side_effect=lambda: self.clock))
        self.command = self.patches.enter_context(patch.object(sleep.subprocess, "run"))
        self.samples(STALE, AGAIN, READY)

    def samples(self, *texts):
        self.command.side_effect = [types.SimpleNamespace(stdout=t.encode(), stderr=b"") for t in texts]

    def event(self, i, level, msg):
        self.db.execute("INSERT INTO events VALUES (NULL,'run',?,?,?)", (i, msg, level))

    def boundary(self):
        self.db.execute("UPDATE runs SET state='waiting'")
        self.event(7, "warning", sleep.sleep_boundary)
        self.pause = None

    def advance(self, seconds):
        self.clock += seconds
        if self.pause:
            self.pause()

    def recover(self, admission=contextlib.nullcontext):
        return sleep.recover_sleep(self.host, self.db, self.folder, 3, self.row, self.config, admission)

    def test_only_stale_policy_recovers_between_iterations(self):
        self.assertEqual(self.recover(), "recovered")
        self.broker.owned_manager.assert_called_once()
        self.active.soft_reboot.assert_called_once_with(timeout=180, require_health=True, reset_ssaid=False)
        self.active.daemon_client.return_value.health.assert_called_once()
        self.assertEqual(self.command.call_count, 3)
        for args, kwargs in self.command.call_args_list:
            self.assertEqual(args[0], ["docker", "exec", "--user", "2000:2000", "1" * 64,
                                       "/system/bin/sh", "-c", sleep.sleep_probe])
            self.assertTrue(kwargs["check"])
        self.assertEqual(len(list(self.folder.glob(".sleep-token-*"))), 1)
        self.assertEqual(self.db.execute("SELECT state FROM runs").fetchone(), ("waiting",))
        with self.gate.open("rb") as gate:
            fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_home_and_permission_activity_are_valid_stale_focus_owners(self):
        for owner in ("com.android.launcher3/.Launcher",
                      "com.android.permissioncontroller/.permission.ui.GrantPermissionsActivity"):
            sample = STALE.replace("com.foxivpn.company/com.xdvpn.app.MainActivity", owner)
            self.assertEqual(sleep.sleep_check(sample), (2445444621, 71350645))

    def test_explicit_null_focused_app_only_after_app_closed(self):
        app = "ActivityRecord{abc123 u0 com.foxivpn.company/com.xdvpn.app.MainActivity} t282}"
        null = STALE.replace(app, "null")
        with self.assertRaisesRegex(sleep._Rejected, "focus_unexpected"):
            sleep.sleep_check(null)
        for invalid in (null.replace("mFocusedApp=null", ""), null + "mFocusedApp=null",
                        null.replace("mFocusedApp=null", "mFocusedApp=unknown")):
            with self.assertRaisesRegex(sleep._Rejected, "focus_unexpected"):
                sleep.sleep_check(invalid, closed=True)
        self.event(7, "output", "App closed")
        self.samples(null, AGAIN.replace(app, "null"), READY)
        self.assertEqual(self.recover(), "recovered")

    def test_healthy_resumed_windows_must_agree(self):
        duplicate = READY + " ResumedActivity: ActivityRecord{e1 u0 com.android.launcher3/com.android.launcher3.Launcher}"
        sleep.sleep_check(duplicate, after=True)
        with self.assertRaisesRegex(sleep._Rejected, "focus_unverified"):
            sleep.sleep_check(duplicate.replace(".Launcher}", ".Other}"), after=True)

    def test_reject_lock_actual_sleep_nonzero_display_young_or_ambiguous_evidence(self):
        for old, new in (("Awake", "Asleep"), ("mCurrentFocus=null", "mCurrentFocus=Window{f u0 x/.Y}"),
                         ("mSleeping=true", "mSleeping=false"), ("mIsShowing=false", "mIsShowing=true"),
                         ("showing=false", "showing=true"), ("inputRestricted=false", "inputRestricted=true"),
                         ("mInputRestricted=false", "mInputRestricted=true"), ("mSimSecure=false", "mSimSecure=true"),
                         ("showing=false", "showing=false showing=true"), ("mIsShowing=false", ""),
                         ("SCREEN_STATE_ON", "SCREEN_STATE_OFF"), ("display 0", "display 1"),
                         ("71350645", "599999"), ("keyguard", "other"), ("com.foxivpn.company", "unknown")):
            with self.subTest(field=old, replacement=new), self.assertRaises(sleep._Rejected):
                sleep.sleep_check(STALE.replace(old, new))
        for extra in ("mCurrentFocus=null", "mResumedActivity: ActivityRecord{...}",
                      "mSleepTokens={}", "topResumedActivity=ActivityRecord{...}", "mOccluded=true"):
            with self.subTest(extra=extra), self.assertRaises(sleep._Rejected):
                sleep.sleep_check(STALE + extra)

    def test_two_prior_consecutive_exact_failures_are_required(self):
        for change in ("DELETE FROM events WHERE iteration=5", "DELETE FROM events WHERE iteration=6",
                       "UPDATE events SET message=message||' unrelated' WHERE seq=1",
                       "UPDATE events SET level='warning' WHERE seq=4",
                       "UPDATE events SET message='different failure' WHERE seq=5",
                       "UPDATE events SET message='Iteration 6 finished' WHERE seq=6",
                       "UPDATE events SET message='QA attempt failed: unrelated' WHERE seq=2",
                       "UPDATE events SET run_id='other' WHERE seq=3"):
            with self.subTest(change=change):
                self.db.execute("SAVEPOINT initial")
                self.db.execute(change)
                self.assertEqual(self.recover(), "not_applicable")
                self.db.execute("ROLLBACK TO initial")
                self.db.execute("RELEASE initial")
        self.host.trusted_device.assert_not_called()
        self.active.soft_reboot.assert_not_called()

    def test_first_success_before_boundary_cancels(self):
        self.db.execute("UPDATE events SET message='Iteration 7 finished' WHERE seq=9")
        with self.assertRaisesRegex(sleep._Rejected, "attempt_changed"):
            self.recover()
        self.command.assert_not_called()

    def test_boundary_must_be_a_new_event_not_merely_a_waiting_run(self):
        self.boundary()
        with self.assertRaisesRegex(sleep._Rejected, "boundary_timeout"):
            self.recover()
        self.assertEqual(self.clock, 320)
        self.host.trusted_device.assert_not_called()

    def test_busy_or_replaced_graphics_gate_fails_closed(self):
        with self.gate.open("rb") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            with self.assertRaisesRegex(sleep._Rejected, "gate_busy"):
                self.recover()
        def replace():
            self.boundary()
            self.gate.unlink()
            self.gate.touch(mode=0o600)
        self.pause = replace
        with self.assertRaisesRegex(sleep._Rejected, "gate_changed"):
            self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_token_age_must_advance_and_second_sample_must_still_be_unlocked(self):
        for sample in (STALE, AGAIN.replace("2445444621", "2445444622"),
                       AGAIN.replace("mInputRestricted=false", "mInputRestricted=true")):
            with self.subTest(sample=sample):
                self.db.execute("UPDATE runs SET state='running'")
                self.pause = self.boundary
                self.samples(STALE, sample)
                with self.assertRaises(sleep._Rejected):
                    self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_stop_or_new_receipt_preempts_restart(self):
        for change in ("UPDATE runs SET state='stopped'", "UPDATE runs SET iteration=8",
                       """INSERT INTO regeneration_receipts VALUES ('run',7,'key','{"status":"pending"}')""",
                       "INSERT INTO events VALUES (NULL,'run',7,'different','warning')"):
            with self.subTest(change=change):
                self.db.execute("SAVEPOINT initial")
                self.pause = self.boundary
                self.samples(STALE, AGAIN)
                def stop():
                    self.db.execute(change)
                    return contextlib.nullcontext()
                with self.assertRaises(sleep._Rejected):
                    self.recover(stop)
                self.db.execute("ROLLBACK TO initial")
                self.db.execute("RELEASE initial")
        self.active.soft_reboot.assert_not_called()
        self.assertFalse(list(self.folder.glob(".sleep-token-*")))

    def test_native_pending_or_owner_changed_blocks(self):
        self.gfx.pending.return_value = True
        with self.assertRaisesRegex(sleep._Rejected, "native_busy"):
            self.recover()
        self.gfx.pending.return_value = False
        self.db.execute("UPDATE runs SET state='running'")
        self.pause = self.boundary
        self.active._owned_container_record.return_value[0]["Id"] = "2" * 64
        with self.assertRaisesRegex(sleep._Rejected, "owner_changed"):
            self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_unknown_restart_is_consumed_and_cooldown_covers_new_tokens(self):
        self.active.soft_reboot.side_effect = RuntimeError("private diagnostic")
        with self.assertRaisesRegex(RuntimeError, "^sleep_recovery_unverified$"):
            self.recover()
        with self.assertRaisesRegex(sleep._Rejected, "already_attempted"):
            sleep.sleep_claim(self.folder, "1" * 64, 2445444621)
        with self.assertRaisesRegex(sleep._Rejected, "sleep_cooldown"):
            sleep.sleep_claim(self.folder, "1" * 64, 2445444622)
        claim, = self.folder.glob(".sleep-token-*")
        os.utime(claim, (1, 1))
        sleep.sleep_claim(self.folder, "1" * 64, 2445444622)
        self.assertEqual(len(list(self.folder.glob(".sleep-token-*"))), 2)

    def test_restart_requires_new_epoch_health_and_focus(self):
        self.active._userspace_runtime_epoch.side_effect = None
        self.active._userspace_runtime_epoch.return_value = "same"
        with self.assertRaisesRegex(sleep._Rejected, "restart_unverified"):
            self.recover()
        with self.assertRaisesRegex(sleep._Rejected, "focus_unverified"):
            sleep.sleep_check(STALE, after=True)

    def test_daemon_health_failure_is_not_reported_as_recovered(self):
        self.active.daemon_client.return_value.health.return_value = dict(ok=False)
        with self.assertRaisesRegex(sleep._Rejected, "sleep_unhealthy"):
            self.recover()
        self.active.soft_reboot.assert_called_once()


if __name__ == "__main__":
    unittest.main()
