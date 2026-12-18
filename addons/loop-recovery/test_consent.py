"""Offline regression checks for the legacy consent hold."""
import hashlib
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import Mock, patch

import controller as c
import host


class Consent(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY, run_id, iteration, level, message, time)")
        self.active = ("abc", "running", 5, "{}")

    def add(self, i, level, text):
        self.db.execute("""INSERT INTO events(run_id,iteration,level,message,time)
            VALUES('abc',?,?,?,datetime('now'))""", (i, level, text))

    def retry(self, i, *, finished=True):
        self.add(i, "output", c.CONSENT)
        self.add(i, "output", "Retry requested after 15s. This attempt is not successful")
        if finished:
            self.add(i, "error", f"Iteration {i} failed (retry requested); next attempt in 0s")

    def test_pinned_workflow_matches_example(self):
        raw = (Path(__file__).resolve().parents[2] / "examples/current-vpn-cycle.py").read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), c.WORKFLOW)
        self.assertNotEqual(c.LEGACY_WORKFLOW, c.WORKFLOW)

    def test_three_distinct_consecutive_preflight_failures_only(self):
        self.retry(3)
        self.db.execute("UPDATE events SET run_id='other' WHERE iteration=3")
        self.retry(4)
        self.retry(5, finished=False)
        self.assertFalse(host.consent_blocked(self.db, self.active, c.CONSENT, ""))
        self.db.execute("UPDATE events SET run_id='abc' WHERE iteration=3")
        self.db.execute("UPDATE events SET run_id='other' WHERE iteration=4")
        self.assertFalse(host.consent_blocked(self.db, self.active, c.CONSENT, ""))
        self.db.execute("UPDATE events SET run_id='abc'")
        self.assertTrue(host.consent_blocked(self.db, self.active, c.CONSENT, ""))
        self.assertFalse(host.consent_blocked(self.db, self.active, None, ""))
        self.add(5, "output", "Existing VPN grant verified before launch")
        self.assertFalse(host.consent_blocked(self.db, self.active, c.CONSENT, ""))

    def test_stale_pause_or_new_iteration_cannot_stop_a_worker(self):
        self.retry(3)
        self.retry(4)
        self.retry(5, finished=False)
        self.db.execute("UPDATE events SET time=datetime('now','-16 seconds')")
        self.assertFalse(host.consent_blocked(self.db, self.active, c.CONSENT, ""))
        self.add(6, "info", "Iteration 6 started")
        self.assertFalse(host.consent_blocked(self.db, self.active, c.CONSENT, ""))

    def test_only_location_before_app_work_may_mask_denial(self):
        self.retry(4)
        failed = ("abc", "failed", 5, "{}")
        self.add(5, "info", "Iteration 5 started")
        self.add(5, "error", host.LOCATION)
        host.check_event(self.db, failed, host.LOCATION)
        self.assertTrue(host.consent_blocked(self.db, failed, c.CONSENT, host.LOCATION))
        self.add(5, "output", "Existing VPN grant verified before launch")
        self.add(5, "output", "QA attempt failed: app deadline reached after 300s")
        self.add(5, "error", host.READER)
        host.check_event(self.db, failed, host.READER)
        self.assertFalse(host.consent_blocked(self.db, failed, c.CONSENT, host.READER))

    def test_hint_handles_real_sqlite_rows(self):
        self.db.row_factory = sqlite3.Row
        for i in (3, 4, 5):
            self.retry(i)
        rows = self.db.execute("SELECT iteration,message FROM events").fetchall()
        self.assertTrue(c.needs_check(rows, 5, 5))
        self.assertFalse(c.needs_check(rows, 6, 5))

    def test_hold_is_bound_to_current_assignment_and_revision(self):
        db, panel, log = Mock(), Mock(), Mock()
        r = dict(is_current=1, shared_app=1, desired="run", repeat_count=0, assigned_apk="bound",
                 startup_container_id="a"*64, identity_container_id="a"*64, run_id="abc", iteration=5,
                 host_id=1, device_id=2, phase="tracking", state="running", detail="")
        panel.storage.vault.decrypt.return_value = b"fixture"
        db.execute.return_value.fetchall.return_value = [dict(r, iteration=6)]
        with patch.object(c, "assignment", return_value=({"source": b"x"}, {})):
            with self.assertRaisesRegex(RuntimeError, "assignment_changed"):
                c.hold_for_consent(db, panel, r, log)
            db.execute.return_value.fetchall.return_value = [r]
            with self.assertRaisesRegex(RuntimeError, "binding_changed"):
                c.hold_for_consent(db, panel, r, log)
            panel._request_stop.assert_not_called()
            with patch.object(c, "LEGACY_WORKFLOW", hashlib.sha256(b"fixture").hexdigest()):
                c.hold_for_consent(db, panel, r, log)
                panel._request_stop.assert_called_once_with(db, r)
                log.assert_called_once_with(db, r, "warning", c.NOTICE, 5)
                r.update(state="failed", phase="done", detail=host.READER)
                with self.assertRaisesRegex(RuntimeError, "failure_changed"):
                    c.hold_for_consent(db, panel, r, log)
                r.update(detail=host.LOCATION)
                c.hold_for_consent(db, panel, r, log)
                self.assertIn(host.LOCATION, db.execute.call_args.args[1][0])
                self.assertEqual(panel._request_stop.call_count, 1)
        panel._queue_shared.assert_not_called()
