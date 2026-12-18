"""Manual Start state machine with fake transport and a disposable SQLite database."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "addons" / "start-readiness"
spec = importlib.util.spec_from_file_location("start_readiness", SOURCE / "controller.py")
start = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"apks": SimpleNamespace(ApkLibrary=Mock()),
                              "storage": SimpleNamespace(utc_now=lambda: "now")}):
    spec.loader.exec_module(start)


class StartRequests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          CREATE TABLE device_script_runs(run_id TEXT PRIMARY KEY, is_current INTEGER, host_id INTEGER,
              shared_app INTEGER, phase TEXT, desired TEXT, state TEXT, updated_at TEXT, detail TEXT);
          CREATE TABLE panel_start_readiness(run_id TEXT PRIMARY KEY, step TEXT, created INT, next_check INT);
          INSERT INTO device_script_runs VALUES('a',1,12,1,'new','run','queued','','');
          INSERT INTO device_script_runs VALUES('b',1,13,1,'new','run','queued','','');
        """)
        self.storage = SimpleNamespace(connection=lambda: self.db)
        self.event = Mock()
        self.ssh = Mock()
        with self.db:
            start.remember(self.db, [{"run_id": "a"}])
        request = patch.object(start, "request_for", side_effect=lambda s, r, a: {"action": a, "vpn": True})
        transport = patch.object(start, "call")
        self.request, self.transport = request.start(), transport.start()
        self.addCleanup(request.stop)
        self.addCleanup(transport.stop)

    def state(self, key="a"):
        return self.db.execute("SELECT * FROM device_script_runs WHERE run_id=?", (key,)).fetchone()

    def tick(self, key="a", due=True):
        if due:
            with self.db:
                self.db.execute("UPDATE panel_start_readiness SET next_check=0")
        return start.before_dispatch(self.storage, self.ssh, self.state(key), self.event)

    def actions(self):
        return [call.args[1]["action"] for call in self.transport.call_args_list]

    def test_existing_unmarked_and_auto_schedules_are_unchanged(self):
        self.assertTrue(self.tick("b"))
        self.transport.assert_not_called()

    def test_reboot_then_open_once_and_wait_for_consent(self):
        self.transport.side_effect = ["open_next", "consent", "consent", "ready"]
        self.assertFalse(self.tick())
        self.assertFalse(self.tick())
        self.assertIn("VPN", self.state()["detail"])
        self.assertFalse(self.tick(due=False))
        self.assertFalse(self.tick())
        self.assertTrue(self.tick())
        self.assertTrue(self.tick())
        self.assertEqual(self.actions(), ["reboot", "open", "poll", "poll"])

    def test_android_security_prompt_blocks_restart_until_resolved(self):
        self.transport.side_effect = ["protected_before", "open_next", "protected_after", "ready"]
        self.assertFalse(self.tick())
        self.assertIn("امنیتی", self.state()["detail"])
        self.assertFalse(self.tick(due=False))
        self.assertFalse(self.tick())
        self.assertFalse(self.tick())
        self.assertTrue(self.tick())
        self.assertEqual(self.actions(), ["reboot", "reboot", "open", "open"])

    def test_stop_during_reboot_prevents_launch(self):
        def stop(*args):
            with self.db:
                self.db.execute("UPDATE device_script_runs SET desired='stop',phase='done' WHERE run_id='a'")
            return "open_next"
        self.transport.side_effect = stop
        self.assertFalse(self.tick())
        self.assertEqual(self.state()["phase"], "done")
        self.assertEqual(self.actions(), ["reboot"])

    def test_uncertain_reply_fails_once(self):
        self.transport.side_effect = TimeoutError()
        self.assertFalse(self.tick())
        self.assertEqual(self.state()["state"], "failed")
        self.assertEqual(self.state()["phase"], "done")
        self.assertEqual(self.actions(), ["reboot"])

    def test_grant_cannot_be_assumed_on_reboot(self):
        self.transport.return_value = "ready"
        self.assertFalse(self.tick())
        self.assertEqual(self.state()["state"], "failed")

    def test_unknown_boot_result_does_not_repeat_after_restart(self):
        with self.db:
            self.db.execute("UPDATE panel_start_readiness SET step='booting'")
        self.assertFalse(self.tick())
        self.assertEqual(self.state()["state"], "failed")
        self.transport.assert_not_called()

    def test_busy_before_dispatch_can_be_polled_without_resending_a_write(self):
        self.transport.side_effect = ["busy_before_action", "open_next", "ready"]
        self.assertFalse(self.tick())
        self.assertIn("مشغول", self.state()["detail"])
        self.assertFalse(self.tick(due=False))
        self.assertFalse(self.tick())
        self.assertTrue(self.tick())
        self.assertEqual(self.actions(), ["reboot", "reboot", "open"])

    def test_timeout_is_bounded(self):
        with self.db:
            self.db.execute("UPDATE panel_start_readiness SET created=?",
                            (int(time.time()) - start.WAIT_SECONDS - 2,))
        self.assertFalse(self.tick())
        self.assertEqual(self.state()["phase"], "done")
        self.transport.assert_not_called()

    def test_parallel_reboots_do_not_share_a_host(self):
        import threading
        lock = threading.Lock()
        with lock, patch.dict(start._LOCKS, {12: lock}):
            self.assertFalse(self.tick())
            self.transport.assert_not_called()

    def test_dispatch_keeps_stop_responsive_and_rejects_duplicate_boot(self):
        actions = []
        self.transport.return_value = "open_next"
        with patch.object(start._POOL, "submit", side_effect=actions.append):
            self.assertFalse(start.schedule(self.storage, self.ssh, self.state(), self.event))
            self.assertFalse(start.schedule(self.storage, self.ssh, self.state(), self.event))
            self.assertEqual(len(actions), 1)
            with self.db:
                self.db.execute("UPDATE device_script_runs SET desired='stop', phase='done' WHERE run_id='a'")
            actions.pop()()
        self.assertNotIn("a", start._PENDING)
        self.assertNotIn(12, start._REBOOT_HOSTS)
        self.transport.assert_not_called()

    def test_unmarked_automatic_work_never_submits(self):
        with patch.object(start._POOL, "submit") as submit:
            self.assertTrue(start.schedule(self.storage, self.ssh, self.state("b"), self.event))
            submit.assert_not_called()

    def test_age_begins_at_admission_not_queue_time(self):
        self.assertEqual(self.db.execute("SELECT created FROM panel_start_readiness").fetchone()[0], 0)
        self.transport.return_value = "open_next"
        self.assertFalse(self.tick())
        self.assertGreater(self.db.execute("SELECT created FROM panel_start_readiness").fetchone()[0], 0)

    def test_worker_pool_admission_is_bounded(self):
        with patch.object(start, "_PENDING", set(range(12))), patch.object(start._POOL, "submit") as submit:
            self.assertFalse(start.schedule(self.storage, self.ssh, self.state(), self.event))
            submit.assert_not_called()

    def test_regular_non_vpn_script_starts_after_reboot(self):
        self.request.side_effect = lambda *a: {"vpn": False, "action": "reboot"}
        self.transport.return_value = "ready"
        self.assertTrue(self.tick())
        self.assertEqual(self.actions(), ["reboot"])


class Transport(unittest.TestCase):
    def test_mismatched_device_or_run_refuses_handoff(self):
        req = dict(device_id=5, run_id="a", binding=dict(container_id="container"))
        ssh = Mock()
        response = dict(req, ok=True, result="ready")
        with patch.object(start, "DEVICE_SOURCE", "test", create=True):
            for key, value in (("binding", {}), ("device_id", 9), ("run_id", "b"), ("ok", False)):
                ssh.root.return_value = SimpleNamespace(code=0, stdout=json.dumps(dict(response, **{key: value})))
                with self.assertRaises(RuntimeError):
                    start.call(ssh, req)
            ssh.root.return_value = SimpleNamespace(code=0, stdout=json.dumps(response))
            self.assertEqual(start.call(ssh, req), "ready")


if __name__ == "__main__":
    unittest.main()
