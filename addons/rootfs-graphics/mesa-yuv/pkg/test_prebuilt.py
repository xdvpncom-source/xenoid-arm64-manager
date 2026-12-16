"""Use DS_PREBUILT to point to a flat or vendor-tree DS fixture."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
API = runpy.run_path(str(HERE / "prebuilt.py"))


class PrebuiltTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / "output"
        self.script = HERE / "prebuilt.py"
        self.src = Path(os.environ["DS_PREBUILT"]) if os.getenv("DS_PREBUILT") else None

    def run_cli(self, source, error=None):
        result = subprocess.run([sys.executable, "-IB", self.script, "--ds", source, "--out", self.out],
                                capture_output=True, text=True)
        if error is not None:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_exact_delta_inventory(self):
        files = HERE / "deltas"
        expected = {Path(p).name + ".bsdiff" for p in API["INPUTS"]}
        self.assertEqual({f.name for f in files.iterdir()}, expected)
        for path, (_, _, size, sha) in API["INPUTS"].items():
            data = (files / (Path(path).name + ".bsdiff")).read_bytes()
            self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (size, sha))
            self.assertEqual(data[:8], b"BSDIFF40")

    def test_existing_directory_untouched(self):
        self.out.mkdir()
        self.run_cli(self.root, error="output must be a new directory")
        marker = self.out / "libEGL_mesa.so"
        marker.write_bytes(b"keep")
        self.run_cli(self.root, error="output must be a new directory")
        self.assertEqual(marker.read_bytes(), b"keep")

    def test_wrong_source(self):
        src = self.root / "wrong"
        src.mkdir()
        (src / "libEGL_mesa.so").write_bytes(bytes(327624))
        self.run_cli(src, error="size or digest mismatch: libEGL_mesa.so")
        self.assertFalse(self.out.exists())

    def source(self, path):
        if self.src is None:
            self.skipTest("set DS_PREBUILT to test real DS inputs")
        flat = self.src / Path(path).name
        return flat if flat.is_file() else self.src / path

    def test_reconstruct_both_layouts(self):
        manifest = json.loads((HERE / "candidate.json").read_bytes())
        expected = {Path(r["path"]).name: r["sha256"] for r in manifest["files"]
                    if r["path"] in API["INPUTS"]}
        self.assertEqual(len(expected), 3)
        for layout in ("flat", "tree"):
            src = self.root / layout
            for path in API["INPUTS"]:
                dest = src / (Path(path).name if layout == "flat" else path)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.source(path), dest)
            self.out = self.root / (layout + "-out")
            report = self.run_cli(src)
            self.assertEqual(report, {"id": manifest["id"], "libraries": expected})
            observed = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.out.iterdir()}
            self.assertEqual(observed, expected)
            self.run_cli(src, error="output must be a new directory")

    def test_reject_damaged_patch_before_output(self):
        self.source(next(iter(API["INPUTS"])))
        package = self.root / "package"
        package.mkdir()
        self.script = package / "prebuilt.py"
        shutil.copyfile(HERE / "prebuilt.py", self.script)
        shutil.copyfile(HERE / "candidate.json", package / "candidate.json")
        shutil.copytree(HERE / "deltas", package / "deltas")
        patch = package / "deltas/libgallium_dri.so.bsdiff"
        data = bytearray(patch.read_bytes())
        data[-1] ^= 1
        patch.write_bytes(data)
        self.run_cli(self.src, error="size or digest mismatch: libgallium_dri.so.bsdiff")
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
