"""Offline host-only source tests. No devices, services or controller processes."""
import io
import os
import json
import tarfile
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

ADDON = Path(__file__).resolve().parents[1] / "addons/rootfs-graphics"
ROOT = ADDON / "functional-successor"


def load(name):
    p = ROOT / (name + ".py")
    mod = types.ModuleType(name)
    mod.__file__ = str(p)
    exec(compile(p.read_bytes(), str(p), "exec"), mod.__dict__)
    return mod


T = load("transition")
C = load("controller")


def write(path, data, mode=0o600):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b, cls.candidate = T.reviewed()
        cls.parent = cls.b.parent()
        cls.frozen = cls.b.builder()

    def test_exact_delta_and_original_archives(self):
        old, new = self.parent, self.candidate["entries"]
        self.assertEqual(set(old), set(new))
        self.assertEqual({name for name in old if old[name] != new[name]},
                         {self.b.PREFIX + p for p in self.b.PATHS} | {self.b.NATIVE_KEY, self.b.SDK_KEY})
        self.assertEqual(T.sha(self.frozen.archive(old)), self.b.PARENT_ARCHIVE)
        self.assertEqual(T.sha(self.candidate["reportRaw"]), T.REVIEWED)
        sdk = json.loads(new[self.b.SDK_KEY][0])
        sdk["nativeManifestSha256"] = self.b.PARENT
        self.assertEqual(sdk, json.loads(old[self.b.SDK_KEY][0]))
        self.assertFalse(self.candidate["report"]["defaultActivation"])
        self.assertIsNone(self.candidate["report"]["runtimeQualification"])
        with self.assertRaisesRegex(ValueError, "host_path_set"):
            self.b.build({"other": b"pass"})
        with patch.object(T, "REVIEWED", None), self.assertRaisesRegex(RuntimeError, "pending_source"):
            T.reviewed()

    def test_controller_literals_keep_original_spacing_and_reject_other_origins(self):
        public = (ADDON / "controller-update/functional/device_scripts.py").read_bytes()
        registry = (ADDON / "sdk-compat/overlay_registry_v3.py").read_bytes()
        literal = C.literal(public)
        prefix = C.PREFIX + registry.decode()
        spacing = literal.replace(prefix, prefix + "\n", 1)
        alternate = public.replace(repr(literal).encode(), repr(spacing).encode(), 1)
        self.assertEqual(C.sha(alternate), C.OBSERVED)
        for previous, digest in [(public, "ca62f27dd6926f3635640bc92ef3e28129b6c688e44c839e7da5a63e852b718a"),
                                 (alternate, "292da4fb07bad3736b3f9df6509c7f3338350ac186515c0e5e3e0b63bd21ac9b")]:
            result = C.transform(previous, registry, self.candidate)
            self.assertEqual(C.sha(result), digest)
            self.assertEqual(C.literal(result).replace(self.candidate["reader"].decode(), registry.decode()),
                             C.literal(previous))
        with self.assertRaisesRegex(ValueError, "unapproved_controller"):
            C.transform(public + b"\n", registry, self.candidate)

    def test_exact_canary_held_package_and_one_contract_pin_delta(self):
        old = T.trusted(T.CANARY / "package.py", "09a56d5c89e397931baff7877e8a68df5b946ab91866d443432e6d18f6ced67c")
        raw, report = old.package()
        self.assertEqual(T.sha(raw), "84aa58d37535d6dc22dffc15aa224ba74fd23c0c9577e8a99604e00894d5b16d")
        self.assertEqual(report["files"], 144)
        b, prior = T.trusted(T.CANARY / "transition.py", T.CANARY_PINS["transition.py"]).reviewed()
        contract = "scripts/google_services_smoke_contract.py"
        changed = {key for key, row in self.candidate["entries"].items() if row != prior["entries"][key]}
        self.assertEqual(changed, {b.PREFIX + contract, b.SDK_KEY, b.NATIVE_KEY})
        backend = next(r for r in prior["report"]["changes"] if r["path"] == "src/xenoid/backend.py")
        previous = prior["entries"][b.PREFIX + contract][0]
        current = self.candidate["entries"][b.PREFIX + contract][0]
        self.assertEqual(current, previous.replace(backend["beforeSha256"].encode(),
                                                    backend["afterSha256"].encode(), 1))
        invalid = {name: self.candidate["entries"][b.PREFIX + name][0] for name in self.b.PATHS}
        invalid[contract] += b"\n"
        with self.assertRaisesRegex(ValueError, "contract_pin_only"):
            self.b.build(invalid)
        self.assertEqual(self.candidate["report"]["sourceFiles"], 128)
        self.assertTrue(self.candidate["reader"].startswith(prior["reader"]))
        prior_transform = T.trusted(T.CANARY / "controller.py",
            "971904efcb6299d593e696aa5a0e0548b124a2e7d0967dc01209ddd150e49e05")
        public = (ADDON / "controller-update/functional/device_scripts.py").read_bytes()
        registry = (ADDON / "sdk-compat/overlay_registry_v3.py").read_bytes()
        text = C.literal(public)
        prefix = C.PREFIX + registry.decode()
        observed = public.replace(repr(text).encode(), repr(text.replace(prefix, prefix + "\n", 1)).encode(), 1)
        for original in (public, observed):
            older = prior_transform.transform(original, registry, prior)
            self.assertEqual(C.transform(older, prior["reader"], self.candidate),
                             C.transform(original, registry, self.candidate))
            with self.assertRaisesRegex(ValueError, "unapproved_controller"):
                C.transform(older, registry, self.candidate)

    def host(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        base, upstream = home / "panel-scripts", home / "upstream"
        for path in (base, upstream, home / "functional-source-history",
                     upstream / ".xenoid", upstream / ".xenoid/native-source-bundles"):
            path.mkdir(mode=0o700)
        write(base / ".installer-lock", b"")
        with patch.object(T, "reviewed", return_value=(self.b, self.candidate)), \
                patch.object(self.b, "parent", return_value=self.parent):
            host = T.Transition(base, upstream)
        source = self.frozen.default_source_entries()
        for name, (raw, mode) in source.items():
            if name.startswith(self.b.PREFIX):
                write(upstream / name[len(self.b.PREFIX):], raw, mode)
        # These two pre-existing upstream files are outside the 113-member overlay.
        # The source-only fixture is copied from upstream c07e56b4.
        lock = Path(__file__).parent / "fixtures/functional-successor/operation_lock.py.txt"
        self.assertEqual(T.sha(lock.read_bytes()), "9e469ec947782bbce398e23b6c9d249afafdab12f111be8a188970c01c404c3e")
        write(upstream / "src/xenoid/operation_lock.py", lock.read_bytes(), 0o644)
        header = "native/xenoid-gralloc/android_compat.h"
        write(upstream / header, *self.parent[self.b.PREFIX + header])
        worker = (ADDON / "sdk-compat/script_host.py").read_bytes()
        write(base / "script_host.py", worker, 0o755)
        qa = {name: source["manager-qa/" + name][0] for name in host.r.NAMES}
        for name, raw in qa.items():
            write(base / name, raw, 0o644)
        host.r.register(base, source[self.b.NATIVE_KEY][0], qa, owner=host.uid)
        host.r.register_sdk(base, (ADDON / "sdk-compat/manifest.json").read_bytes(), worker, owner=host.uid)
        # Exercise the actual v3 public113 -> compatible128 writer and reader.
        # The offline fixture supplies only Git state, process generation and the
        # original 113 admission. The 128 predecessor receipts are all real.
        host.owner.subprocess = types.SimpleNamespace(
            run=lambda *a, **k: types.SimpleNamespace(stdout=host.owner.BASE),
            check_output=lambda *a, **k: b"")
        host.t.proc_identity = lambda pid: {"pid": pid, "startTicks": "1"}
        host.t.save = lambda reg, op, name, value: host.save(op / name, value)
        with patch.object(host, "entries", self.parent), host._bundle() as bundle:
            native = self.parent[self.b.NATIVE_KEY][0]
            plan = host.owner.inspect(upstream, json.loads(native))
            payload = {item["record"]["path"]: self.parent[self.b.PREFIX + item["record"]["path"]][0]
                       for item in plan if item["change"]}
            payload["@manager/qa_graphics.py"] = self.parent["manager-qa/qa_graphics.py"][0]
            host.t.promote(upstream, base, native, self.parent[self.b.SDK_KEY][0],
                           payload, source[self.b.NATIVE_KEY][0], host.r, host.owner, bundle,
                           lambda: {"ok": True, "readOnly": True, "state": "committed",
                                    "manifestSha256": self.frozen.BASE_SDK, "nativeFilesVerified": 113,
                                    "sdkChanges": 0, "registrationChanges": 0},
                           assert_quiescent=lambda: None, assert_preserved=lambda: None, owner=host.uid)
        host.t.proc_identity = lambda pid: {"pid": pid, "startTicks": "2"}
        self.guards = dict(assert_quiescent=lambda: True, assert_preserved=lambda: True,
                           assert_reader=lambda digest: digest == self.candidate["report"]["readerSha256"])
        return host

    def test_controller_reader_selects_all_helpers_without_running_workers(self):
        reader = load("reader_check")
        public = (ADDON / "controller-update/functional/device_scripts.py").read_bytes()
        registry = (ADDON / "sdk-compat/overlay_registry_v3.py").read_bytes()
        prefix = C.PREFIX + registry.decode()
        text = C.literal(public)
        alternate = public.replace(repr(text).encode(), repr(text.replace(prefix, prefix + "\n", 1)).encode(), 1)
        incoming = reader.inputs(ADDON.parents[1] / "qa")
        h = self.host()
        for name in set(incoming) - reader.OVERLAYS:
            write(h.base / name, incoming[name].encode(), 0o644 if name.endswith(".json") else 0o755)
        h.promote(**self.guards)
        before = {p: h.read(p) for p in h.base.iterdir()}
        with patch.object(h.r, "publish", side_effect=AssertionError("unexpected write")), \
                patch.object(h.owner, "atomic", side_effect=AssertionError("unexpected source write")):
            for source in (public, alternate):
                loader = C.transform(source, registry, self.candidate)
                proof = reader.controller_binding(loader, incoming)
                report = reader.observe(h, incoming, proof)
                self.assertTrue(report["ok"])
                self.assertEqual(report["helperCount"], 18)
                self.assertEqual(report["selectedOverlays"], 3)
                self.assertFalse(report["workerExecuted"])
                self.assertEqual(report["wouldChange"], [])
            self.assertEqual(before, {p: h.read(p) for p in h.base.iterdir()})
            stale = dict(incoming, **{"script_host.py": "pass"})
            with self.assertRaisesRegex(RuntimeError, "binding_changed"):
                reader.observe(h, stale, proof)
            with self.assertRaisesRegex(RuntimeError, "sdk_controller_baseline_changed"):
                reader.observe(h, stale, reader.controller_binding(loader, stale))
        h.owner.atomic(h.base / "shared_policy.py", b"# differs\n", 0o755)
        report = reader.observe(h, incoming, proof)
        self.assertFalse(report["ok"])
        self.assertEqual(report["wouldChange"], ["shared_policy.py"])

    def test_self_contained_offline_package(self):
        packager = load("package")
        raw, report = packager.package()
        self.assertEqual(report["archiveSha256"], T.sha(raw))
        self.assertEqual(report["candidate"], self.candidate["report"])
        with tempfile.TemporaryDirectory() as tmp, tarfile.open(fileobj=io.BytesIO(raw)) as archive:
            root = Path(tmp).resolve()
            for item in archive.getmembers():
                self.assertTrue(item.isfile())
                self.assertFalse(Path(item.name).is_absolute())
                self.assertNotIn("..", Path(item.name).parts)
                write(root / item.name, archive.extractfile(item).read(), item.mode)
            staged = T.trusted(root / "functional-successor/transition.py", T.sha((ROOT / "transition.py").read_bytes()))
            self.assertEqual(staged.reviewed()[1]["archive"], self.candidate["archive"])
            installer = staged.trusted(root / "install-source.py", T.SOURCE)
            installer.functional_source_modules(owner=os.geteuid())
            self.assertFalse((root / "install.sh").exists())
            self.assertFalse((root / "device_scripts.py").exists())

    def test_promote_observe_restore_and_reapply(self):
        h = self.host()
        self.assertEqual(h.observe()["manifestSha256"], self.b.PARENT_SDK)
        old = {str(p): h.read(p)[0] for p in h.targets}
        history = h._history()
        worker = h.read(h.base / "script_host.py")
        self.assertEqual(h.promote(**self.guards)["manifestSha256"], h.sdk)
        self.assertEqual(h.observe(), h.promote(**self.guards))
        self.assertEqual(h._history(), history)
        self.assertEqual(h.read(h.base / "script_host.py"), worker)
        self.assertTrue(h.abort(**self.guards)["sourceRestored"])
        self.assertEqual(h.observe(), h.abort(**self.guards))
        self.assertEqual(h._history(), history)
        self.assertEqual(old, {str(p): h.read(p)[0] for p in h.targets})
        self.assertEqual(h.promote(**self.guards)["manifestSha256"], h.sdk)
        self.assertEqual(h._history(), history)
        self.assertEqual(h.read(h.base / "script_host.py"), worker)

    def canary(self, h):
        old = T.trusted(T.CANARY / "transition.py", T.CANARY_PINS["transition.py"])
        owner = old.Transition(h.base, h.upstream)
        owner.owner.subprocess = h.owner.subprocess
        owner.t.proc_identity = h.t.proc_identity
        guards = dict(self.guards, assert_reader=lambda pin: pin == self.b.CANARY_READER)
        self.assertEqual(owner.promote(**guards)["manifestSha256"], self.b.CANARY_SDK)
        return owner, guards

    def test_genuine_canary_restoration_then_promote_abort_reapply(self):
        h = self.host()
        worker = h.read(h.base / "script_host.py")
        canary, guards = self.canary(h)
        with self.assertRaisesRegex(RuntimeError, "canary_restoration_required"):
            h.promote(**self.guards)
        self.assertFalse(h.operation.exists())
        restored = canary.abort(**guards)
        self.assertTrue(restored["sourceRestored"])
        with self.assertRaisesRegex(RuntimeError, "prepared_identity_changed"):
            h.installer.observe_registered_source(h.base, h.upstream, owner=h.uid)
        seen = h.observe()
        self.assertEqual(seen["transitionRecordRef"], restored["transitionRecordRef"])
        self.assertEqual(h._history(), seen["restoredParentHistorySha256"])
        history = h._history()
        targets = {p: h.read(p)[0] for p in h.targets}
        self.assertEqual(len(targets), 7)
        self.assertEqual(h.promote(**self.guards)["manifestSha256"], h.sdk)
        # Once the contract changes, initial admission against the old source
        # tree would be invalid. Only retained history is checked here.
        with patch.object(h, "_legacy_observe", side_effect=AssertionError("parent checked again")):
            self.assertEqual(h.observe()["manifestSha256"], h.sdk)
            self.assertTrue(h.abort(**self.guards)["sourceRestored"])
            self.assertEqual(targets, {p: h.read(p)[0] for p in h.targets})
            self.assertEqual(h.promote(**self.guards)["manifestSha256"], h.sdk)
        self.assertEqual(h._history(), history)
        self.assertEqual(h.read(h.base / "script_host.py"), worker)

    def test_changed_canary_recovery_cannot_authorize_first_admission(self):
        h = self.host()
        canary, guards = self.canary(h)
        canary.abort(**guards)
        op, _ = canary._latest()
        path = op / "recovery/owner.json"
        h.owner.atomic(path, path.read_bytes(), 0o600)
        before = {p: h.read(p) for p in h.targets}
        with self.assertRaisesRegex(RuntimeError, "receipt_changed"):
            h.promote(**self.guards)
        self.assertFalse(h.operation.exists())
        self.assertEqual(before, {p: h.read(p) for p in h.targets})

    def test_changed_canary_history_blocks_final_reuse_and_undo(self):
        h = self.host()
        canary, guards = self.canary(h)
        canary.abort(**guards)
        h.promote(**self.guards)
        op, _ = canary._latest()
        path = op / "recovery/result.json"
        h.owner.atomic(path, path.read_bytes(), 0o600)
        before = {p: h.read(p) for p in h.targets}
        for op in (h.observe, lambda: h.promote(**self.guards), lambda: h.abort(**self.guards)):
            with self.assertRaisesRegex(RuntimeError, "parent_receipts_changed"):
                op()
        self.assertEqual(before, {p: h.read(p) for p in h.targets})

    def test_pending_pointer_write_is_recovered(self):
        h = self.host()
        with patch.object(h.r, "register_functional", side_effect=RuntimeError("power-cut")):
            with self.assertRaisesRegex(RuntimeError, "power-cut"):
                h.promote(**self.guards)
        with self.assertRaisesRegex(RuntimeError, "pending_recovery"):
            h.observe()
        self.assertTrue(h.abort(**self.guards)["sourceRestored"])
        self.assertEqual(h.observe()["manifestSha256"], self.b.PARENT_SDK)

    def test_recover_after_rename_before_receipt(self):
        h = self.host()
        save = h.save
        interrupted = {"forward", "rollback"}
        def interrupt_after(path, value):
            direction = "rollback" if path.parent.name == "recovery" else "forward"
            if path.name.endswith(".after") and direction in interrupted:
                interrupted.remove(direction)
                raise RuntimeError("interrupted_after_rename")
            return save(path, value)
        with patch.object(h, "save", side_effect=interrupt_after):
            with self.assertRaisesRegex(RuntimeError, "interrupted_after_rename"):
                h.promote(**self.guards)
            with self.assertRaisesRegex(RuntimeError, "interrupted_after_rename"):
                h.abort(**self.guards)
        self.assertTrue(h.abort(**self.guards)["sourceRestored"])
        self.assertEqual(h.observe()["manifestSha256"], self.b.PARENT_SDK)

    def test_modified_predecessor_evidence_blocks_restore(self):
        h = self.host()
        h.promote(**self.guards)
        parent_record = h.history / self.b.PARENT_SDK / "owner.json"
        h.owner.atomic(parent_record, parent_record.read_bytes(), 0o600)
        before = {p: h.read(p) for p in h.targets}
        with self.assertRaisesRegex(RuntimeError, "parent_receipts_changed"):
            h.abort(**self.guards)
        self.assertEqual(before, {p: h.read(p) for p in h.targets})

    def test_guards_and_foreign_inode(self):
        h = self.host()
        for name, reason in (("assert_preserved", "guard_failed"), ("assert_quiescent", "guard_failed"),
                             ("assert_reader", "reader_not_confirmed")):
            with self.assertRaisesRegex(RuntimeError, reason):
                h.promote(**{**self.guards, name: lambda *x: False})
        self.assertFalse(h.operation.exists())
        h.promote(**self.guards)
        target = h.targets[-1]
        h.owner.atomic(target, target.read_bytes(), 0o600)
        before = {p: h.read(p) for p in h.targets}
        with self.assertRaisesRegex(RuntimeError, "unowned_target|after_identity"):
            h.abort(**self.guards)
        self.assertEqual(before, {p: h.read(p) for p in h.targets})


if __name__ == "__main__":
    unittest.main()
