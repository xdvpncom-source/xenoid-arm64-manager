"""Offline Vulkan public probe controls. These tests make no device or network calls."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest


QA = Path(__file__).resolve().parents[1] / "addons" / "rootfs-graphics" / "cpu-vulkan-qa"


def module(name):
    spec = importlib.util.spec_from_file_location("cpu_qa_" + name, QA / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


verify = module("verify")
build = module("build")
sources = module("build_sources")


def capture(version):
    # Synthetic expected records are unit-test data only.
    return {"beforeSha256": verify.DRIVERS[version], "afterSha256": verify.DRIVERS[version],
            "probes": copy.deepcopy(verify.expected(version))}


class CaptureCases(unittest.TestCase):
    def test_candidate(self):
        actual = verify.verify_capture("v2", capture("v2"))
        self.assertTrue(actual["controlMatched"])
        self.assertTrue(actual["candidatePassed"])

    def test_rollback_is_a_negative_control(self):
        data = capture("v1")
        self.assertEqual(data["probes"]["layout"]["exit"], 3)
        self.assertEqual(data["probes"]["transfer"]["exit"], 77)
        self.assertEqual(data["probes"]["attachments"]["exit"], 77)
        actual = verify.verify_capture("v1", data)
        self.assertTrue(actual["controlMatched"])
        self.assertFalse(actual["candidatePassed"])

    def test_mixed_versions_rejected(self):
        for version, other in [("v1", "v2"), ("v2", "v1")]:
            for key in ["beforeSha256", "afterSha256", "probes"]:
                data = capture(version)
                data[key] = capture(other)[key]
                with self.subTest(version=version, field=key), self.assertRaises(ValueError):
                    verify.verify_capture(version, data)

    def test_missing_or_extra_evidence_rejected(self):
        for version in verify.DRIVERS:
            for name in verify.expected(version):
                data = capture(version)
                del data["probes"][name]
                with self.subTest(version=version, missing=name), self.assertRaises(ValueError):
                    verify.verify_capture(version, data)
        for key in ["extra", "metadata"]:
            data = capture("v2")
            data[key] = "unexpected"
            with self.assertRaises(ValueError):
                verify.verify_capture("v2", data)

    def test_each_control_field_is_required(self):
        for version in verify.DRIVERS:
            for name, row in verify.expected(version).items():
                for field in row["result"]:
                    data = capture(version)
                    del data["probes"][name]["result"][field]
                    with self.subTest(version=version, name=name, field=field), self.assertRaises(ValueError):
                        verify.verify_capture(version, data)

    def test_drift_and_partial_tests_fail(self):
        mutations = [
            ("layout", "outOfBounds", 1), ("layout", "layoutChangesAfterBind", 1),
            ("layout", "extQueries", 0), ("layout", "verifiedBytes", 0), ("layout", "overlaps", 1),
            ("transfer", "fixedRate", True), ("transfer", "fences", 55), ("transfer", "nonzeroLayerChecks", 0),
            ("attachments", "msaa4Resolves", 0), ("attachments", "checkedPixels", 7083),
            ("astc", "formats", 41), ("astc", "rgb9e5SuitePixels", 0), ("astc", "hdrPixels", 0),
            ("subpass", "statusChecks", 47), ("subpass", "paths", 1),
            ("ahb", "verifiedPixels", 255), ("ahb", "extLayout", False),
            ("ahb", "bound", False), ("ahb", "status", "unsupported"), ("ahb", "fence", False),
        ]
        for name, field, value in mutations:
            data = capture("v2")
            data["probes"][name]["result"][field] = value
            with self.subTest(probe=name, field=field), self.assertRaises(ValueError):
                verify.verify_capture("v2", data)

    def test_wrong_interface_status_and_json_types_fail(self):
        for name in verify.expected("v2"):
            for key, value in [("interface", "other"), ("passed", 1), ("passed", False)]:
                data = capture("v2")
                data["probes"][name]["result"][key] = value
                with self.assertRaises(ValueError):
                    verify.verify_capture("v2", data)
            for code in (False, 0.0, 1, 3, 77, 124):
                data = capture("v2")
                data["probes"][name]["exit"] = code
                with self.assertRaises(ValueError):
                    verify.verify_capture("v2", data)

    def test_duplicate_keys_bad_numbers_multiple_documents(self):
        raw = json.dumps(capture("v2"))
        self.assertEqual(verify.strict_json(raw), capture("v2"))
        for invalid in [raw + raw, '{"q":1,"q":2}', '{"x":NaN}', '[Infinity]', '{"k":{"x":1,"x":2}}']:
            with self.assertRaises(ValueError):
                verify.strict_json(invalid)


class Distribution(unittest.TestCase):
    def test_archive_is_deterministic(self):
        self.assertEqual(build.archive({"a": b"x", "b": b"y"}), build.archive({"b": b"y", "a": b"x"}))

    def test_public_loader_only_and_no_identifiers(self):
        files = sorted(QA.glob("*.c"))
        self.assertEqual({p.stem for p in files}, set(verify.expected("v2")))
        for file in files:
            text = file.read_text()
            self.assertEqual(text.count('dlopen("libvulkan.so"'), 1)
            self.assertIn('dlsym(lib,"vkGetInstanceProcAddr")', text)
            self.assertIn('if(argc!=1) return 64;', text)
            for forbidden in ("vk_icd", "argv[", "deviceName", "deviceID", "vendorID", "pipelineCacheUUID",
                              "pDeviceUUID", "AHardwareBuffer_getNativeHandle", "AHardwareBuffer_lock"):
                self.assertNotIn(forbidden, text)

    def test_ahb_layout_order_and_mapping(self):
        text = (QA / "ahb.c").read_text()
        steps = ["AHardwareBuffer_isSupported(", "AHardwareBuffer_allocate(",
                 "vkGetAndroidHardwareBufferPropertiesANDROID(", "vkCreateImage(",
                 "vkAllocateMemory(device,&image_mem", "vkBindImageMemory(", "vkGetImageSubresourceLayout(",
                 "vkGetImageSubresourceLayout2EXT(", "vkMapMemory(device,bmem", "vkCmdClearColorImage(",
                 "vkCmdCopyImageToBuffer(", "vkWaitForFences(", "memcmp(data+GUARD"]
        indices = [text.index(step) for step in steps]
        self.assertEqual(indices, sorted(indices))
        self.assertEqual(text.count("vkMapMemory("), 1)
        self.assertNotIn("vkGetImageMemoryRequirements(", text)

    def test_known_patch_hashes(self):
        self.assertEqual(len(sources.PATCHES), 2)
        for filename, digest in sources.PATCHES.items():
            raw = (QA / "patches" / filename).read_bytes()
            self.assertEqual(verify.digest(raw), digest)
        self.assertEqual(sources.DRIVER, verify.DRIVERS["v2"])

    def test_collection_syntax(self):
        subprocess.run(["sh", "-n", str(QA / "collect.sh")], check=True)
        collector = (QA / "collect.sh").read_text()
        for name in verify.expected("v2"):
            self.assertIn('digest ./' + name, collector)
        self.assertNotIn("eval ", collector)


if __name__ == "__main__":
    unittest.main()
