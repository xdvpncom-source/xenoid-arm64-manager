"""Exercise the host boot checks with synthetic records and dry-run plans."""
import hashlib
import importlib.util
from itertools import permutations
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / "addons/boot-health/boot_health.py"
CID = "a" * 64
START = "2026-12-13T04:05:06.123456789Z"


def setUpModule():
    global health
    guard = patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected host command"))
    guard.start()
    unittest.addModuleCleanup(guard.stop)
    spec = importlib.util.spec_from_file_location("boot_health_under_test", SOURCE)
    health = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {spec.name: health}):
        spec.loader.exec_module(health)


def dry_run(action="restart"):
    return {
        "ok": True, "dryRun": True, "resumed": False,
        "plan": {
            "runtimeAction": action, "imageAction": "reuse-selected",
            "bootSeedAction": "none", "resolution": "complete",
            "deployComponents": [], "recreateReasons": [], "blockers": [],
            "artifactTargets": [], "identityAction": "inspect",
            "googleAction": "inspect", "protectionAction": "reconcile",
        },
    }


class PlanTest(unittest.TestCase):
    def test_only_the_expected_runtime_action_is_accepted(self):
        for action, other in (("restart", "reuse"), ("reuse", "restart")):
            with self.subTest(action=action):
                self.assertIs(health.valid_plan(dry_run(action), action), True)
                self.assertIs(health.valid_plan(dry_run(action), other), False)
        for action in ("start", "create", "recreate", "delete", "", None):
            with self.subTest(action=action):
                self.assertIs(health.valid_plan(dry_run(action), action), False)

    def test_requires_an_uninterrupted_successful_preview(self):
        for doc in (None, [], {}, {"plan": {}}, dict(dry_run(), plan=None)):
            with self.subTest(doc=doc):
                self.assertIs(health.valid_plan(doc, "restart"), False)
        for key, bad in (("ok", False), ("dryRun", False), ("resumed", True)):
            with self.subTest(field=key):
                doc = dry_run()
                doc[key] = bad
                self.assertIs(health.valid_plan(doc, "restart"), False)
                del doc[key]
                self.assertIs(health.valid_plan(doc, "restart"), False)

    def test_changes_or_unresolved_work_block_both_paths(self):
        for key, value in (
            ("imageAction", "build"), ("bootSeedAction", "replace"),
            ("resolution", "requires-artifacts"), ("deployComponents", ["daemon"]),
            ("recreateReasons", ["image_changed"]), ("blockers", ["pending"]),
            ("artifactTargets", ["runtime"]), ("identityAction", "regenerate"),
            ("googleAction", "reset"), ("protectionAction", "disable"),
        ):
            for action in ("restart", "reuse"):
                with self.subTest(field=key, action=action):
                    doc = dry_run(action)
                    doc["plan"][key] = value
                    self.assertIs(health.valid_plan(doc, action), False)


class GraphicsTest(unittest.TestCase):
    IMAGE = "sha256:" + "a" * 64
    V1 = "f2f5633126dd64d6506477bab006997e6cdffeb9c9d83fdbc48cb401718f823c"
    V2 = "931d437ff622ccc7bf3a44bc2d1f4c7023202f4dd2c426583e2e5d4b07b2608d"
    DS = "e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf"
    RELEASES = (V1, V2, DS)
    NEXT = "ea7915f5acc2feb7e9f3d2f01b0b13ece93fdb40cf234b2f4d14c34d7e83afe5"

    def receipt(self, key):
        source = SOURCE.parent.parent / "rootfs-graphics/cpu-pair/candidate.json"
        doc = json.loads(source.read_text())
        self.assertEqual(doc["id"], self.V1)
        if key in (self.V2, self.DS):
            row, = [r for r in doc["files"] if r["path"] == "vendor/lib64/hw/vulkan.lvp.so"]
            row.update(sha256=self.NEXT, bytes=11858080)
            if key == self.DS:
                delta = json.loads((source.parent.parent / "cpu-vulkan-ds/driver.json").read_text())
                self.assertEqual(row["sha256"], delta["originalSha256"])
                row.update(sha256=delta["candidateSha256"], bytes=11860528)
        return dict(patchId=key, baseImageId=self.IMAGE, files=doc["files"])

    def test_helper_matches_installer_pin(self):
        pin = SOURCE.with_suffix(".sha256").read_text().strip()
        self.assertEqual(hashlib.sha256(SOURCE.read_bytes()).hexdigest(), pin)

    def test_exact_v1_v2_and_ds_receipts_and_live_files(self):
        self.assertEqual(set(health.CPU_VULKAN), set(self.RELEASES))
        for key in self.RELEASES:
            receipt = self.receipt(key)
            actual = {r["path"]: r["sha256"] for r in receipt["files"]}
            drivers = health.approved_graphics(receipt, self.IMAGE)
            names = ["vendor/lib64/hw/vulkan.lvp.so", "vendor/lib64/libgallium_dri.so"]
            self.assertEqual(drivers, {name: actual[name] for name in names})
            raw = "\n".join(actual[name] + "  /" + name for name in names).encode()
            with patch.object(health, "run", return_value=raw) as cmd:
                health.verify_drivers(CID, drivers)
                cmd.assert_called_once_with("docker", "exec", "--user", "0:0", CID,
                                            "sha256sum", *("/" + n for n in names))

    def test_unknown_mixed_or_edited_selections_are_rejected(self):
        old, new = self.receipt(self.V1), self.receipt(self.V2)
        for bad in (None, {}, dict(old, patchId="0" * 64), dict(old, patchId=self.V2),
                    dict(new, patchId=self.V1), dict(old, baseImageId="other"),
                    dict(old, files=old["files"][:-1]), dict(new, files=[None] * 27)):
            with self.assertRaisesRegex(health.Refused, "unqualified-selection"):
                health.approved_graphics(bad, self.IMAGE)
        for key, other in permutations(self.RELEASES, 2):
            with self.assertRaisesRegex(health.Refused, "unqualified-selection"):
                health.approved_graphics(dict(self.receipt(key), patchId=other), self.IMAGE)
        for key in self.RELEASES:
            receipt = self.receipt(key)
            for row in receipt["files"]:
                with patch.dict(row, sha256="0" * 64), self.assertRaisesRegex(
                        health.Refused, "unqualified-selection"):
                    health.approved_graphics(receipt, self.IMAGE)

    def test_ds_requires_matching_image_and_complete_file_metadata(self):
        receipt = self.receipt(self.DS)
        with self.assertRaisesRegex(health.Refused, "unqualified-selection"):
            health.approved_graphics(receipt, "sha256:" + "b" * 64)
        vk, = [r for r in receipt["files"] if r["path"] == health.VULKAN]
        for edit in ({"mode": "0755"}, {"bytes": 11858080}, {"sha256": self.NEXT}):
            with patch.dict(vk, edit), self.assertRaisesRegex(health.Refused, "unqualified-selection"):
                health.approved_graphics(receipt, self.IMAGE)

    def test_missing_duplicated_or_wrong_live_driver_blocks_repair(self):
        approved = [health.approved_graphics(self.receipt(key), self.IMAGE) for key in self.RELEASES]
        for drivers, other in permutations(approved, 2):
            vk, dri = [sha + "  /" + name for name, sha in drivers.items()]
            wrong = vk.replace(drivers[health.VULKAN], other[health.VULKAN])
            changed = dri.replace(drivers[health.DRI], "0" * 64)
            for lines in ([], [vk], [vk, dri, dri], [vk, vk], [wrong, dri],
                          [vk, changed], [vk, dri + ".bak"], [dri, vk]):
                with patch.object(health, "run", return_value="\n".join(lines).encode()):
                    with self.assertRaisesRegex(health.Refused, "graphics-readback-failed"):
                        health.verify_drivers(CID, drivers)


class BootRecordTest(unittest.TestCase):
    def test_only_exact_start_of_the_same_running_container_is_current(self):
        record = {"containerId": CID, "startedAt": START}
        self.assertEqual(health.classify(record, CID, START, True), "current")
        later = "2026-12-13T04:05:06.123456790Z"
        self.assertEqual(health.classify(record, CID, later, True), "stale")
        self.assertEqual(health.classify(record, "b" * 64, START, True), "untracked")

    def test_unusable_records_do_not_authorize_recovery(self):
        for record in (None, [], "bad", {}, {"startedAt": START}, {"containerId": CID},
                       {"containerId": CID, "startedAt": ""},
                       {"containerId": CID, "startedAt": 17}):
            with self.subTest(record=record):
                self.assertEqual(health.classify(record, CID, START, True), "untracked")

    def test_stopped_devices_remain_stopped_even_with_a_record(self):
        for record in (None, {"containerId": CID, "startedAt": START}):
            with self.subTest(record=record):
                self.assertEqual(health.classify(record, CID, START, False), "stopped")


class SlotTest(unittest.TestCase):
    def test_canonical_positive_slots(self):
        for value in ("1", "10", "9" * 26):
            with self.subTest(value=value):
                self.assertEqual(health.parse_slot(value), value)

    def test_rejects_noncanonical_slots_and_multi_device_selectors(self):
        for value in ("", "0", "01", "-1", "+1", " 1", "1\n", "1.0", "1,2",
                      "all", "phone-1", "1\u06f2", "1" * 27, 1, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                health.parse_slot(value)


if __name__ == "__main__":
    unittest.main()
