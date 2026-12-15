"""Check nominal RAM reporting against isolated, temporary Fleet files."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
utility = runpy.run_path(str(ROOT / "addons/model-ram/xenoid-model-ram"))
report = utility["report"]


class ModelRamTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.registry = self.root / "registry.json"
        self.configs = self.root / "instances"
        self.leases = {"lease-" + n: {"instance_name": "phone-" + n} for n in ("10", "2", "1")}
        self.save_registry()
        for n, gib in ((10, 4), (2, 8), (1, 6)):
            self.path(n).parent.mkdir(parents=True, mode=0o700)
            self.save(n, {"totalBytes": gib << 30, "totalKiB": gib << 20})

    def path(self, n):
        return self.configs / f"phone-{n}" / "config.json"

    def save_registry(self):
        self.registry.write_text(json.dumps({"leases": self.leases}))
        self.registry.chmod(0o600)

    def save(self, n, memory, **extra):
        self.path(n).write_text(json.dumps({"cold_profile": {"memory": memory},
                                            "unrelated": "not-for-output", **extra}))
        self.path(n).chmod(0o600)

    def read(self, selector="all"):
        result = report(selector, self.registry, self.configs, os.getuid())
        self.assertEqual(result["source"], "cold_profile.memory")
        for private in (str(self.root), "not-for-output", "lease-"):
            self.assertNotIn(private, json.dumps(result))
        return result

    def test_numeric_order_and_no_writes(self):
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                    for p in self.root.rglob("*")}
        before = snapshot()
        result = self.read()
        self.assertIs(result["ok"], True)
        self.assertEqual(result["devices"], [{"id": n, "model_ram_bytes": gib << 30}
                                             for n, gib in ((1, 6), (2, 8), (10, 4))])
        self.assertEqual(before, snapshot())

    def test_host_limits_do_not_change_model(self):
        for cap in (2 << 30, 8 << 30):
            self.save(1, {"totalBytes": 6 << 30, "totalKiB": 6 << 20},
                      host_ram=cap * 2, extra_docker_args=["--memory", str(cap)])
            self.assertEqual(self.read("1")["devices"], [{"id": 1, "model_ram_bytes": 6 << 30}])

    def test_csv_ignores_unselected_missing_config(self):
        self.path(2).unlink()
        result = self.read("1,10")
        self.assertIs(result["ok"], True)
        self.assertEqual([item["id"] for item in result["devices"]], [1, 10])

    def test_invalid_selectors(self):
        for selector in ("", "0", "-1", "../1", "1,,2", "all,1", "01", "1,1", "1,2,1",
                         "configured,1", "1" * 27):
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                self.read(selector)

    def remove_instance(self, n):
        self.path(n).unlink()
        self.path(n).parent.rmdir()

    def test_configured_skips_only_missing_directories(self):
        self.remove_instance(2)
        configured = self.read("configured")
        self.assertTrue(configured["ok"])
        self.assertEqual(configured["unconfigured_ids"], [2])
        self.assertEqual([r["id"] for r in configured["devices"]], [1, 10])
        strict = self.read("all")
        self.assertFalse(strict["ok"])
        self.assertEqual(strict["unconfigured_ids"], [])
        self.assertEqual(strict["devices"][1]["id"], 2)
        self.assertIn("error", strict["devices"][1])
        self.path(1).unlink()
        self.path(10).write_text("{}")
        broken = self.read("configured")
        self.assertFalse(broken["ok"])
        self.assertEqual(broken["unconfigured_ids"], [2])
        self.assertEqual([r["id"] for r in broken["devices"] if "error" in r], [1, 10])

    def test_no_configured_devices(self):
        for n in (1, 2, 10):
            self.remove_instance(n)
        result = self.read("configured")
        self.assertFalse(result["ok"])
        self.assertEqual(result["devices"], [])
        self.assertEqual(result["unconfigured_ids"], [1, 2, 10])
        self.configs.rmdir()
        unavailable = self.read("configured")
        self.assertFalse(unavailable["ok"])
        self.assertEqual(unavailable["unconfigured_ids"], [])
        self.assertEqual(len(unavailable["devices"]), 3)
        self.assertTrue(all("error" in r for r in unavailable["devices"]))

    def test_empty_registry(self):
        self.leases.clear()
        self.save_registry()
        self.assertIs(self.read()["ok"], False)

    def test_duplicate_instance_names(self):
        self.leases["lease-extra"] = self.leases["lease-1"]
        self.save_registry()
        with self.assertRaises(ValueError):
            self.read()

    def test_duplicate_json_keys(self):
        self.path(1).write_text('{"cold_profile":{"memory":{'
                                '"totalKiB":1,"totalBytes":1024,"totalBytes":1024}}}')
        self.assertIn("error", self.read("1")["devices"][0])
        self.registry.write_text('{"leases":{},"leases":{}}')
        with self.assertRaises(ValueError):
            self.read("configured")

    def test_world_writable_inputs(self):
        self.path(1).chmod(0o606)
        result = self.read("configured")
        self.assertFalse(result["ok"])
        self.assertIn("error", result["devices"][0])
        self.assertEqual(result["unconfigured_ids"], [])
        self.registry.chmod(0o606)
        with self.assertRaises(ValueError):
            self.read()

    def test_missing_and_invalid_configs(self):
        self.path(1).unlink()
        self.path(2).write_text("not-for-output")
        result = self.read("1,2,3,10")
        self.assertIs(result["ok"], False)
        rows = {r["id"]: r for r in result["devices"]}
        for n in (1, 2, 3):
            self.assertEqual(set(rows[n]), {"id", "error"})
        self.assertEqual(rows[10]["model_ram_bytes"], 4 << 30)

    def test_invalid_units_and_types(self):
        for amount, kib in ((0, 0), (-1024, -1), ("1024", 1), (1024, True),
                            (1024.0, 1), (1025, 1), (2 << 30, 6 << 20)):
            with self.subTest(amount=amount, kib=kib):
                self.save(1, {"totalBytes": amount, "totalKiB": kib})
                result = self.read("1")
                self.assertIs(result["ok"], False)
                self.assertEqual(set(result["devices"][0]), {"id", "error"})

    def test_symlink_config(self):
        self.path(1).unlink()
        self.path(1).symlink_to(self.path(2))
        result = self.read("1")
        self.assertIs(result["ok"], False)
        self.assertIn("error", result["devices"][0])

    def cli(self, *args):
        def fixture_report(selector, registry, configs, owner):
            self.assertEqual((registry, configs, owner), (self.registry, self.configs, 0))
            return report(selector, registry, configs, os.getuid())

        main = utility["main"]
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(main.__globals__, REGISTRY=self.registry, CONFIGS=self.configs,
                        report=fixture_report), patch.object(sys, "argv", ["xenoid-model-ram", *args]):
            with redirect_stdout(out), redirect_stderr(err):
                code = main()
        return code, out.getvalue(), err.getvalue()

    def test_cli_text_json_and_exit_codes(self):
        self.remove_instance(2)
        self.assertEqual(self.cli("configured"), (
            0, "ID\tMODEL RAM (configured)\n1\t6 GiB\n10\t4 GiB\nNo instance directory for IDs 2\n", ""))
        for selector, status in (("configured", 0), ("all", 1), ("3", 1)):
            code, out, err = self.cli(selector, "--json")
            self.assertEqual((code, err), (status, ""))
            self.assertEqual(json.loads(out), self.read(selector))
        code, out, err = self.cli("1,1")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("Invalid device selection", err)
        self.assertNotIn(str(self.root), err)


if __name__ == "__main__":
    unittest.main()
