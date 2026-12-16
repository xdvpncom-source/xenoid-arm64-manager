"""Offline checks for the DS parent and Mesa YUV host. No Git or host commands."""
import hashlib
import json
import os
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


MODULE = Path(__file__).resolve().parents[1] / "addons/panel-bootstrap/host.py"
spec = importlib.util.spec_from_file_location("panel_ds_host", MODULE)
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)

STATUS = {
    "changed": False,
    "default": "ds",
    "existingInstancesChanged": False,
    "futureInstancesOnly": True,
    "ok": True,
    "patchId": "e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf",
    "phase": "complete",
    "rollbackAvailable": True,
    "staged": True,
    "stoppedDefaultSelectionsChanged": 0,
    "stoppedInheritors": 0,
}
YUV_STATUS = dict(STATUS, default="yuv",
                  patchId="0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2")


class InstalledStatus(unittest.TestCase):
    def test_partial_reader_restore_blocks_panel_reentry(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(host, "read", side_effect=lambda p, **kw: p.read_bytes()):
            root = Path(tmp)
            host.verify_readers(root)
            plan = root / "reader-plan.json"
            done = root / "complete.json"
            plan.write_bytes(b"first")
            with self.assertRaisesRegex(RuntimeError, "reader_recovery_required"):
                host.verify_readers(root)
            done.write_text(json.dumps({"readerPlanSha256": hashlib.sha256(plan.read_bytes()).hexdigest()}))
            host.verify_readers(root)
            plan.write_bytes(b"second")
            with self.assertRaisesRegex(RuntimeError, "reader_recovery_required"):
                host.verify_readers(root)
            plan.unlink()
            with self.assertRaisesRegex(RuntimeError, "reader_recovery_required"):
                host.verify_readers(root)

    def test_exact_generation_required(self):
        self.assertIsNone(host.verify_status(YUV_STATUS, "yuv"))
        for selected, other in (("yuv", STATUS), ("ds", YUV_STATUS)):
            for value in (other, dict(other, default=selected)):
                with self.subTest(selected=selected), self.assertRaises(RuntimeError):
                    host.verify_status(value, selected)
        with self.assertRaises(RuntimeError):
            host.verify_status(YUV_STATUS, "unknown")

    def test_yuv_rejects_partial_or_mutating_status(self):
        for key in YUV_STATUS:
            row = YUV_STATUS.copy()
            del row[key]
            with self.subTest(missing=key), self.assertRaises(RuntimeError):
                host.verify_status(row, "yuv")
        for change in (dict(staged=False), dict(phase="prepared"), dict(changed=True),
                       dict(existingInstancesChanged=True), dict(rollbackAvailable=1),
                       dict(stoppedInheritors=False), dict(stoppedDefaultSelectionsChanged=True)):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                host.verify_status({**YUV_STATUS, **change}, "yuv")

    def test_exact_status_and_additional_diagnostics(self):
        for extra in ({}, {"diagnostics": {"version": 1}}):
            result = {**STATUS, **extra}
            self.assertIsNone(host.verify_status(result))
            self.assertEqual(result, {**STATUS, **extra})

    def test_object_required(self):
        for value in (None, False, [], "complete"):
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                host.verify_status(value)

    def test_each_field_is_required(self):
        for key in STATUS:
            result = STATUS.copy()
            del result[key]
            with self.subTest(missing=key), self.assertRaises(RuntimeError):
                host.verify_status(result)

    def test_wrong_values_and_json_types_are_refused(self):
        wrong = {"default": "v2", "phase": "pending", "patchId": "0" * 64}
        for key, expected in STATUS.items():
            if type(expected) is bool:
                # JSON booleans and numbers compare equal in Python.
                variants = (not expected, int(expected), str(expected).lower())
            elif type(expected) is int:
                variants = (1, -1, False, 0.0, "0")
            else:
                variants = (wrong[key], [expected])
            for value in (*variants, None):
                with self.subTest(field=key, value=value), self.assertRaises(RuntimeError):
                    host.verify_status({**STATUS, key: value})


class InstalledTree(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "upstream"
        (self.root / "src").mkdir(parents=True)
        self.rows = []
        for i in range(128):
            name = f"src/file-{i}.txt"
            body = f"source {i}\n".encode()
            file = self.root / name
            file.write_bytes(body)
            file.chmod(0o644)
            self.rows.append({"path": name, "bytes": len(body), "mode": "0644",
                              "sha256": hashlib.sha256(body).hexdigest()})
        self.head = "a" * 40
        self.manifest = {"upstream_revision": self.head, "files": self.rows}
        self.changed = b"src/file-0.txt\0src/file-127.txt\0"
        self.first = self.root / self.rows[0]["path"]
        for mock in (patch.object(host, "git", side_effect=self.git),
                     patch("subprocess.Popen", side_effect=AssertionError("real subprocess"))):
            mock.start()
            self.addCleanup(mock.stop)

    def git(self, upstream, *args):
        self.assertEqual(upstream, self.root)
        if args == ("rev-parse", "HEAD"):
            return (self.head + "\n").encode()
        self.assertEqual(args, ("diff", "--name-only", "-z", "HEAD", "--"))
        return self.changed

    def verify(self):
        return host.verify_tree(self.root, self.manifest)

    def test_valid_tree_is_read_only_with_or_without_tracked_edits(self):
        def snapshot():
            return {p: (s.st_ino, s.st_size, s.st_mode, s.st_ctime_ns, s.st_mtime_ns)
                    for p in self.root.rglob("*") for s in (p.lstat(),)}

        before = snapshot()
        self.assertIsNone(self.verify())
        self.changed = b""
        self.assertIsNone(self.verify())
        self.assertEqual(before, snapshot())

    def test_wrong_base_revision(self):
        self.head = "b" * 40
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_extra_tracked_edit_is_preserved_and_refused(self):
        other = self.root / "unlisted.txt"
        other.write_bytes(b"retain me")
        other.chmod(0o644)
        self.changed += b"unlisted.txt\0"
        with self.assertRaises(RuntimeError):
            self.verify()
        self.assertEqual(other.read_bytes(), b"retain me")

    def test_manifest_count_and_duplicate_paths(self):
        self.changed = b""
        extra = self.root / "src/extra.txt"
        extra.write_bytes(self.first.read_bytes())
        extra.chmod(0o644)
        for rows in (self.rows[:-1], self.rows + [{**self.rows[0], "path": "src/extra.txt"}],
                     self.rows[:-2] + [self.rows[-1], self.rows[-1].copy()]):
            with self.subTest(count=len(rows)), self.assertRaises(RuntimeError):
                host.verify_tree(self.root, {**self.manifest, "files": rows})

    def test_invalid_row_metadata(self):
        self.changed = b""
        for key, value in (("bytes", 1), ("mode", "0755"), ("sha256", "0" * 64), ("sha256", None),
                           ("path", "src/../src/file-0.txt"), ("path", str(self.first))):
            row = {**self.rows[0], key: value}
            with self.subTest(field=key, value=value), self.assertRaises(RuntimeError):
                host.verify_tree(self.root, {**self.manifest, "files": [row, *self.rows[1:]]})

    def test_same_size_content_change_even_when_git_reports_clean(self):
        self.changed = b""
        self.first.write_bytes(b"edited 0\n")
        self.assertEqual(self.first.stat().st_size, self.rows[0]["bytes"])
        with self.assertRaises(RuntimeError):
            self.verify()
        self.assertEqual(self.first.read_bytes(), b"edited 0\n")

    def test_changed_permissions(self):
        self.first.chmod(0o755)
        with self.assertRaises(RuntimeError):
            self.verify()
        self.assertEqual(self.first.stat().st_mode & 0o777, 0o755)

    def test_hardlink_is_not_a_private_source_file(self):
        other = self.root / "saved.txt"
        os.link(self.first, other)
        with self.assertRaises(RuntimeError):
            self.verify()
        self.assertTrue(self.first.samefile(other))

    def test_missing_file_and_symlink_to_original(self):
        saved = self.first.rename(self.root / "saved.txt")
        with self.assertRaises(RuntimeError):
            self.verify()
        self.first.symlink_to(saved)
        with self.assertRaises(RuntimeError):
            self.verify()
        self.assertTrue(self.first.is_symlink())


if __name__ == "__main__":
    unittest.main()
