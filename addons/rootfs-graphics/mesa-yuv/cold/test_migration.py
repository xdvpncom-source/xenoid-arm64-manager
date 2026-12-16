"""Exercise the DS to YUV transaction on offline test fixtures.

Set MANAGER_ROOT to the source checkout containing the pinned native reader.
Set DS_BASE to the published DS candidate.json.

Use the published Xenoid state/receipt readers. A directory stands in for a
detached ext4 filesystem. No root privileges, mounts or host commands are used.
"""

from contextlib import ExitStack, nullcontext
import importlib.util
import os
from pathlib import Path
import runpy
import stat
import tempfile
import types
import unittest
from unittest.mock import patch


ROOT = Path(os.environ["MANAGER_ROOT"])
ADDONS = ROOT / "addons/rootfs-graphics"
SOURCE = Path(__file__).with_name("migration.py")
DS_BASE = Path(os.environ["DS_BASE"])
NATIVE = ADDONS / "functional-source/payload/a5db8c731374934e0a651bc5e43d644825505c37c3bf2f87cd326a7637b633e6"
SPEC = importlib.util.spec_from_file_location("migration", SOURCE)
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)


def native():
    if m.digest(NATIVE.read_bytes()) != NATIVE.name:
        raise ValueError("untrusted native reader")
    raw = runpy.run_path(str(NATIVE))
    return types.SimpleNamespace(**raw)


def descriptor(g, original, entries):
    doc = dict(schema=original["schema"], baseImageIds=[], files=entries)
    return dict(doc, id=m.digest(g.canonical(doc)))


def record(g, path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    g._write(path, value)


def directories(path, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise ValueError("directory required")


def regular(path, maximum=None):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (maximum and info.st_size > maximum):
        raise ValueError("file required")
    return info


def swap(g, left, right):
    intermediate = right.with_suffix(".switch")
    left.rename(intermediate)
    right.rename(left)
    intermediate.rename(right)


class Interrupted(Exception):
    pass


class ManifestTests(unittest.TestCase):
    def test_exact_candidate(self):
        g = native()
        old = g._decode(DS_BASE.read_bytes())
        expected = g.canonical(old)
        new = m.candidate(g, old)
        self.assertEqual(expected, g.canonical(old))
        self.assertEqual(new["id"], "0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2")
        changed = [(x["path"], {k for k in x if x[k] != y[k]})
                   for x, y in zip(old["files"], new["files"]) if x != y]
        self.assertEqual(changed, [(p, {"sha256", "bytes"}) for p in m.LIBRARIES])
        self.assertEqual(m.digest(g.canonical(new)),
                         "072829c9ffa10ef96f6db026ec3aa8b3b26d604f06f6dbd7217b915d3b3d01ef")
        old["files"][0]["bytes"] += 1
        with self.assertRaisesRegex(ValueError, "old_manifest"):
            m.candidate(g, old)


class Transactions(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / "fixture" / "graphics-patch"
        self.owner = self.root / "external" / self.state.parent.name
        self.op = self.root / "operation"
        self.image = self.root / "rootfs.img"
        self.image.write_bytes(b"detached")
        self.names = list(m.LIBRARIES)
        self.before = {p: ("ds:" + p).encode() for p in self.names}
        self.after = {p: ("yuv:" + p).encode() for p in self.names}
        self.disk = self.root / "ext4"
        for path, data in self.before.items():
            dest = self.disk / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            dest.chmod(0o644)
        self.g = g = native()
        self.stack.enter_context(patch.object(m, "OWNER", self.owner.parent))
        self.stack.enter_context(patch.object(m, "_exchange", side_effect=swap))
        self.stack.enter_context(patch.object(m, "_private", return_value=None))
        self.stack.enter_context(patch.object(m, "_mounted", return_value=nullcontext(self.disk)))
        if not hasattr(os, "listxattr"):
            self.stack.enter_context(patch.object(m, "_attrs", return_value={}))
        prior = g._decode(DS_BASE.read_bytes())

        def spec(data):
            return descriptor(g, prior, [
                dict(f, sha256=m.digest(data[f["path"]]), bytes=len(data[f["path"]]))
                if f["path"] in data else f for f in prior["files"]])

        self.prior, self.next = spec(self.before), spec(self.after)
        files = self.prior["files"]
        self.base = descriptor(g, prior, [f for f in files if f["path"] in g.PREVIOUS_TARGETS])
        pins = {k: (len(v), m.digest(v), len(self.after[k]), m.digest(self.after[k]))
                for k, v in self.before.items()}
        self.stack.enter_context(patch.multiple(m, OLD_ID=self.prior["id"], NEW_ID=self.next["id"],
                                                LIBRARIES=pins))
        self.active = False
        self.input_inode = 10
        self.uuid = "00000000-0000-0000-0000-000000000001"
        self.hashes = {f["path"]: f["sha256"] for f in files}
        replacements = dict(
            _directory=directories, _regular=regular, _lock=lambda *a, **kw: nullcontext(),
            _uuid=lambda image: self.uuid, _file_hashes=self.file_hashes,
            _recover_mount=lambda *a: None, _not_attached=self.cold, _run=self.debugfs,
            _payload=lambda root, spec: root / "payload" / spec["id"],
        )
        # Exercise the native receipt logic with synthetic filesystem and lock operations.
        g._load.__globals__.update(replacements)
        for key, value in replacements.items():
            setattr(g, key, value)
        g._request = lambda root, *args, state_path: g.manifest(root, state_path=state_path)
        for spec, raw in ((self.prior, self.before), (self.next, self.after)):
            for name, value in raw.items():
                p = g._payload(self.root, spec) / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(value)
            record(g, g._versioned_path(self.root, spec["id"]), spec)
        base_path = self.root / "data/graphics/rootfs-patch.json"
        record(g, base_path, self.base)
        self.state.mkdir(mode=0o700, parents=True)
        g._write_bytes(self.state / "graphics-patch.lock", b"")
        self.previous = dict(schema=g.STATE_SCHEMA, patchId=self.base["id"], rootfsPath=str(self.image),
                             rootfsUuid=self.uuid, baseImageId="sha256:" + "a" * 64,
                             originalIdentity={"inode": 10}, originalSha256="b" * 64,
                             stagePath="stage", backupPath="backup", stagedSha256="c" * 64,
                             appliedIdentity={"inode": 12}, files=self.base["files"])
        self.args = (g, self.root, self.state, self.op)

    def file_hashes(self, image, rows, check_modes=False):
        self.assertEqual(image, self.image)
        self.assertTrue(check_modes)
        for name in self.names:
            self.hashes[name] = m.digest((self.disk / name).read_bytes())
        return {f["path"]: self.hashes[f["path"]] for f in rows}

    def cold(self, path):
        self.assertEqual(path, self.image)
        if self.active:
            raise ValueError("attached")

    def debugfs(self, argv):
        self.assertEqual(argv[:2], ["debugfs", "-R"])
        self.assertTrue(argv[2].startswith("stat /system/"))
        return f"Inode: {self.input_inode} Type: regular Mode: 0755 User: 0 Group: 0 Links: 1 Size: 53".encode()

    def prepare(self, versioned=False):
        g = self.g
        self.receipt = self.state / g.RECEIPT
        selection = m.digest(g.canonical(self.prior))
        current = dict(self.previous, patchId=m.OLD_ID, files=self.prior["files"],
                       appliedIdentity=g._identity(self.image.stat()))
        if versioned:
            current.update(versionedManifestSha256=selection)
        else:
            old_sha = m.digest(g.canonical(self.previous))
            record(g, g._upgrade_history(self.state, old_sha), self.previous)
            record(g, g._selection_path(self.state, m.OLD_ID), self.prior)
            current.update(schema=g.UPGRADE_SCHEMA, previousReceiptSha256=old_sha,
                           previousPatchId=self.base["id"], originalIdentity=self.previous["appliedIdentity"],
                           baseManifestSha256=m.digest(g.canonical(self.base)), selectionManifestSha256=selection)
        record(g, self.receipt, current)
        self.expected = g._sha(self.receipt)
        self.graphics = m._tree(g, self.state)
        self.receipt_node = m._node(self.receipt)
        self.image_node = m._node(self.image)
    def disk_bytes(self):
        return {name: (self.disk / name).read_bytes() for name in self.names}

    def install(self):
        return m.install(*self.args, self.expected)

    def restore(self):
        return m.restore(*self.args)

    def assert_restored(self):
        self.assertEqual(self.disk_bytes(), self.before)
        self.assertEqual(m._node(self.image), self.image_node)
        self.assertEqual(m._node(self.receipt), self.receipt_node)
        self.assertEqual(self.g._sha(self.receipt), self.expected)
        self.assertEqual(m._tree(self.g, self.state), self.graphics)
        self.assertFalse(self.owner.exists())

    def cycle(self):
        result = self.install()
        self.assertTrue(result["changed"])
        self.assertFalse(result["legacy"])
        self.assertEqual(self.disk_bytes(), self.after)
        self.assertFalse(self.install()["changed"])
        self.assertTrue(m.verify_active(*self.args))
        self.assertEqual(m._node(self.image), self.image_node)
        self.assertEqual(m._tree(self.g, self.op / "swap-graphics"), self.graphics)
        self.assertTrue(self.restore()["changed"])
        self.assert_restored()
        self.assertFalse(self.restore()["changed"])
        with self.assertRaisesRegex(ValueError, "retired"):
            self.install()

    def test_standard_and_compact_preserve_prior_receipt_inode(self):
        self.prepare()
        self.cycle()

    def test_versioned_selection(self):
        self.prepare(versioned=True)
        self.cycle()

    def test_return_without_candidate_import(self):
        self.prepare(versioned=True)
        self.install()
        self.g._versioned_path(self.root, m.NEW_ID).unlink()
        for name in self.names:
            (self.g._payload(self.root, self.next) / name).unlink()
        self.assertTrue(self.restore()["changed"])
        self.assert_restored()

    def test_nonlegacy_only(self):
        self.prepare()
        self.owner.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "pilot_nonlegacy_only"):
            self.install()
        self.assertFalse(self.op.exists())
        self.owner.rmdir()
        self.assert_restored()

    def test_unrelated_or_attached_install_is_refused(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, "receipt"):
            m.install(*self.args, "0" * 64)
        self.active = True
        with self.assertRaisesRegex(ValueError, "attached"):
            self.install()
        self.assertFalse(self.op.exists())
        self.assert_restored()

    def test_mismatched_component_refuses_write(self):
        self.prepare()
        self.hashes[self.g.INPUT_TARGET] = "d" * 64
        with self.assertRaises(self.g.GraphicsPatchError):
            self.install()
        self.assertFalse(self.op.exists())
        self.assert_restored()

    def test_changed_backup_blocks_return(self):
        self.prepare()
        self.install()
        for name in self.names:
            backup = self.op / "before" / name
            self.assertEqual(backup.read_bytes(), self.before[name])
            backup.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "backup_library"):
                self.restore()
            backup.write_bytes(self.before[name])
        self.assertEqual(self.disk_bytes(), self.after)

    def test_changed_input_inode_blocks_return(self):
        self.prepare()
        self.install()
        self.input_inode += 1
        with self.assertRaisesRegex(ValueError, "input_changed"):
            self.restore()
        self.assertEqual(self.disk_bytes(), self.after)

    def test_cut_after_replacing_library_can_return(self):
        self.prepare()
        with patch.object(m, "_validate_image", side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                self.install()
        self.assertEqual(self.disk_bytes(), self.after)
        self.restore()
        self.assert_restored()

    def test_drift_while_interrupted_cannot_overwrite(self):
        self.prepare()
        with patch.object(m, "_mounted", side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                self.install()
        self.hashes[self.g.INPUT_TARGET] = "d" * 64
        for action in (self.install, self.restore):
            with self.assertRaisesRegex(ValueError, "interrupted_image"):
                action()
            self.assert_restored()

    def test_cut_after_staging_metadata_resumes(self):
        self.prepare()
        original = m._phase

        def interrupt(g, op, tx, phase, **extra):
            if phase == "publishing":
                raise Interrupted
            original(g, op, tx, phase, **extra)

        with patch.object(m, "_phase", side_effect=interrupt):
            with self.assertRaises(Interrupted):
                self.install()
        self.assertTrue(self.install()["changed"])
        self.assertTrue(m.verify_active(*self.args))
        self.restore()
        self.assert_restored()

    def test_missing_namespace_stops_before_writing(self):
        self.prepare()
        with patch.object(m, "_private", side_effect=ValueError("private_mount_required")):
            with self.assertRaisesRegex(ValueError, "private_mount_required"):
                self.install()
        self.assertFalse(self.restore()["changed"])
        self.assert_restored()

    def test_partial_temp_file_is_discarded_on_recovery(self):
        self.prepare()
        self.lib = self.disk / self.names[1]
        with patch.object(m.os, "replace", wraps=os.replace) as replace:
            real = replace._mock_wraps

            def interrupt(a, b):
                if b == self.lib:
                    raise Interrupted
                real(a, b)

            replace.side_effect = interrupt
            with self.assertRaises(Interrupted):
                self.install()
        self.assertTrue(list(self.lib.parent.glob(".xenoid-vk-*")))
        self.install()
        self.assertEqual(list(self.lib.parent.glob(".xenoid-vk-*")), [])
        self.restore()
        self.assert_restored()

    @staticmethod
    def cut_exchange(g, live, saved):
        swap(g, live, saved)
        raise Interrupted

    def test_cut_between_exchanges_can_resume(self):
        self.prepare()
        with patch.object(m, "_exchange", side_effect=self.cut_exchange):
            with self.assertRaises(Interrupted):
                self.install()
        self.assertTrue(self.install()["changed"])
        self.assertTrue(m.verify_active(*self.args))
        self.restore()
        self.assert_restored()

    def test_cut_between_exchanges_can_reverse(self):
        self.prepare()
        with patch.object(m, "_exchange", side_effect=self.cut_exchange):
            with self.assertRaises(Interrupted):
                self.install()
        self.restore()
        self.assert_restored()

    def test_interrupted_return_restarts(self):
        self.prepare()
        self.install()
        with patch.object(m, "_exchange", side_effect=self.cut_exchange):
            with self.assertRaises(Interrupted):
                self.restore()
        self.restore()
        self.assert_restored()


    def test_warm_rollback_and_verification_refused(self):
        self.prepare()
        self.install()
        self.active = True
        with self.assertRaisesRegex(ValueError, "attached"):
            self.restore()
        with self.assertRaisesRegex(ValueError, "attached"):
            m.verify_active(*self.args)
        self.assertEqual(self.disk_bytes(), self.after)
        self.active = False
        self.restore()
        self.assert_restored()

    def test_legacy_or_forged_journal_after_install(self):
        self.prepare()
        self.install()
        self.owner.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "pilot_nonlegacy_only"):
            self.restore()
        self.owner.rmdir()
        path = self.op / m.JOURNAL
        tx = m._doc(self.g, path)
        for key, value in [("legacy", True), ("prefix", 1), ("schema", "unexpected")]:
            record(self.g, path, dict(tx, **{key: value}))
            with self.assertRaises(ValueError):
                self.restore()
            self.assertEqual(self.disk_bytes(), self.after)
        record(self.g, path, tx)
        self.restore()
        self.assert_restored()

    def cut_after_replace(self, action, target):
        publish = m._publish_file

        def inject(g, mounted, tx, payload, path, expected, desired, resume):
            publish(g, mounted, tx, payload, path, expected, desired, resume)
            if path == target:
                raise Interrupted

        with patch.object(m, "_publish_file", side_effect=inject):
            with self.assertRaises(Interrupted):
                action()

    def assert_prefix(self, count):
        self.assertEqual(self.disk_bytes(), {k: self.after[k] if i < count else self.before[k]
                                              for i, k in enumerate(self.names)})

    def test_forward_and_reverse_interruption_at_every_library(self):
        self.prepare(versioned=True)
        for i, target in enumerate(self.names):
            with self.subTest(target=target):
                self.op = self.root / f"transaction-{i}"
                self.args = (self.g, self.root, self.state, self.op)
                self.cut_after_replace(self.install, target)
                self.assert_prefix(i + 1)
                self.assertEqual(m._doc(self.g, self.op / m.JOURNAL)["prefix"], i)
                self.install()
                self.assertTrue(m.verify_active(*self.args))
                self.cut_after_replace(self.restore, target)
                self.assert_prefix(i)
                self.assertEqual(m._doc(self.g, self.op / m.JOURNAL)["prefix"], i + 1)
                self.restore()
                self.assert_restored()

    def test_reverse_partial_forward(self):
        self.prepare()
        self.cut_after_replace(self.install, self.names[1])
        self.assert_prefix(2)
        self.restore()
        self.assert_restored()

    def test_interrupted_return_requires_detachment_and_cannot_reinstall(self):
        self.prepare()
        self.install()
        self.cut_after_replace(self.restore, self.names[2])
        self.active = True
        with self.assertRaisesRegex(ValueError, "attached"):
            self.restore()
        self.active = False
        with self.assertRaisesRegex(ValueError, "operation_retired"):
            self.install()
        self.assert_prefix(2)
        self.restore()
        self.assert_restored()

    def test_wrong_direction_during_interrupted_return(self):
        self.prepare()
        self.install()
        self.cut_after_replace(self.restore, self.names[1])
        self.assert_prefix(1)
        for name in self.names[1:]:
            (self.disk / name).write_bytes(self.after[name])
        with self.assertRaisesRegex(ValueError, "interrupted_image"):
            self.restore()
        self.assert_prefix(3)

    def test_reject_out_of_order_or_skipped_writes(self):
        self.prepare()
        with patch.object(m, "_mounted", side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                self.install()
        for name in reversed(self.names[:2]):
            (self.disk / name).write_bytes(self.after[name])
            observed = self.disk_bytes()
            for action in (self.restore, self.install):
                with self.assertRaisesRegex(ValueError, "interrupted_image"):
                    action()
                self.assertEqual(self.disk_bytes(), observed)


if __name__ == "__main__":
    unittest.main()
