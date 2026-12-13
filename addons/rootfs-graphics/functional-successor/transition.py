"""One exact host source update after the existing source128 installer.

The caller supplies the same reader drain and preservation guards as v3,
plus a check of the loaded controller reader. This module owns only source
files, retained overlay packages, the two registration pointers and journals.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import types

ROOT = Path(__file__).resolve().parent
BUILDER = "7bbd51f069ecef213278b056a7970b0924ed4a11858168eb4c83add129ec25bb"
SOURCE = "5b8c4a290813811e4d932b88ecb8b011fe7335a4af8b27e2c2a7aa554acdd716"
# Only an independently reviewed candidate can be installed.
REVIEWED = "2ca56331dc2580083a39049646904d48326a9827dd586b4c382f2be2b3b619d6"
PATCH = "05431537ecb6f4fd1571440580b92f68099e432068a11d9e1f13906af257a183"
CANARY = ROOT.parent / "functional-successor-canary"
CANARY_PINS = {
    "transition.py": "e425015c9aa11cdda96ed1c4a7ea61c9cc5e44db362f735726ee3656c5da087c",
    "build.py": "9684a953e5bff67f4ad9f222c4e65164e22d451baa62013568f5754cb0bb7076",
    "candidate.json": "e42f55d3dc247c0b1798759ee142dd0cc5cc96e783a7388021f937027db21a78",
    "delta.json": "47a7380b2d6eaadcc147d5743f528dd2090816a8588ded32fb3f42bf4fe5e62d",
}
SCHEMA = "dev.xenoid.host-source-transition/v1"


def need(condition, reason):
    if not condition:
        raise RuntimeError("host_transition_" + reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def trusted(path, pin):
    raw = path.read_bytes()
    need(sha(raw) == pin, "module_pin")
    mod = types.ModuleType("_host_" + path.stem)
    mod.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), mod.__dict__)
    return mod


def reviewed(source=None):
    b = trusted(ROOT / "build.py", BUILDER)
    need(REVIEWED is not None, "pending_source_review")
    if source is not None:
        candidate = b.from_directory(source)
    else:
        loader = b.builder()
        delta = json.loads(loader.pinned(ROOT / "delta.json", PATCH))
        entries = b.parent()
        payload = {}
        need(set(delta) == set(b.PATHS), "delta_scope")
        for name in b.PATHS:
            lines = entries[b.PREFIX + name][0].decode().splitlines(keepends=True)
            end = len(lines)
            for start, stop, text in reversed(delta[name]):
                need(0 <= start <= stop <= end, "delta_bounds")
                lines[start:stop] = [text]
                end = start
            payload[name] = "".join(lines).encode()
        candidate = b.build(payload)
        need(loader.pinned(ROOT / "candidate.json", REVIEWED) == candidate["reportRaw"], "candidate_drift")
    need(sha(candidate["reportRaw"]) == REVIEWED, "unreviewed_candidate")
    return b, candidate


class Transition:
    def __init__(self, base, upstream, source=None):
        self.b, self.candidate = reviewed(source)
        self.stamp = self.b.builder().stamp
        self.report = self.candidate["report"]
        self.sdk, self.native = self.report["sdk"], self.report["native"]
        self.entries = self.candidate["entries"]
        self.parent = self.b.parent()
        self.uid = os.geteuid()
        self.base = Path(base).absolute()
        self.upstream = Path(upstream).absolute()
        self.home = self.base.parent
        need(self.base == self.home / "panel-scripts" and self.upstream == self.home / "upstream",
             "host_scope")
        self.installer = trusted(ROOT.parent / "install-source.py", SOURCE)
        _, _, self.t, self.owner = self.installer.functional_source_modules(owner=self.uid)
        self.r = self.b.module(self.candidate["reader"], ROOT / "overlay_registry_successor.py")
        self.t.SOURCE_PROFILES[self.native] = {
            "sdk": self.sdk, "parentNative": self.b.PARENT, "parentSdk": self.b.PARENT_SDK,
            "count": 128, "parentKind": "functional", "parentCount": 128,
        }
        self.t.source_profile(self.r, self.native)
        self.gfx = self.base / self.r.POINTER
        self.sdk_pointer = self.base / self.r.SDK_POINTER
        self.history = self.home / "functional-source-history"
        self.operation = self.history / self.sdk
        self.journals = self.upstream / ".xenoid/native-source-bundles"
        self.targets = [self.upstream / p for p in self.b.PATHS] + [self.gfx, self.sdk_pointer]
        self.untouched = {self.upstream / row["path"] for row in
                          self.r.doc(self.parent[self.b.NATIVE_KEY][0])["files"]
                          if row["path"] not in self.b.PATHS}
        for path in (self.home, self.base, self.upstream, self.history, self.journals):
            self.directory(path)

    def directory(self, path):
        need(path.resolve(strict=True) == path, "directory_alias")
        self.r.directory(path, owner=self.uid)

    def read(self, path):
        need(path.resolve(strict=True) == path, "file_alias")
        before = path.lstat()
        need(stat.S_ISREG(before.st_mode), "nonregular")
        data, ref = self.t.ref(self.r, path, self.uid)
        need(ref["full9"] == list(self.stamp(before)), "read_raced")
        return data, ref

    def doc(self, path):
        raw, ref = self.read(path)
        need(ref["mode"] == 0o600, "receipt_mode")
        return self.r.doc(raw)

    def save(self, path, value):
        raw = value if type(value) is bytes else self.t.enc(value)
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600), "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        self.r.sync(path.parent)
        actual, ref = self.read(path)
        need(actual == raw and ref["mode"] == 0o600, "receipt_readback")
        return ref

    def _canary_folders(self):
        folders = (self.history / self.b.CANARY_SDK,
                   self.journals / self.b.CANARY_NATIVE,
                   self.home / "graphics-addon-overlays" / self.b.CANARY_NATIVE,
                   self.home / "sdk-compat-overlays" / self.b.CANARY_SDK)
        if not any(os.path.lexists(p) for p in folders):
            return ()
        need(all(os.path.lexists(p) for p in folders), "incomplete_canary_history")
        for folder in folders:
            self.directory(folder)
        return folders

    def _legacy_observe(self):
        """Only first admission may inspect an earlier restored source tree.

        A genuine restoration has new inodes. The earlier owner authenticates
        their physical postimages and prior commit under our shared lock. Once
        the five sources change we check only the frozen history, never replay
        this observation against a different generation of live files.
        """
        if self._canary_folders():
            history = self._history()
            old = trusted(CANARY / "transition.py", CANARY_PINS["transition.py"])
            prior = old.Transition(self.base, self.upstream)
            need(prior.sdk == self.b.CANARY_SDK and prior.native == self.b.CANARY_NATIVE
                 and old.REVIEWED == CANARY_PINS["candidate.json"], "canary_owner_binding")
            op, _ = prior._latest()
            need(op is not None and os.path.lexists(op / "result.json")
                 and os.path.lexists(op / "recovery/result.json"), "canary_restoration_required")
            prior.t.closed_owner(prior.doc(op / "source-write-intent.json")["owner"])
            prior.t.closed_owner(prior.doc(op / "recovery/owner.json"))
            seen = prior._observe(op)
            need(seen.get("sourceRestored") is True
                 and seen["transitionRecordRef"] == self.read(op / "recovery/result.json")[1]
                 and self._history() == history, "canary_restoration_changed")
            return {**seen, "restoredParentHistorySha256": history}
        return self.installer.observe_registered_source(self.base, self.upstream, owner=self.uid)

    def _admit(self):
        parent = self.history / self.b.PARENT_SDK
        self.directory(parent)
        need(not os.path.lexists(parent / "recovery"), "parent_recovery")
        actor = self.doc(parent / "owner.json")
        need(actor["schema"] == self.t.SCHEMA and actor["native"] == self.b.PARENT
             and actor["sdk"] == self.b.PARENT_SDK, "parent_owner")
        self.t.closed_owner(actor["owner"])
        seen = self._legacy_observe()
        need(seen.get("ok") is True and seen.get("readOnly") is True
             and seen.get("state") == "committed" and seen["nativeFilesVerified"] == 128
             and seen["nativeManifestSha256"] == self.b.PARENT
             and seen["manifestSha256"] == self.b.PARENT_SDK
             and seen["sdkSha256"] == self.b.WORKER and seen["sdkChanges"] == 0
             and seen["registrationChanges"] == 0, "predecessor")
        self._verify(False)
        return seen

    def _history(self):
        """Freeze prior operation and journal, plus their external protected refs."""
        root = self.history / self.b.PARENT_SDK
        paths = self.untouched | {self.base / name for name in (*self.r.NAMES, "script_host.py")}
        for folder in (root, self.journals / self.b.PARENT,
                       self.home / "graphics-addon-overlays" / self.b.PARENT,
                       self.home / "sdk-compat-overlays" / self.b.PARENT_SDK,
                       *self._canary_folders()):
            self.directory(folder)
            for path in folder.rglob("*"):
                need(not path.is_symlink(), "history_alias")
                if path.is_dir():
                    self.directory(path)
                else:
                    paths.add(path)
        record = self.doc(root / "result.json")
        paths.update(Path(row["path"]) for row in record["protectedOldHistoryRefs"])
        need(len(paths) <= 4096 and not paths.intersection(self.targets), "history_scope")
        refs = {str(p): self.read(p)[1] for p in sorted(paths)}
        need(sum(row["bytes"] for row in refs.values()) <= 64 * 1024**2, "history_bound")
        return sha(self.t.enc(refs))

    def _verify(self, child):
        entries = self.entries if child else self.parent
        sdk = self.sdk if child else self.b.PARENT_SDK
        native = self.native if child else self.b.PARENT
        raw = entries[self.b.NATIVE_KEY][0]
        self.t.verify_sources(self.r, self.upstream, raw, owner=self.uid)
        need(self.t.selected(self.r, self.base, owner=self.uid) == sdk, "selected_sdk")
        worker = self.r._sdk_package(self.base, owner=self.uid)
        need(self.r.regular(self.base / "script_host.py", owner=self.uid) == worker, "worker_changed")
        package = self.home / "graphics-addon-overlays" / native
        self.directory(package)
        need(self.r.regular(package / "native-manifest.json", owner=self.uid) == (raw, 0o600),
             "graphics_manifest")
        for name, row in self.r.rows(self.r.doc(raw)).items():
            for directory in (self.base, package):
                need(self.r.regular(directory / name, owner=self.uid) == entries[row["path"]], "graphics_qa")
        journal = self.doc(self.journals / native / "journal.json")
        need(journal["manifest_sha256"] == native and journal["complete"] is True
             and len(journal["completed"]) == 128
             and set(journal["completed"]) == {row["path"] for row in self.r.doc(raw)["files"]},
             "incomplete_native_journal")

    def _pointer(self, path, child):
        if path == self.gfx:
            doc = {"schema": self.r.SCHEMA,
                   "nativeManifestSha256": self.native if child else self.b.PARENT}
        else:
            doc = {"schema": self.r.SDK_SCHEMA,
                   "manifestSha256": self.sdk if child else self.b.PARENT_SDK}
        return (json.dumps(doc, sort_keys=True) + "\n").encode(), 0o600

    def _expected(self, path, child):
        if path in (self.gfx, self.sdk_pointer):
            return self._pointer(path, child)
        entries = self.entries if child else self.parent
        return entries[self.b.PREFIX + path.relative_to(self.upstream).as_posix()]

    def _receipt(self, folder, path, kind):
        return folder / (sha(str(path).encode()) + "." + kind)

    def _capture(self, op, observed, previous):
        """All five source and two pointer preimages precede every write."""
        with tempfile.TemporaryDirectory(prefix=".host-intent-", dir=self.history) as name:
            folder = Path(name)
            before, backups = {}, {}
            for path in self.targets:
                raw, row = self.read(path)
                need((raw, row["mode"]) == self._expected(path, False), "parent_target")
                before[str(path)] = row
                saved = self._receipt(folder, path, "before")
                ref = self.save(saved, raw)
                backups[str(path)] = {**ref, "path": str(op / saved.name)}
            intent = {"schema": SCHEMA, "owner": self.t.proc_identity(os.getpid()),
                      "reviewed": REVIEWED, "parentHistory": self._history(),
                      "previousRestoration": previous, "before": before, "backups": backups,
                      "originalObservation": observed}
            self.save(folder / "source-write-intent.json", intent)
            need(not os.path.lexists(op), "attempt_exists")
            folder.rename(op)
            self.r.sync(op.parent)
            self.r.sync(self.history)
            return intent

    def _intent(self, op):
        intent = self.doc(op / "source-write-intent.json")
        names = {str(p) for p in self.targets}
        need(intent["schema"] == SCHEMA and intent["reviewed"] == REVIEWED
             and set(intent["before"]) == set(intent["backups"]) == names, "intent_scope")
        need(intent["parentHistory"] == self._history(), "parent_receipts_changed")
        for path in self.targets:
            raw, row = self.read(self._receipt(op, path, "before"))
            original = intent["before"][str(path)]
            need(row == intent["backups"][str(path)] and original["path"] == str(path)
                 and sha(raw) == original["sha256"]
                 and (raw, original["mode"]) == self._expected(path, False), "invalid_preimage")
        return intent

    def _owned(self, folder, path, observed, child, *, complete):
        prepared = self.doc(self._receipt(folder, path, "prepared"))
        expected, mode = self._expected(path, child)
        tmp = Path(prepared["path"])
        need(tmp.parent == path.parent and tmp.name.startswith("." + path.name + ".")
             and not os.path.lexists(tmp) and observed["path"] == str(path)
             and observed["sha256"] == sha(expected) and observed["mode"] == mode
             and self.t._qa_prepared_matches(prepared, observed), "unowned_target")
        after = self._receipt(folder, path, "after")
        if complete or os.path.lexists(after):
            need(self.doc(after) == observed, "after_identity")

    def _write(self, folder, path, old, child):
        raw, mode = self._expected(path, child)
        def prepared(temp):
            data, record = self.read(temp)
            need((data, record["mode"]) == (raw, mode), "prepared_payload")
            self.save(self._receipt(folder, path, "prepared"), record)
            need(self.read(path)[1] == old, "target_raced")
        self.owner.atomic(path, raw, mode, prepared=prepared)
        current = self.read(path)[1]
        self._owned(folder, path, current, child, complete=False)
        self.save(self._receipt(folder, path, "after"), current)

    def _install(self, op, intent, state, bundle, check):
        before = intent["before"]
        def write(path, raw, mode):
            need(path in self.targets and (raw, mode) == self._expected(path, True), "write_scope")
            self._write(op, path, before[str(path)], True)
        manifest = self.owner.load_bundle(bundle, self.native)
        self.owner._apply_locked(self.upstream, bundle, self.native, manifest, state,
                                 source_writer=write)
        check()
        # The existing registry owns package validation and both registrations.
        # Route only its two final pointer publications through the same receipt writer.
        publish = self.r.publish
        def owned_publish(path, raw, mode):
            if path in (self.gfx, self.sdk_pointer):
                write(path, raw, mode)
            else:
                publish(path, raw, mode)
        self.r.publish = owned_publish
        try:
            scripts = {name: self.read(self.base / name)[0] for name in self.r.NAMES}
            self.r.register(self.base, self.entries[self.b.NATIVE_KEY][0], scripts, owner=self.uid)
            self.r.register_functional(self.base, self.entries[self.b.SDK_KEY][0],
                                       self.read(self.base / "script_host.py")[0],
                                       owner=self.uid, previous_manifest_sha256=self.b.PARENT_SDK)
        finally:
            self.r.publish = publish
        self._verify(True)
        check()

    def _latest(self):
        if not os.path.lexists(self.operation):
            return None, 1
        self.directory(self.operation)
        attempts = sorted(self.operation.iterdir())
        for n, op in enumerate(attempts, 1):
            self.directory(op)
            need(op.name == f"attempt-{n:06d}", "operation_sequence")
            if n > 1:
                previous = attempts[n - 2]
                receipt = previous / "recovery/result.json"
                need(self.doc(op / "source-write-intent.json")["previousRestoration"] == self.read(receipt)[1],
                     "restoration_chain")
                old = self.doc(receipt)
                need(old["ownershipSha256"] == self._proofs(previous)
                     and old["restorationSha256"] == self._proofs(previous / "recovery"),
                     "earlier_attempt_changed")
        return (attempts[-1] if attempts else None), len(attempts) + 1

    def _proofs(self, op):
        refs = []
        for p in sorted(op.iterdir()):
            if p.name not in ("result.json", "recovery"):
                refs.append(self.read(p)[1])
        return sha(self.t.enc(refs))

    def _result(self, op, child):
        self._verify(child)
        intent = self._intent(op)
        if child:
            for path in self.targets:
                self._owned(op, path, self.read(path)[1], True, complete=True)
        else:
            for path in self.targets:
                actual = self.read(path)[1]
                if actual != intent["before"][str(path)]:
                    self._owned(op / "recovery", path, actual, False, complete=True)
        return {
            "schema": SCHEMA, "ok": True, "phase": "committed" if child else "prior-source-restored",
            "beforeNativeManifestSha256": self.b.PARENT, "beforeSdkManifestSha256": self.b.PARENT_SDK,
            "afterNativeManifestSha256": self.native if child else self.b.PARENT,
            "afterSdkManifestSha256": self.sdk if child else self.b.PARENT_SDK,
            "sourceFiles": 128, "workerSha256": self.b.WORKER, "runtimeOrSdkControlsPerformed": False,
            "originalParentReceiptsModified": False, "ownershipSha256": self._proofs(op),
            "restorationSha256": None if child else self._proofs(op / "recovery"),
            "priorCommit": (self.read(op / "result.json")[1]
                            if not child and os.path.lexists(op / "result.json") else None),
            "targets": {str(p): self.read(p)[1] for p in self.targets},
        }

    def _observe(self, op):
        if op is None:
            return self._admit()
        child = not os.path.lexists(op / "recovery")
        folder = op if child else op / "recovery"
        self.directory(folder)
        need(os.path.lexists(folder / "result.json"), "pending_recovery")
        result = self.doc(folder / "result.json")
        need(self._result(op, child) == result, "receipt_changed")
        return {"ok": True, "readOnly": True, "state": "committed",
                "manifestSha256": result["afterSdkManifestSha256"], "sdkSha256": self.b.WORKER,
                "nativeManifestSha256": result["afterNativeManifestSha256"],
                "nativeFilesVerified": 128, "managerFilesVerified": 2, "sdkChanges": 0,
                "registrationChanges": 0, "sourceRestored": not child,
                "transitionRecordRef": self.read(folder / "result.json")[1]}

    @contextmanager
    def _locked(self, *, write):
        with os.fdopen(os.open(self.base / ".installer-lock", os.O_RDWR | os.O_NOFOLLOW), "r+b") as lock:
            meta = os.fstat(lock.fileno())
            need(stat.S_ISREG(meta.st_mode) and meta.st_uid == self.uid and meta.st_nlink == 1
                 and not meta.st_mode & 0o022, "installer_lock")
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            def exclusive():
                need(write, "read_only")
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield exclusive

    @contextmanager
    def _bundle(self):
        with tempfile.TemporaryDirectory(prefix="xenoid-host-source-") as temp:
            root = Path(temp).resolve()
            for name, (raw, mode) in self.entries.items():
                if name.startswith("nativebundle/"):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
                    path.chmod(mode)
            yield root / "nativebundle"

    def _guards(self, assert_quiescent, assert_preserved, assert_reader):
        need(all(callable(f) for f in (assert_quiescent, assert_preserved, assert_reader)),
             "caller_guards_required")
        def check():
            need(not os.path.lexists(self.home / "input-addon/prestart.json"), "active_input_descriptor")
            need(assert_quiescent() is not False and assert_preserved() is not False, "guard_failed")
            need(assert_reader(self.report["readerSha256"]) is True, "reader_not_confirmed")
        return check

    def observe(self):
        """Read either exact predecessor route, committed child, or owned restoration."""
        with self._locked(write=False):
            return self._observe(self._latest()[0])

    def promote(self, *, assert_quiescent, assert_preserved, assert_reader):
        check = self._guards(assert_quiescent, assert_preserved, assert_reader)
        check()
        with self._bundle() as bundle, self.owner.locked(self.upstream) as state, self._locked(write=True) as exclusive:
            latest, number = self._latest()
            observed = self._observe(latest)
            if observed["manifestSha256"] == self.sdk:
                return observed
            previous = None if latest is None else self.read(latest / "recovery/result.json")[1]
            parent = self._history()
            if latest is None and (self._canary_folders() or "restoredParentHistorySha256" in observed):
                need(observed.get("restoredParentHistorySha256") == parent, "restored_parent_changed")
            manifest = self.owner.load_bundle(bundle, self.native)
            plan = self.owner.inspect(self.upstream, manifest)
            need({item["record"]["path"] for item in plan if item["change"]} == set(self.b.PATHS),
                 "source_plan")
            # Validate the frozen observer under a shared lock, then close the
            # upgrade race over every predecessor fact before creating the intent.
            original = {str(p): self.read(p)[1] for p in self.targets}
            exclusive()
            check()
            need(self._latest() == (latest, number) and self._history() == parent and
                 all(self.read(p)[1] == original[str(p)] for p in self.targets), "parent_changed")
            self._verify(False)
            if latest is None:
                need(not os.path.lexists(self.journals / self.native), "unowned_child_journal")
            if not os.path.lexists(self.operation):
                self.operation.mkdir(mode=0o700)
                self.r.sync(self.history)
            op = self.operation / f"attempt-{number:06d}"
            intent = self._capture(op, observed, previous)
            need(self._intent(op) == intent and intent["parentHistory"] == parent
                 and intent["before"] == original, "backup_changed")
            check()
            self._install(op, intent, state, bundle, check)
            self.save(op / "result.json", self._result(op, True))
            return self._observe(op)

    def abort(self, *, assert_quiescent, assert_preserved, assert_reader):
        """Recover interrupted writes or undo a committed source-only promotion.

        A pristine parent, a prepared rename and a completed rename each have a
        separate identity check. An unrelated replacement is never overwritten.
        """
        check = self._guards(assert_quiescent, assert_preserved, assert_reader)
        check()
        with self.owner.locked(self.upstream), self._locked(write=True) as exclusive:
            exclusive()
            op, _ = self._latest()
            need(op is not None, "no_operation")
            recovery = op / "recovery"
            if os.path.lexists(recovery / "result.json"):
                return self._observe(op)
            intent = self._intent(op)
            if intent["owner"] != self.t.proc_identity(os.getpid()):
                self.t.closed_owner(intent["owner"])
            if os.path.lexists(op / "result.json") and not os.path.lexists(recovery):
                self._observe(op)
            pending = {}
            restored = {}
            # Validate the entire target set before restoring even one member.
            for path in self.targets:
                actual = self.read(path)[1]
                if actual == intent["before"][str(path)]:
                    need(not os.path.lexists(self._receipt(op, path, "after")), "restored_without_owner")
                elif actual["sha256"] == intent["before"][str(path)]["sha256"]:
                    self._owned(recovery, path, actual, False, complete=False)
                    restored[path] = actual
                else:
                    self._owned(op, path, actual, True, complete=False)
                    pending[path] = actual
            check()
            if not os.path.lexists(recovery):
                recovery.mkdir(mode=0o700)
                self.r.sync(op)
                self.save(recovery / "owner.json", self.t.proc_identity(os.getpid()))
            self.directory(recovery)
            for path, actual in restored.items():
                after = self._receipt(recovery, path, "after")
                if not os.path.lexists(after):
                    self.save(after, actual)
            for path, actual in pending.items():
                prepared = self._receipt(recovery, path, "prepared")
                if os.path.lexists(prepared):
                    # An interrupted prepare did not replace this child-owned inode.
                    # Retain the prior prepare receipt before retrying the write.
                    need(not os.path.lexists(self._receipt(recovery, path, "after")), "recovery_drift")
                    previous = self.read(prepared)[1]
                    archived = prepared.with_suffix(".interrupted-" + sha(self.t.enc(previous)))
                    need(not os.path.lexists(archived), "interrupted_receipt_collision")
                    prepared.rename(archived)
                    self.r.sync(recovery)
                self._write(recovery, path, actual, False)
            check()
            self.save(recovery / "result.json", self._result(op, False))
            return self._observe(op)
