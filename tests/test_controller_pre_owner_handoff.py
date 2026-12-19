"""An empty pre-owner directory cannot bypass stopped-run or ledger admission."""
import ast
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
ADDON = ROOT / "addons/native-owner-handoff"
SPEC = importlib.util.spec_from_file_location("pre_owner_controller_patch", ADDON / "patch.py")
renderer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(renderer)


class Rejected(RuntimeError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def signed(value, key):
    return {**value, key: digest(value)}


class ControllerAdmission(unittest.TestCase):
    def setUp(self):
        scope = {"RemoteError": Rejected, "re": re, "hashlib": hashlib,
                 "TERMINAL": {"stopped", "completed", "failed"}}
        exec(compile((ADDON / "controller.py").read_bytes(), "handoff.py", "exec"), scope)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE device_script_runs(run_id,host_id,device_id,instance_id,resource_tag,
                startup_container_id,identity_container_id,script_id,version,is_current,desired,phase,state);
            CREATE TABLE device_script_versions(script_id,version,source);
        """)
        self.row = {"run_id": "1" * 32, "host_id": 10, "device_id": 1,
                    "instance_id": "instance", "resource_tag": "tag",
                    "startup_container_id": "a" * 64, "identity_container_id": "a" * 64,
                    "script_id": 8, "version": 51, "is_current": 0,
                    "desired": "stop", "phase": "tracking", "state": "stopped"}
        next_run = {**self.row, "run_id": "2" * 32, "version": 53, "is_current": 1,
                    "desired": "run", "phase": "new", "state": "queued"}
        for value in (self.row, next_run):
            self.db.execute("INSERT INTO device_script_runs VALUES(" + ",".join("?" * len(value)) + ")", tuple(value.values()))
        self.db.executemany("INSERT INTO device_script_versions VALUES(?,?,?)",
                            [(8, 51, b"original scenario"), (8, 53, b"unchanged new scenario")])
        self.db.commit()
        self.device = {"id": 1, "status": "running", "instance_id": "instance",
                       "resource_tag": "tag", "container_id": "a" * 64}
        storage = types.SimpleNamespace(connection=lambda: self.db,
            vault=types.SimpleNamespace(decrypt=lambda raw: raw),
            get_host=Mock(return_value={"devices": [self.device]}))
        self.control = types.SimpleNamespace(storage=storage,
            _identity_digest=digest, _terminal_identity_replay=Mock())
        self.call = types.MethodType(scope[renderer.METHOD], self.control)
        self.binding = {"device_id": 1, "instance_id": "instance", "resource_tag": "tag", "container_id": "a" * 64}
        self.request = signed({"schema": "dev.xenoid.native-identity-request/v1", "run_id": self.row["run_id"],
            "phase": "finalize", "operation_key": "run:iteration-16", "binding": self.binding,
            "native_transaction": "3" * 32, "target": {"stableDigest": "b" * 64},
            "context": {"scenario_sha256": hashlib.sha256(b"original scenario").hexdigest()}}, "request_sha256")
        self.proof = {"schema": "dev.xenoid.native-identity-pre-owner-handoff/v1",
            "original_run": self.row["run_id"], "original_iteration": 17, "original_state": "stopped",
            "original_config_sha256": "c" * 64, "operation_key": "run:iteration-17",
            "receipt_sha256": "d" * 64, "request_sha256": self.request["request_sha256"],
            "binding": self.binding, "worker": {"unit": "xenoid-panel-script@1.service", "pid": 0,
                "control_pid": 0, "active_state": "inactive", "sub_state": "dead"},
            "native_journal_sha256": None,
            "pre_owner": {"context_sha256": "e" * 64, "before_digest": "b" * 64,
                "active_operation_key": "run:iteration-16", "active_iteration": 16,
                "active_receipt_sha256": "f" * 64, "empty_directory_sha256": "0" * 64}}
        self.item = {k: self.row[k] for k in ("run_id", "device_id", "instance_id", "resource_tag", "script_id", "version")}
        self.item.update(state="stopped", iteration=17, identity_request=self.request)

    def accept(self, proof=None):
        value = copy.deepcopy(self.proof if proof is None else proof)
        value.pop("proof_sha256", None)
        item = {**self.item, "identity_terminal_handoff": signed(value, "proof_sha256")}
        self.call(self.row, item)
        return item

    def test_exact_pre_owner_proof_only_replays_committed_identity_readonly(self):
        item = self.accept()
        self.control._terminal_identity_replay.assert_called_once_with(self.row, item)
        self.assertEqual(self.db.execute("SELECT run_id,phase FROM device_script_runs ORDER BY run_id").fetchall()[1][1], "new")

    def test_existing_owner_and_ordinary_terminal_proofs_keep_their_shapes(self):
        for schema in ("dev.xenoid.native-identity-pre-request-handoff/v1", "dev.xenoid.native-identity-terminal-handoff/v1"):
            proof = copy.deepcopy(self.proof)
            pending = proof.pop("pre_owner")
            proof["schema"] = schema
            if "pre-request" in schema:
                pending.pop("empty_directory_sha256")
                proof["pre_request"] = {**pending, "owner_sha256": "4" * 64, "native_transaction": "5" * 32}
            else:
                proof["operation_key"] = self.request["operation_key"]
            with self.subTest(schema=schema):
                self.accept(proof)

    def test_pending_shape_native_journal_and_preceding_operation_are_exact(self):
        changes = [{"empty_directory_sha256": None}, {"empty_directory_sha256": "not-a-hash"},
                   {"active_operation_key": self.proof["operation_key"]}, {"active_iteration": 17},
                   {"active_iteration": True}, {"before_digest": "6" * 64},
                   {"owner_sha256": "7" * 64}, {"native_transaction": "8" * 32}]
        for change in changes:
            with self.subTest(change=change), self.assertRaisesRegex(Rejected, "Pre-owner"):
                proof = copy.deepcopy(self.proof)
                proof["pre_owner"].update(change)
                self.accept(proof)
        for key in ("empty_directory_sha256", "active_receipt_sha256"):
            proof = copy.deepcopy(self.proof)
            proof["pre_owner"].pop(key)
            with self.assertRaisesRegex(Rejected, "Pre-owner"):
                self.accept(proof)
        with self.assertRaisesRegex(Rejected, "Pre-owner"):
            self.accept({**self.proof, "native_journal_sha256": "9" * 64})

    def test_a_preceding_ledger_or_live_values_rejection_cannot_be_bypassed(self):
        self.control._terminal_identity_replay.side_effect = Rejected("ledger head changed")
        with self.assertRaisesRegex(Rejected, "ledger head changed"):
            self.accept()

    def test_live_worker_changed_successor_inventory_and_source_are_rejected(self):
        proof = copy.deepcopy(self.proof)
        proof["worker"]["pid"] = 123
        with self.assertRaisesRegex(Rejected, "not stopped"):
            self.accept(proof)
        self.db.execute("UPDATE device_script_runs SET desired='stop' WHERE is_current=1")
        self.db.commit()
        with self.assertRaisesRegex(Rejected, "queued successor changed"):
            self.accept()
        self.db.execute("UPDATE device_script_runs SET desired='run' WHERE is_current=1")
        self.db.commit()
        self.device["container_id"] = "0" * 64
        with self.assertRaisesRegex(Rejected, "inventory changed"):
            self.accept()
        self.device["container_id"] = self.binding["container_id"]
        self.db.execute("UPDATE device_script_versions SET source=? WHERE version=51", (b"replaced",))
        self.db.commit()
        with self.assertRaisesRegex(Rejected, "source changed"):
            self.accept()


class ControllerGeneration(unittest.TestCase):
    def test_exact_method_only_replacement_preserves_every_other_byte(self):
        raw = (ROOT / "tests/fixtures/controller-base-fc2dc143.py").read_bytes()
        tree = ast.parse(raw)
        old = renderer.method(tree)
        lines = raw.splitlines(keepends=True)
        with patch.object(renderer, "CONTROLLER", renderer.sha(raw)):
            result = renderer.render(raw)
        fresh = renderer.method(ast.parse(result))
        fresh_lines = result.splitlines(keepends=True)
        self.assertEqual(b"".join(lines[:old.lineno - 1]), b"".join(fresh_lines[:fresh.lineno - 1]))
        self.assertEqual(b"".join(lines[old.end_lineno:]), b"".join(fresh_lines[fresh.end_lineno:]))
        self.assertIn(b"native-identity-pre-owner-handoff/v1", result)
        with self.assertRaisesRegex(RuntimeError, "unsupported_controller"):
            renderer.render(raw)
        with patch.object(renderer, "CONTROLLER", renderer.sha(result)), self.assertRaisesRegex(RuntimeError, "handoff_method_changed"):
            renderer.render(result)


if __name__ == "__main__":
    unittest.main()
