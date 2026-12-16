"""Offline synthetic ownership chain. Run with MANAGER_ROOT, DS_BASE and DS_LIBS.

The initial sidecar and handoff are synthetic records. The published v2, DS
and YUV transactions install and restore real files in temporary directories.
The cold fixture simulates detached images, mounts and atomic exchanges.
"""
from contextlib import nullcontext
import importlib.util
import os
from pathlib import Path
import runpy
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

here = Path(__file__).resolve().parent
module = importlib.util.spec_from_file_location("legacy_yuv", here / "migration.py")
y = importlib.util.module_from_spec(module)
module.loader.exec_module(y)
fixture = SimpleNamespace(**runpy.run_path(str(here.parent / "cold/test_migration.py")))
ds, v2 = y.ds, y.ds.v2


class Production(unittest.TestCase):
    def test_published_candidate(self):
        g = fixture.native()
        base = g._decode(fixture.DS_BASE.read_bytes())
        self.assertEqual(ds.NEW_ID, y.OLD_ID)
        change = y.candidate(g, base)
        paths = {a["path"] for a, b in zip(base["files"], change["files"]) if a != b}
        self.assertEqual(paths, set(y.LIBRARIES))
        for path, (_, _, size, sha) in y.LIBRARIES.items():
            raw = (Path(os.environ["DS_LIBS"]) / Path(path).name).read_bytes()
            self.assertEqual((len(raw), y.digest(raw)), (size, sha))


class Chain(unittest.TestCase):
    def setUp(self):
        f = self.f = fixture.Transactions()
        self.addCleanup(f.doCleanups)
        f.setUp()
        g = self.g = f.g
        ops = Path(f.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.handoff, self.vop, self.dop, self.op = (ops / name for name in ("handoff", "v2", "ds", "yuv"))
        self.common = (g, f.root, f.state)
        for m in (v2, ds, y):
            f.stack.enter_context(patch.multiple(m, OWNER=f.owner.parent, _exchange=fixture.swap,
                                  _private=lambda: None, _attrs=lambda p: {},
                                  _mounted=lambda *a: nullcontext(f.disk)))
        f.stack.enter_context(patch.multiple(y, OLD_ID=f.prior["id"], NEW_ID=f.next["id"],
                                              LIBRARIES=fixture.m.LIBRARIES))
        self.rows = {r["path"]: r for r in f.prior["files"]}

        def predecessor(tag):
            data = tag.encode()
            spec = fixture.descriptor(g, f.prior, [
                dict(r, bytes=len(data), sha256=y.digest(data)) if r["path"] == ds.LIB else r
                for r in f.prior["files"]])
            path = g._payload(f.root, spec) / ds.LIB
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
            return spec, data

        first, one = predecessor("v1")
        second, two = predecessor("v2")
        for m, before, after in ((v2, (first, one), (second, two)),
                                 (ds, (second, two), (f.prior, f.before[ds.LIB]))):
            f.stack.enter_context(patch.multiple(m, OLD_ID=before[0]["id"], NEW_ID=after[0]["id"],
                                  OLD_SHA=y.digest(before[1]), NEW_SHA=y.digest(after[1]),
                                  NEW_SIZE=len(after[1])))
        (f.disk / ds.LIB).write_bytes(one)
        self.build_handoff(first)
        self.initial = self.snapshot()
        v2.install(*self.common, self.vop, g._sha(f.receipt))
        self.parent = ds.Checkpoint(f.root, f.state, f.image, f.owner, self.dop, self.vop,
                                    g._sha(self.vop / ds.JOURNAL), self.handoff,
                                    g._sha(self.handoff / ds.JOURNAL), g._sha(f.receipt))
        ds.install(*self.common, self.dop, self.parent.receipt, checkpoint=self.parent)
        self.pin = y.Checkpoint(f.root, f.state, f.image, f.owner, self.op, self.dop,
                                g._sha(self.dop / ds.JOURNAL), self.vop, self.parent.v2_hash,
                                self.handoff, self.parent.handoff_hash, g._sha(f.receipt),
                                self.parent.receipt)
        self.saved = self.snapshot()

    def build_handoff(self, spec):
        f, g, op = self.f, self.g, self.handoff
        graphics, owner, image = (op / k for k in ("swap-graphics", "swap-owner", "swap.img"))
        graphics.mkdir(parents=True)
        image.write_bytes(b"archived image")
        f.previous["appliedIdentity"] = g._identity(image.stat())
        g._write(graphics / g.RECEIPT, f.previous)
        g._write(op / "old.json", f.previous)
        old = g._sha(op / "old.json")
        fixture.record(g, g._upgrade_history(f.state, old), f.previous)
        fixture.record(g, g._selection_path(f.state, spec["id"]), spec)
        current = dict(f.previous, schema=g.UPGRADE_SCHEMA, patchId=spec["id"], files=spec["files"],
                       previousReceiptSha256=old, previousPatchId=f.base["id"],
                       selectionManifestSha256=y.digest(g.canonical(spec)),
                       baseManifestSha256=y.digest(g.canonical(f.base)), backupPath=str(image),
                       stagePath=str(image), originalSha256=g._sha(image),
                       originalIdentity=f.previous["appliedIdentity"], appliedIdentity=g._identity(f.image.stat()))
        f.receipt = f.state / g.RECEIPT
        g._write(f.receipt, current)
        g._write(op / "new.json", current)

        def hashes(path, rows, check_modes=False):
            if path == image:
                return {r["path"]: self.rows[r["path"]]["sha256"] for r in rows}
            return f.file_hashes(path, rows, check_modes)

        def metadata(argv):
            r = self.rows[argv[2].removeprefix("stat /")]
            return (f"Inode: {f.input_inode} Type: regular Mode: {r['mode']} "
                    f"User: 0 Group: 0 Links: 1 Size: {r['bytes']}").encode()

        g._file_hashes = g._load.__globals__["_file_hashes"] = hashes
        g._not_attached = lambda path: None if path == image else f.cold(path)
        g._run = metadata
        inputs = ds._inputs(g, f.image)
        active, original = owner / ds.ACTIVE, f.owner / ds.ACTIVE
        active.mkdir(parents=True)
        g._write_bytes(active / "server.before", b"fixture")
        g._write(active / "server-metadata.before.json", {})
        g._write(active / "graphics-receipt.before", f.previous)
        f.stack.enter_context(patch.multiple(ds, BASE_ID=f.base["id"], OLD_INPUT=y.digest(b"fixture")))
        g._write(active / "receipt.json", dict(
            schema="dev.xenoid.input-addon-sidecar/v1", phase="applied", ok=True,
            operation=str(original), rootfsPath=str(f.image), baseImageId=current["baseImageId"],
            rootfsUuid=f.uuid, graphicsReceiptRef=ds._ref(g, graphics / g.RECEIPT, f.receipt),
            oldServerBackupRef=ds._ref(g, active / "server.before", original / "server.before"),
            oldServerMetadata={}, newFiles=inputs))
        g._write(owner / (ds.ACTIVE + ".owner.json"), dict(
            schema="dev.xenoid.input-addon-maintenance-owner-link/v1", action="ensure",
            componentOperation=str(original), binding=dict(instanceId=f.state.parent.name,
                                                            imageId=current["baseImageId"])))
        f.owner.mkdir(parents=True)
        g._write(f.owner / y.LINK, dict(
            schema=y.LEGACY_LINK, owner="graphics", instanceId=f.state.parent.name,
            previousOwner="external", transaction=str(op / y.JOURNAL), patchId=spec["id"],
            priorOwnerArchive=str(owner), priorGraphicsArchive=str(graphics), priorRootfs=str(image),
            priorOwnerHash=y._tree(g, owner), priorGraphicsHash=y._tree(g, graphics),
            previousReceipt=old, currentReceipt=g._sha(f.receipt), touchFiles=inputs,
            rollback="dedicated-only"))
        g._write(op / y.JOURNAL, dict(
            schema=y.LEGACY_LINK, phase="active", op=str(op), state=str(f.state),
            oldId=f.base["id"], newId=spec["id"], oldReceipt=old, newReceipt=g._sha(f.receipt),
            inputFiles=inputs, link=g._sha(f.owner / y.LINK), oldImage=g._sha(image),
            oldOwner=y._tree(g, owner), oldGraphics=y._tree(g, graphics),
            newOwner=y._tree(g, f.owner), newGraphics=y._tree(g, f.state),
            nodes=dict(graphics=[y._node(graphics), y._node(f.state)],
                       input=[y._node(owner), y._node(f.owner)], image=[y._node(image), y._node(f.image)])))

    def snapshot(self):
        return (self.f.disk_bytes(), y._node(self.f.image), y._tree(self.g, self.f.state),
                y._tree(self.g, self.f.owner), y._tree(self.g, self.handoff))

    def install(self):
        return y.install(*self.common, self.op, self.pin.receipt, checkpoint=self.pin)

    def undo(self):
        y.restore(*self.common, self.op, checkpoint=self.pin)
        self.assertFalse(y.restore(*self.common, self.op, checkpoint=self.pin)["changed"])
        self.assertEqual(self.saved, self.snapshot())
        self.assertTrue(ds.verify_active(*self.common, self.dop, checkpoint=self.parent))
        ds.restore(*self.common, self.dop, checkpoint=self.parent)
        self.assertTrue(v2.verify_active(*self.common, self.vop))
        v2.restore(*self.common, self.vop)
        self.assertEqual(self.initial, self.snapshot())

    def test_rollback_without_payload(self):
        self.assertTrue(y.preflight(self.g, self.pin))
        self.assertFalse(self.op.exists())
        self.assertTrue(self.install()["changed"])
        self.assertFalse(self.install()["changed"])
        self.assertTrue(y.verify_active(*self.common, self.op, checkpoint=self.pin))
        self.assertEqual(self.f.disk_bytes(), self.f.after)
        shutil.rmtree(self.g._payload(self.f.root, self.f.next))
        self.undo()

    def test_exchange_interruption(self):
        with patch.object(y, "_exchange", fixture.Transactions.cut_exchange), self.assertRaises(fixture.Interrupted):
            self.install()
        self.assertTrue(self.install()["changed"])
        with patch.object(y, "_exchange", fixture.Transactions.cut_exchange), self.assertRaises(fixture.Interrupted):
            y.restore(*self.common, self.op, checkpoint=self.pin)
        self.undo()

    def test_reject_changed_pins(self):
        for key in ("ds_hash", "receipt", "v2_hash", "v2_receipt", "handoff_hash"):
            bad = self.pin._replace(**{key: "0" * 64})
            with self.subTest(key=key), self.assertRaises(ValueError):
                y.install(*self.common, self.op, bad.receipt, checkpoint=bad)
        self.assertFalse(self.op.exists())
        self.assertEqual(self.saved, self.snapshot())

    def test_archived_sidecar_tamper(self):
        self.install()
        (self.handoff / "swap-owner" / ds.ACTIVE / "server.before").write_bytes(b"changed")
        before = self.snapshot()
        for action in (y.verify_active, y.restore):
            with self.assertRaisesRegex(ValueError, "archive_changed"):
                action(*self.common, self.op, checkpoint=self.pin)
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
