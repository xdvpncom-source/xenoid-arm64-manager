"""Reproduce the gap after creation of an operation directory, before an owner.

All data below comes from the disposable native reservation fixture. No worker,
network service or Android runtime is started.
"""
from contextlib import closing
import fcntl
import json
import sqlite3
import unittest
from unittest.mock import patch

import test_identity_pre_request_handoff as prior


class PreOwnerHandoffTests(unittest.TestCase):
    def setUp(self):
        case = prior.PreRequestHandoffTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case, self.h, self.f = case, case.h, case.f
        self.path = case.gate.path
        # Model interruption before transaction_id() in the temporary fixture.
        self.owner = self.path / "owner.json"
        self.owner_data = self.h.read(self.owner)
        self.owner.unlink()
        self.worker = case.terminal.worker
        self.worker_mock = case.terminal.worker_mock
        self.native_mock = case.terminal.native_mock

    def sql(self, stmt, *args):
        with closing(sqlite3.connect(self.case.db)) as db, db:
            db.execute(stmt, args)

    def test_terminal_proof_is_read_only_without_reservation_or_transaction(self):
        original = self.case.files()
        with patch.object(self.h.NativeGate, "transaction_id", side_effect=AssertionError), \
                patch.object(self.h, "write_once", side_effect=AssertionError), \
                patch.object(self.h, "replace_owned", side_effect=AssertionError):
            item = self.h.poll(self.case.folder, self.f.old)
            proof = self.h.verified(item["identity_terminal_handoff"], "proof_sha256")
            self.assertEqual(self.case.proof(), proof)
        self.assertEqual(item["identity_request"], self.case.stale)
        self.assertEqual(proof["schema"], "dev.xenoid.native-identity-pre-owner-handoff/v1")
        self.assertEqual(proof["operation_key"], self.case.key)
        self.assertEqual(proof["original_run"], self.f.old)
        self.assertEqual(proof["original_iteration"], 13)
        self.assertEqual(proof["original_config_sha256"], self.h.digest(self.f.old_config))
        self.assertEqual(proof["request_sha256"], self.case.stale["request_sha256"])
        self.assertEqual(proof["receipt_sha256"], self.h.digest(self.case.pending))
        self.assertIsNone(proof["native_journal_sha256"])
        self.assertNotIn("pre_request", proof)
        self.assertEqual(proof["pre_owner"], {
            "active_iteration": 7, "active_operation_key": self.f.key,
            "active_receipt_sha256": self.h.digest(self.case.committed),
            "before_digest": self.case.pending["before_digest"],
            "context_sha256": self.h.digest(self.case.context),
            "empty_directory_sha256": self.h._empty_operation_sha256(self.path),
        })
        self.native_mock.assert_called_with(self.case.stale["binding"], None)
        self.assertEqual(self.worker_mock.call_count, 4)
        self.assertEqual(self.case.files(), original)
        self.assertFalse(any(self.path.iterdir()))

    def test_successor_cannot_acknowledge_the_previous_operation(self):
        self.sql("UPDATE runs SET current=0")
        self.sql("INSERT INTO runs VALUES(?,?,?,?,?)", self.f.current,
                 json.dumps(self.f.current_config), "queued", 0, 1)
        before = self.case.files()
        self.assertEqual(self.h.poll(self.case.folder, self.f.current), {})
        self.assertIsNone(self.h.recovery_envelope(self.case.folder, self.f.current))
        self.native_mock.assert_called_with(self.case.stale["binding"], None)
        self.assertEqual(before, self.case.files())
        self.assertFalse(any(self.path.iterdir()))

    def test_untrusted_or_nonempty_directory_is_not_pre_owner(self):
        for name in ("attempt-0.reserve.json", "attempt-0.finalize.ack.json", "prepared.json", ".tmp"):
            with self.subTest(name=name):
                file = self.path / name
                self.h.write_once(file, {})
                with self.assertRaisesRegex(self.h.ReservationPending, "already_started"):
                    self.case.proof()
                file.unlink()
        self.path.chmod(0o755)
        with self.assertRaisesRegex(self.h.ReservationPending, "directory_invalid"):
            self.case.proof()
        self.path.chmod(0o700)
        other = self.path.with_name("another")
        self.path.rename(other)
        with self.assertRaises(FileNotFoundError):
            self.case.proof()
        self.path.symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(self.h.ReservationPending, "directory_invalid"):
            self.case.proof()

    def test_receipt_must_be_unstarted_with_original_context(self):
        changes = [{key: {}} for key in ("native_journal", "native_completion", "result", "preparation",
                                         "completed_at", "post_cache_progress", "post_preferences_plan", "unexpected")]
        changes += [{"before_digest": "0" * 64}, {"profile_plan": {"changed": True}},
                    {"identity_reservation_context": None},
                    {"identity_reservation_context": {**self.case.context, "extra": False}}]
        for change in changes:
            with self.subTest(change=change):
                self.case.change_pending(**change)
                with self.assertRaises(self.h.ReservationPending):
                    self.case.proof()
        self.case.change_pending()
        self.f.change_config(self.f.old, source="changed")
        with self.assertRaisesRegex(self.h.ReservationPending, "receipt_changed"):
            self.case.proof()

    def baseline_pair(self):
        reset = {"ok": True, "registration_enabled": True, "checkin_requested": True}
        restore = {"ok": True, "restored_at": "2026-01-02T03:04:05.001+00:00",
                   "before_new_native_regeneration": True}
        previous = {**self.case.committed, "post_google": {"fixture": True},
                    "result": {**self.case.committed["result"], "google_reset": reset},
                    "google_baseline_restore": restore}
        pending = {**self.case.pending, "timeout": 300, "post_cache": None, "post_google": {"fixture": True},
                   "created_at": "2026-01-02T03:04:05.002+00:00", "post_preferences": None,
                   "post_cache_command_timeout": 30,
                   "google_reset_preparation": {"completed": True, "before_native_journal": True}}
        self.sql("UPDATE regeneration_receipts SET document=? WHERE iteration=7", json.dumps(previous))
        self.case.change_pending(**pending)
        return previous, pending

    def test_completed_pre_journal_baseline_binds_both_receipts_without_replaying(self):
        previous, pending = self.baseline_pair()
        before = self.case.files()
        proof = self.case.proof()
        self.assertEqual(proof["receipt_sha256"], self.h.digest(pending))
        self.assertEqual(proof["pre_owner"]["active_receipt_sha256"], self.h.digest(previous))
        self.assertEqual(proof["pre_owner"]["context_sha256"], self.h.digest(self.case.context))
        self.assertIsNone(proof["native_journal_sha256"])
        self.assertEqual(before, self.case.files())
        self.assertFalse(any(self.path.iterdir()))

    def test_partial_or_uncorroborated_pre_journal_baseline_rejected(self):
        previous, pending = self.baseline_pair()
        marker = pending["google_reset_preparation"]
        for value in (None, {}, {"completed": True}, {**marker, "completed": 1},
                      {**marker, "before_native_journal": False}, {**marker, "extra": True}):
            with self.subTest(marker=value), self.assertRaisesRegex(self.h.ReservationPending, "baseline_changed"):
                self.case.change_pending(**{**pending, "google_reset_preparation": value})
                self.case.proof()
        self.case.change_pending(**pending)
        restore = previous["google_baseline_restore"]
        result = previous["result"]
        bad_reset = {**result["google_reset"], "checkin_requested": 1}
        for change in ({"post_google": None}, {"result": {**result, "google_reset": bad_reset}},
                       {"google_baseline_restore": None},
                       {"google_baseline_restore": {**restore, "ok": 1}},
                       {"google_baseline_restore": {**restore, "before_new_native_regeneration": False}},
                       {"google_baseline_restore": {**restore, "restored_at": "2026-01-02T03:04:05.003+00:00"}},
                       {"google_baseline_restore": {**restore, "restored_at": "2026-01-00T03:04:05.001+00:00"}}):
            with self.subTest(change=change), self.assertRaisesRegex(self.h.ReservationPending, "baseline_changed"):
                self.sql("UPDATE regeneration_receipts SET document=? WHERE iteration=7",
                         json.dumps({**previous, **change}))
                self.case.proof()

    def test_prior_receipt_and_both_acknowledgements_are_required(self):
        for key, value in (("status", "pending"), ("result", {}), ("native_completion", {}),
                           ("profile_plan", {"unexpected": True}), ("before_digest", "0" * 64)):
            self.sql("UPDATE regeneration_receipts SET document=? WHERE iteration=7",
                     json.dumps({**self.case.committed, key: value}))
            with self.subTest(key=key), self.assertRaises(self.h.ReservationPending):
                self.case.proof()
        self.sql("UPDATE regeneration_receipts SET document=? WHERE iteration=7",
                 json.dumps(self.case.committed))
        for path in (self.f.request_path, self.case.stale_path):
            ack = path.with_suffix(".ack.json")
            content = self.h.read(ack)
            ack.unlink()
            with self.assertRaisesRegex(self.h.ReservationPending, "previous_uncommitted"):
                self.case.proof()
            self.h.write_once(ack, content)

    def test_intervening_committed_operation_is_not_the_previous_request(self):
        self.sql("INSERT INTO regeneration_receipts VALUES(?,?,?,?)", self.f.old, 10,
                 "different", json.dumps(self.case.committed))
        with self.assertRaisesRegex(self.h.ReservationPending, "history_changed"):
            self.case.proof()

    def test_previous_operation_directory_must_be_private_and_not_a_link(self):
        path = self.case.stale_path.parent
        path.chmod(0o755)
        with self.assertRaisesRegex(self.h.ReservationPending, "directory_invalid"):
            self.case.proof()
        path.chmod(0o700)
        other = path.with_name("previous")
        path.rename(other)
        path.symlink_to(other, target_is_directory=True)
        with self.assertRaisesRegex(self.h.ReservationPending, "directory_invalid"):
            self.case.proof()

    def test_live_worker_and_native_maintenance_block_handoff(self):
        before = self.case.files()
        self.worker_mock.side_effect = self.h.ReservationPending("identity_terminal_worker_active")
        with self.assertRaisesRegex(self.h.ReservationPending, "worker_active"):
            self.case.proof()
        self.worker_mock.side_effect = None
        self.native_mock.side_effect = self.h.ReservationPending("identity_terminal_native_state_changed")
        with self.assertRaisesRegex(self.h.ReservationPending, "native_state_changed"):
            self.case.proof()
        self.native_mock.assert_called_with(self.case.stale["binding"], None)
        self.assertEqual(before, self.case.files())

    def test_real_native_lock_requires_no_journal_and_no_other_holder(self):
        self.case.terminal.native_patch.stop()
        home = self.case.folder / "native"
        home.mkdir(mode=0o700)
        instances = home / "instances"
        instances.mkdir(mode=0o755)
        binding = self.case.stale["binding"]
        state = instances / binding["instance_id"]
        state.mkdir(mode=0o700)
        self.h.write_once(state / "allocation.json", {"instance_id": binding["instance_id"],
                          "resource_tag": binding["resource_tag"], "instance_name": "phone-1"})
        lock = state / "operation.lock"
        lock.touch(mode=0o600)
        with patch.object(self.h, "NATIVE_STATE_HOME", home):
            with lock.open("rb") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaisesRegex(self.h.ReservationPending, "native_busy"):
                    self.case.proof()
            for name in ("convergence-v1.json", "device-regenerate.json", "device-regenerate-v2.json",
                         "device-regenerate-v3.json"):
                journal = state / name
                self.h.write_once(journal, self.case.stale["native_state"])
                with self.subTest(name=name), self.assertRaisesRegex(self.h.ReservationPending, "native_state"):
                    self.case.proof()
                journal.unlink()
            before = self.case.files()
            self.assertEqual(self.case.proof()["schema"], self.h.PRE_OWNER_HANDOFF_SCHEMA)
            self.assertEqual(self.case.files(), before)

    def test_owner_appearance_during_proof_does_not_change_handoff_type(self):
        def appear(*_args):
            self.h.write_once(self.owner, self.owner_data)
            return self.worker
        self.worker_mock.side_effect = appear
        with self.assertRaisesRegex(self.h.ReservationPending, "state_changed"):
            self.case.proof()
        self.assertEqual(self.h.read(self.owner), self.owner_data)

    def test_directory_replacement_even_at_final_worker_check_is_detected(self):
        def replace(*_args):
            if self.worker_mock.call_count == 2:
                self.path.rename(self.path.with_name("other"))
                self.path.mkdir(mode=0o700)
            return self.worker
        self.worker_mock.side_effect = replace
        with self.assertRaisesRegex(self.h.ReservationPending, "state_changed"):
            self.case.proof()

    def test_new_competing_receipt_mid_proof_rejected(self):
        def change(*_args):
            if self.worker_mock.call_count == 1:
                self.sql("INSERT INTO regeneration_receipts VALUES(?,?,?,?)", "a" * 32, 1, "other",
                         json.dumps(self.case.pending))
            return self.worker
        self.worker_mock.side_effect = change
        with self.assertRaisesRegex(self.h.ReservationPending, "state_changed"):
            self.case.proof()

    def test_previous_ack_replacement_at_final_worker_check_is_detected(self):
        ack = self.case.stale_path.with_suffix(".ack.json")
        def replace(*_args):
            if self.worker_mock.call_count == 2:
                self.h.replace_owned(ack, self.h.read(ack))
            return self.worker
        self.worker_mock.side_effect = replace
        with self.assertRaisesRegex(self.h.ReservationPending, "state_changed"):
            self.case.proof()

    def test_wal_snapshot_changes_during_final_worker_check_are_rejected(self):
        with closing(sqlite3.connect(self.case.db, isolation_level=None)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            self.assertEqual(self.case.proof()["schema"], self.h.PRE_OWNER_HANDOFF_SCHEMA)
            self.worker_mock.reset_mock()
            def change(*_args):
                if self.worker_mock.call_count == 2:
                    writer.execute("UPDATE runs SET current=0")
                return self.worker
            self.worker_mock.side_effect = change
            with self.assertRaisesRegex(self.h.ReservationPending, "state_changed"):
                self.case.proof()


if __name__ == "__main__":
    unittest.main()
