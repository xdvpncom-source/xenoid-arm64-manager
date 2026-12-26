"""Build and deploy the preview update in isolated temporary directories."""
import ast
from contextlib import closing
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import tempfile


ADDON = Path(__file__).resolve().parents[1] / "addons/light-preview"


def load(name):
    spec = importlib.util.spec_from_file_location("preview_update_" + name, ADDON / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("build")
deployer = load("deploy")
sha = lambda raw: hashlib.sha256(raw).hexdigest()


class PreviewDeploymentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.panel = self.root / "panel"
        self.panel.mkdir()
        self.addon = self.root / "addon"
        self.addon.mkdir()
        self.stage = self.root / "bundle"
        self.originals = {
            "controller.py": (
                "import ipaddress\n"
                "from live_preview import preview\n"
                "CAPTURE = 'original full resolution pipeline'\n"
                "class Controller:\n"
                "    def __init__(self):\n"
                "        self.shots = threading.BoundedSemaphore(6)\n"
                "    def untouched(self):\n"
                "        return 'original'\n"
                "    def capture(self, host_id, device_id):\n"
                "        ssh = self.ssh\n"
                "        container_id, instance_id, resource_tag, name = self.identity\n"
                '        return ssh.root(["bash", "-c", CAPTURE, "fleet-frame", container_id, instance_id, resource_tag, name],\n'
                '                        timeout=15, capture=8_000_000)\n'
            ).encode(),
            "preview_capture.py": b"OLD_EDGE = 480\n",
            "preview_remote.py": b"OLD_EDGE = 640\n",
            "static/index.html": (
                '<html><script src="/' + builder.APP + '"></script>'
                '<script src="/' + builder.GRID + '"></script>'
                '<p>هر دستگاه یک تصویر در هر ۵ ثانیه</p></html>\n').encode(),
        }
        self.dependencies = {
            builder.APP: (
                "const FRAME_HOSTS_IN_PARALLEL = 6;\n"
                "const description = 'تصویر همهٔ دستگاه‌ها با فاصلهٔ ۵ ثانیه برای هر دستگاه';\n"
                "function schedule(context) { setTimeout(() => takeScreenRound(context), 2500); }\n"
            ).encode(),
            builder.GRID: b"const OLD_INTERVAL = 5000;\n",
            "live_preview.py": b"def preview():\n    pass\n",
        }
        self.new_capture = b"MAX_EDGE = 320\n"
        self.new_remote = b"def capture(*args):\n    pass\n"
        self.new_grid = b"const INTERVAL_MS = 10000; const MAX_BATCHES = 4;\n"
        for name, raw in {**self.originals, **self.dependencies}.items():
            path = self.panel / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
            path.chmod(0o644)
        for name, raw in {"preview_capture.py": self.new_capture,
                          "preview_remote.py": self.new_remote,
                          "live-grid.js": self.new_grid,
                          "deploy.py": (ADDON / "deploy.py").read_bytes()}.items():
            (self.addon / name).write_bytes(raw)
        self.enterContext(patch.object(builder, "ROOT", self.addon))
        self.enterContext(patch.object(builder, "BASELINE", {n:sha(r) for n,r in self.originals.items()}))
        self.enterContext(patch.object(builder, "DEPENDENCIES", {n:sha(r) for n,r in self.dependencies.items()}))
        self.database = self.root / "fleet.sqlite3"
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("create table jobs(status text)")
            db.commit()
        self.enterContext(patch.object(deployer, "CURRENT", self.panel))
        self.enterContext(patch.object(deployer, "DATABASE", self.database))
        self.enterContext(patch.object(deployer, "STAGE", self.stage))
        self.service = self.enterContext(patch.object(deployer, "service"))
        self.health = self.enterContext(patch.object(deployer, "health"))
        self.manifest = builder.build(self.panel, self.stage)

    def assert_original(self):
        for name, raw in self.originals.items():
            self.assertEqual((self.panel / name).read_bytes(), raw)
        for name, raw in self.dependencies.items():
            self.assertEqual((self.panel / name).read_bytes(), raw)

    def queue_job(self):
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("insert into jobs values ('running')")
            db.commit()

    def test_controller_captures_raw_reduced_png_and_keeps_unrelated_method(self):
        source = (self.stage / "controller.py").read_text()
        tree = ast.parse(source)
        self.assertFalse(any(isinstance(n, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "CAPTURE" for t in n.targets) for n in tree.body))
        self.assertIn("from live_preview import preview, REMOTE, CONVERTER", source)
        self.assertIn("self.shots = threading.BoundedSemaphore(4)", source)
        controller = next(n for n in tree.body if isinstance(n, ast.ClassDef))
        untouched = next(n for n in controller.body if isinstance(n, ast.FunctionDef) and n.name == "untouched")
        self.assertEqual(ast.literal_eval(untouched.body[0].value), "original")
        capture = next(n for n in controller.body if isinstance(n, ast.FunctionDef) and n.name == "capture")
        namespace = {"json": json, "REMOTE": "remote fixture", "CONVERTER": "converter fixture"}
        exec(compile(ast.Module(body=[capture], type_ignores=[]), "controller.py", "exec"), namespace)
        calls = []
        def root(args, **kwargs):
            calls.append((args, kwargs))
            return "captured"
        instance = SimpleNamespace(ssh=SimpleNamespace(root=root), identity=("container", "instance", "tag", "phone-2"))
        self.assertEqual(namespace["capture"](instance, 3, 2), "captured")
        args, kwargs = calls[0]
        self.assertEqual(args, ["python3", "-B", "-c", "remote fixture"])
        self.assertEqual((kwargs["timeout"], kwargs["capture"]), (25, 1_000_000))
        request = json.loads(kwargs["stdin"])
        self.assertEqual(request["max_edge"], 480)
        self.assertTrue(request["single_png"])
        self.assertEqual(request["devices"], [{"device_id": 2, "container_id": "container",
                                             "instance_id": "instance", "resource_tag": "tag"}])

    def test_generated_assets_and_index_use_new_content_hashes(self):
        self.assertEqual(len(self.manifest["target"]), 6)
        index = (self.stage / "static/index.html").read_text()
        for name, digest in self.manifest["target"].items():
            self.assertEqual(sha((self.stage / name).read_bytes()), digest)
            if name.startswith("static/live-"):
                self.assertTrue(name.endswith(digest[:16] + ".js"))
                self.assertIn('/' + name, index)
        self.assertNotIn('/' + builder.APP, index)
        self.assertNotIn('/' + builder.GRID, index)
        self.assertIn("هر دستگاه یک تصویر سبک در هر ۱۰ ثانیه", index)
        self.assertNotIn("هر ۵ ثانیه", index)
        app = next(n for n in self.manifest["target"] if n.startswith("static/live-app-"))
        text = (self.stage / app).read_text()
        self.assertIn("const FRAME_HOSTS_IN_PARALLEL = 4;", text)
        self.assertIn("فاصلهٔ ۱۰ ثانیه", text)
        self.assertIn("setTimeout(() => takeScreenRound(context), 5000)", text)
        grid = next(n for n in self.manifest["target"] if n.startswith("static/live-grid-"))
        self.assertEqual((self.stage / grid).read_bytes(), self.new_grid)

    def test_build_rejects_unreviewed_source_or_dependencies(self):
        for name in ("controller.py", builder.APP, "live_preview.py"):
            with self.subTest(name=name):
                path = self.panel / name
                before = path.read_bytes()
                try:
                    path.write_bytes(before + b"\n# changed\n")
                    with self.assertRaisesRegex(ValueError, "Unsupported panel"):
                        builder.build(self.panel, self.root / "not-created")
                    self.assertFalse((self.root / "not-created").exists())
                finally:
                    path.write_bytes(before)

    def test_build_rejects_missing_replacement_anchor_before_publication(self):
        name = "controller.py"
        before = (self.panel / name).read_bytes()
        changed = before.replace(b"import ipaddress", b"import platform")
        (self.panel / name).write_bytes(changed)
        hashes = {n:sha(r) for n,r in self.originals.items()}
        hashes[name] = sha(changed)
        with patch.object(builder, "BASELINE", hashes):
            with self.assertRaisesRegex(ValueError, "reviewed panel source changed"):
                builder.build(self.panel, self.root / "not-created")
        self.assertFalse((self.root / "not-created").exists())

    def test_check_is_read_only(self):
        result = deployer.deploy("check")
        self.assertEqual((result["ok"], result["installed"], result["busy"]), (True, False, False))
        self.assert_original()
        self.service.assert_not_called()
        self.assertFalse(list(self.panel.glob(".light-preview-*")))

    def test_apply_and_rollback_preserve_nested_static_backup_and_are_idempotent(self):
        result = deployer.deploy("apply")
        self.assertTrue(result["installed"])
        history = Path(result["backup"])
        for name, raw in self.originals.items():
            self.assertEqual((history / name).read_bytes(), raw)
        for name, digest in self.manifest["target"].items():
            self.assertEqual(sha((self.panel / name).read_bytes()), digest)
        self.assertTrue(deployer.deploy("check")["installed"])
        self.assertFalse(deployer.deploy("apply")["changed"])
        self.assertFalse(deployer.deploy("rollback")["installed"])
        self.assertFalse(deployer.deploy("rollback")["changed"])
        self.assert_original()
        self.assertEqual([x.args[0] for x in self.service.call_args_list], ["stop", "start", "stop", "start"])

    def test_busy_controller_refuses_update_without_writes(self):
        self.queue_job()
        self.assertTrue(deployer.deploy("check")["busy"])
        with self.assertRaisesRegex(RuntimeError, "active controller job"):
            deployer.deploy("apply")
        self.assert_original()
        self.service.assert_not_called()
        self.assertFalse(list(self.panel.glob(".light-preview-*")))

    def test_corrupted_payload_is_rejected_before_service_stop(self):
        (self.stage / "preview_capture.py").write_bytes(b"corrupt = True\n")
        with self.assertRaisesRegex(RuntimeError, "payload mismatch"):
            deployer.deploy("apply")
        self.assert_original()
        self.service.assert_not_called()

    def test_changed_dependency_is_preserved_and_update_is_rejected(self):
        changed = b"# external edit\n"
        path = self.panel / "live_preview.py"
        path.write_bytes(changed)
        with self.assertRaisesRegex(RuntimeError, "dependencies changed"):
            deployer.deploy("apply")
        self.assertEqual(path.read_bytes(), changed)
        self.service.assert_not_called()

    def test_health_failure_restores_all_originals_and_starts_service(self):
        self.health.side_effect = RuntimeError("test health failure")
        with self.assertRaisesRegex(RuntimeError, "test health failure"):
            deployer.deploy("apply")
        self.assert_original()
        self.assertEqual([x.args[0] for x in self.service.call_args_list], ["stop", "start", "stop", "start"])

    def test_source_change_during_stop_is_not_overwritten(self):
        changed = self.originals["controller.py"] + b"\n# concurrent edit\n"
        def service(action):
            if action == "stop":
                (self.panel / "controller.py").write_bytes(changed)
        self.service.side_effect = service
        with self.assertRaisesRegex(RuntimeError, "source changed while stopping"):
            deployer.deploy("apply")
        self.assertEqual((self.panel / "controller.py").read_bytes(), changed)
        for name, raw in self.originals.items():
            if name != "controller.py":
                self.assertEqual((self.panel / name).read_bytes(), raw)
        self.assertEqual([x.args[0] for x in self.service.call_args_list], ["stop", "start"])

    def test_new_job_during_stop_prevents_publication(self):
        self.service.side_effect = lambda action: self.queue_job() if action == "stop" else None
        with self.assertRaisesRegex(RuntimeError, "Controller changed while stopping"):
            deployer.deploy("apply")
        self.assert_original()
        self.assertEqual([x.args[0] for x in self.service.call_args_list], ["stop", "start"])


if __name__ == "__main__":
    unittest.main()
