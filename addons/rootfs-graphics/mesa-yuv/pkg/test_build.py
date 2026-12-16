"""Run with DS_BASE=<DS candidate.json> DS_LIBS=<rebuilt directory> python3 -IB test_build.py."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(os.getenv("DS_BASE") and os.getenv("DS_LIBS"), "set DS_BASE and DS_LIBS")
class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(os.environ["DS_BASE"])
        self.libs = Path(os.environ["DS_LIBS"])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.out = self.tmp / "out"
        self.manifest = self.out / "candidate.json"

    def cli(self, *args, error=None):
        result = subprocess.run(
            [sys.executable, "-IB", Path(__file__).with_name("build.py"),
             "--base", self.base, "--libs", self.libs, *args], capture_output=True, text=True)
        if error is not None:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_roundtrip_exact_delta(self):
        self.out.mkdir()
        report = self.cli("--out", self.out)
        raw = self.manifest.read_bytes()
        self.assertEqual(report, self.cli("--verify", self.manifest))
        self.assertEqual(report["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(report["sha256"], "072829c9ffa10ef96f6db026ec3aa8b3b26d604f06f6dbd7217b915d3b3d01ef")
        previous, current = json.loads(self.base.read_bytes()), json.loads(raw)
        self.assertEqual(len(current["files"]), 27)
        self.assertEqual(current.pop("id"), report["id"])
        previous.pop("id")
        changed = set()
        for old, new in zip(previous["files"], current["files"]):
            if old != new:
                data = (self.libs / Path(old["path"]).name).read_bytes()
                old.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
                changed.add(old["path"])
        self.assertEqual(changed, {"vendor/lib64/egl/libEGL_mesa.so",
                                   "vendor/lib64/hw/vulkan.lvp.so", "vendor/lib64/libgallium_dri.so"})
        self.assertEqual(current, previous)

    def test_reject_modified_base(self):
        path = self.tmp / "base.json"
        path.write_bytes(self.base.read_bytes().rstrip())
        self.base = path
        self.cli("--out", self.out, error="unexpected DS manifest digest")
        self.assertFalse(self.out.exists())

    def test_reject_changed_or_missing_library(self):
        self.libs = Path(shutil.copytree(self.libs, self.tmp / "copies"))
        path = self.libs / "libEGL_mesa.so"
        original = path.read_bytes()
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        self.cli("--out", self.out, error="size or digest mismatch")
        path.write_bytes(original[:-1])
        self.cli("--out", self.out, error="size or digest mismatch")
        path.unlink()
        self.cli("--out", self.out, error="expected exactly three")
        self.assertFalse(self.out.exists())

    def test_verify_and_build_never_overwrite(self):
        self.cli("--out", self.out)
        altered = self.manifest.read_bytes().rstrip()
        self.manifest.write_bytes(altered)
        self.cli("--verify", self.manifest, error="candidate differs")
        self.cli("--out", self.out, error="output directory must be empty")
        self.assertEqual(self.manifest.read_bytes(), altered)


if __name__ == "__main__":
    unittest.main()
