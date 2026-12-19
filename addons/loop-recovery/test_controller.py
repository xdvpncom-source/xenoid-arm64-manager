import sqlite3
import unittest
from unittest.mock import Mock, patch

import controller as c
import host


class Checks(unittest.TestCase):
    def test_only_recent_consecutive_foreground_evidence_triggers_sleep_probe(self):
        events = [(7, c.UNREADABLE), (6, c.FOREGROUND + "unknown")]
        self.assertTrue(c.needs_check(events, 7, 45))
        for batch in (events[:1], events[1:], [(7, c.UNREADABLE + "x"), events[1]],
                      [(7, c.UNREADABLE), (5, c.FOREGROUND + "unknown")]):
            self.assertFalse(c.needs_check(batch, 7, 45))
        self.assertFalse(c.needs_check(events, 8, 45))
        self.assertFalse(c.needs_check([(2, c.UNREADABLE), (1, c.FOREGROUND + "unknown")], 2, 45))

    def test_image_and_staleness_triggers_keep_their_original_limits(self):
        self.assertTrue(c.needs_check([], 3, 300))
        self.assertTrue(c.needs_check([(3, c.IMAGE)] * 2, 3, 100))
        self.assertFalse(c.needs_check([(2, c.IMAGE)] * 2, 3, 100))
        self.assertFalse(c.needs_check([(3, "ok")] * 12 + [(3, c.IMAGE)] * 2, 3, 100))

    def test_dispatch_does_not_run_both_recovery_operations(self):
        for pending in ([], [("open",)]):
            with patch.object(host, "_pending", return_value=pending, create=True), \
                    patch.object(host, "recover", create=True) as play, \
                    patch.object(host, "recover_sleep", create=True) as sleep:
                args = (1, self.db, 3, 4, self.row, 6, 7)
                host.guarded_recover(*args)
                (play if pending else sleep).assert_called_once_with(*args)
                (sleep if pending else play).assert_not_called()

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.row = ("abc", "failed", 8, "{}")
        self.db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY, run_id, iteration, level, message)")

    def events(self, *rows):
        self.db.executemany("INSERT INTO events(run_id,iteration,level,message) VALUES ('abc',8,?,?)", rows)

    def test_only_admit_before_app_start(self):
        self.events(("info", "Iteration 8 started"), ("error", host.LOCATION))
        host.check_event(self.db, self.row, host.LOCATION)
        self.events(("output", "App opened"), ("error", host.LOCATION))
        with self.assertRaises(host.Blocked):
            host.check_event(self.db, self.row, host.LOCATION)

    def test_only_reader_after_explicit_timeout(self):
        self.events(("output", "QA attempt failed: app deadline reached after 300s"), ("error", host.READER))
        host.check_event(self.db, self.row, host.READER)
        self.events(("info", "Iteration finished"), ("error", host.READER))
        with self.assertRaises(host.Blocked):
            host.check_event(self.db, self.row, host.READER)

    def test_unknown_failure_never_admitted(self):
        self.events(("error", "ownership changed"))
        with self.assertRaises(host.Blocked):
            host.check_event(self.db, self.row, "ownership changed")

    def test_stopped_finite_or_replaced(self):
        r = dict(is_current=1, shared_app=1, desired="run", repeat_count=0, assigned_apk="bound",
                 startup_container_id="a"*64, identity_container_id="a"*64)
        self.assertTrue(c.eligible(r))
        for k, v in dict(is_current=0, shared_app=0, desired="stop", repeat_count=1,
                         assigned_apk=None, identity_container_id="b"*64).items():
            self.assertFalse(c.eligible({**r, k: v}))

    def test_queue_rejects_even_one_changed_option(self):
        old = dict.fromkeys(c.SAME, "original")
        for key in old:
            self.assertFalse(c.same_assignment(old, {**old, key: "changed"}))

    def test_recheck_during_write_transaction(self):
        db, panel = Mock(), Mock()
        db.execute.return_value.fetchall.return_value = [{"state": "stopped"}]
        with self.assertRaisesRegex(RuntimeError, "assignment_changed"):
            c.requeue(db, panel, {"host_id": 1, "device_id": 2, "state": "failed"})
        panel._queue_shared.assert_not_called()

    def test_other_active_run_is_preserved(self):
        r = dict(is_current=1, shared_app=1, desired="run", repeat_count=0, assigned_apk="bound",
                 startup_container_id="a"*64, identity_container_id="a"*64,
                 host_id=1, device_id=2, phase="done", state="failed", detail=host.READER)
        db, panel = Mock(), Mock()
        db.execute.return_value.fetchall.return_value = [r]
        db.execute.return_value.fetchone.return_value = (1,)
        with self.assertRaisesRegex(RuntimeError, "other_run"):
            c.requeue(db, panel, r)
        panel._queue_shared.assert_not_called()

    def test_dry_runs_do_not_request_reboots(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE device_script_runs(is_current,desired,repeat_count,shared_app,state,phase,
            updated_at,assigned_apk,startup_container_id,identity_container_id,host_id,device_id,detail)""")
        item = (1,"run",0,1,"running","tracking","2025-01-01","bound","a"*64,"a"*64,1,1,"")
        db.execute("INSERT INTO device_script_runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", item)
        self.assertEqual(list(c.candidates(db, Mock(), terminal_only=True)), [])
        fail = (*item[:4],"failed","done",*item[6:12],host.LOCATION)
        for _ in range(3):
            db.execute("INSERT INTO device_script_runs VALUES (?,?,?,?,?,?,datetime('now'),?,?,?,?,?,?)",
                       (*fail[:6], *fail[7:]))
        with patch.object(c, "assignment", return_value=True):
            self.assertEqual(list(c.candidates(db, Mock(), terminal_only=True)), [])

    def test_post_timeout_candidates_share_retry_limit_with_existing_failures(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE device_script_runs(is_current,desired,repeat_count,shared_app,state,phase,
            updated_at,assigned_apk,startup_container_id,identity_container_id,host_id,device_id,detail)""")
        for i, err in enumerate((host.READBACK, host.REQUEST_CLEANUP), start=1):
            db.execute("""INSERT INTO device_script_runs VALUES
                (1,'run',0,1,'failed','done',datetime('now'),'bound',?,?,1,?,?)""",
                       ("a"*64, "a"*64, i, err))

        def admitted():
            with patch.object(c, "assignment", return_value=True):
                return [r["device_id"] for r in c.candidates(db, Mock(), terminal_only=True)]

        self.assertCountEqual(admitted(), [1, 2])
        for err, expected in ((host.LOCATION, [1, 2]), (host.READER, [2])):
            db.execute("""INSERT INTO device_script_runs VALUES
                (0,'run',0,1,'failed','done',datetime('now'),'bound',?,?,1,1,?)""",
                       ("a"*64, "a"*64, err))
            self.assertCountEqual(admitted(), expected)
        db.execute("UPDATE device_script_runs SET updated_at=datetime('now','-61 minutes') WHERE is_current=0")
        self.assertCountEqual(admitted(), [1, 2])
        db.execute("UPDATE device_script_runs SET desired='stop' WHERE device_id=1")
        self.assertEqual(admitted(), [2])

    def test_license_failure_is_never_an_automatic_recovery_candidate(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE device_script_runs(is_current,desired,repeat_count,shared_app,state,phase,
            updated_at,assigned_apk,startup_container_id,identity_container_id,host_id,device_id,detail)""")
        db.execute("""INSERT INTO device_script_runs VALUES
            (1,'run',0,1,'failed','done',datetime('now'),'bound',?,?,1,1,?)""",
                   ("a"*64, "a"*64, "Iteration 1 exited with status 78 (see script output)"))
        with patch.object(c, "assignment", return_value=True) as inspect_assignment:
            self.assertEqual(list(c.candidates(db, Mock(), terminal_only=True)), [])
        inspect_assignment.assert_not_called()
