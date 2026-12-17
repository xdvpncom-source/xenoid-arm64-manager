import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


spec = importlib.util.spec_from_file_location("play", Path(__file__).with_name("play.py"))
play = importlib.util.module_from_spec(spec)
spec.loader.exec_module(play)


class PlayRecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.config = dict(shared_app=True, verify_apk=True, identity_reservations=True,
                           expected_container_id="c" * 64, version=45)
        self.row = ("run", "running", 7, json.dumps(self.config))
        self.doc = dict(status="pending", last_error="regeneration_preparation_image_change_required",
                        created_at=(datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat(),
                        binding=dict(instance_id="id", resource_tag="tag", container_id="c" * 64),
                        before_digest="digest")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE runs (id,state,iteration,config,current);
            CREATE TABLE regeneration_receipts (run_id,iteration,operation_key,document);
            CREATE TABLE events (seq INTEGER PRIMARY KEY,run_id,iteration,message,level);
            INSERT INTO events VALUES (1,'run',7,'App closed','output');
        """)
        self.db.execute("INSERT INTO runs VALUES (?,?,?,?,1)", self.row)
        self.db.execute("INSERT INTO regeneration_receipts VALUES ('run',7,'op',?)", (json.dumps(self.doc),))
        self.host = Mock()
        broker = self.host.Broker.return_value
        self.active = self.host.trusted_device.return_value
        broker.owned_manager.return_value = nullcontext(self.active)
        broker.regeneration_binding.return_value = self.doc["binding"]
        broker.regeneration_data_fence.return_value = "fence"
        self.active._pending_proxy_restore = None
        self.active._observe_pending_operations.return_value = dict(regeneration=None, convergence=None)
        self.active._microg_process_stability.return_value = dict(ok=False, code="google_services_process_unstable", detail="com.android.vending:ANR")
        self.active.soft_reboot.return_value = dict(ok=True)
        self.active._userspace_runtime_epoch.side_effect = lambda: str(self.active.soft_reboot.call_count)
        self.unhealthy = dict(
            error="google_services_runtime_not_ready", provider="microg", runtimeChecked=True, hostReady=True,
            live=dict(checks=dict(processStability=dict(ok=False, code="google_services_process_unstable"))),
            binding=dict(state="committed"), effectiveComponents=dict(playStoreSeed=dict(enabled=True)),
            runtimeIdentity=dict(rootfsBootInputMatches=True, labelsMatch=True, commandMatch=True))
        self.healthy = dict(ok=True, ready=True, runtimeChecked=True)
        self.active.google_services_status.side_effect = lambda **kw: (
            self.healthy if self.active.soft_reboot.called else self.unhealthy)
        cli = Mock(command_timeout=nullcontext)
        cli.DeviceIdentityStore.return_value.load.return_value = dict(stable={})
        cli.stable_identity_digest.return_value = "digest"
        modules = patch.dict(sys.modules, xenoid=SimpleNamespace(cli=cli))
        modules.start()
        self.addCleanup(modules.stop)

    def recover(self):
        return play.recover(self.host, self.db, self.folder, 9, self.row, self.config, nullcontext)

    def test_stop_preempts_recovery_after_health_probe(self):
        def stop():
            raise BlockingIOError()
        with self.assertRaisesRegex(RuntimeError, "play_recovery_unverified"):
            play.recover(self.host, self.db, self.folder, 9, self.row, self.config, stop)
        self.active.soft_reboot.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_unrelated_log_is_not_a_closed_app(self):
        self.db.execute("UPDATE events SET level='warning'")
        with self.assertRaisesRegex(RuntimeError, "app_not_closed"):
            self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_binding_changed_during_probe(self):
        self.host.Broker.return_value.regeneration_data_fence.side_effect = ["first", "different"]
        with self.assertRaisesRegex(RuntimeError, "play_state_changed"):
            self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_once_and_readonly(self):
        self.db.execute("PRAGMA query_only=ON")
        self.assertEqual(self.recover(), "recovered")
        self.active.soft_reboot.assert_called_once_with(timeout=180, reset_ssaid=False, require_health=True)
        self.active.soft_reboot.reset_mock()
        with self.assertRaisesRegex(RuntimeError, "already_attempted"):
            self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_no_pending(self):
        self.db.execute("DELETE FROM regeneration_receipts")
        self.assertEqual(self.recover(), "not_applicable")
        self.host.trusted_device.assert_not_called()

    def test_reject_unsafe_receipt(self):
        for change in (dict(created_at=datetime.now(timezone.utc).isoformat()), dict(native_journal={}),
                       dict(preparation={}), dict(before_digest="changed"), dict(last_error="different")):
            with self.subTest(change=change):
                self.db.execute("UPDATE regeneration_receipts SET document=?", (json.dumps({**self.doc, **change}),))
                with self.assertRaises(RuntimeError):
                    self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_app_reopened_during_probe(self):
        def reopen(*args, **kwargs):
            self.db.execute("INSERT INTO events VALUES (2,'run',7,'App opened: test','output')")
            return dict(ok=False, code="google_services_process_unstable", detail="com.android.vending:ANR")
        self.active._microg_process_stability.side_effect = reopen
        with self.assertRaisesRegex(RuntimeError, "app_not_closed"):
            self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_unrelated_failures(self):
        self.active._microg_process_stability.return_value = dict(detail="com.google.android.gms:ANR")
        with self.assertRaisesRegex(RuntimeError, "anr_unconfirmed"):
            self.recover()
        self.unhealthy["live"]["checks"]["boundBroker"] = dict(ok=False)
        with self.assertRaisesRegex(RuntimeError, "other_failure"):
            self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_unknown_restart_is_consumed(self):
        self.active.soft_reboot.side_effect = RuntimeError("private diagnostic")
        with self.assertRaisesRegex(RuntimeError, "^play_recovery_unverified$"):
            self.recover()
        self.active.soft_reboot.reset_mock()
        with self.assertRaisesRegex(RuntimeError, "already_attempted"):
            self.recover()
        self.active.soft_reboot.assert_not_called()

    def test_remaining_anr_is_not_success(self):
        self.healthy = self.unhealthy
        with self.assertRaisesRegex(RuntimeError, "still_unhealthy"):
            self.recover()

    def test_missing_transition(self):
        self.active._userspace_runtime_epoch.side_effect = None
        self.active._userspace_runtime_epoch.return_value = "same"
        with self.assertRaisesRegex(RuntimeError, "restart_unverified"):
            self.recover()


if __name__ == "__main__":
    unittest.main()
