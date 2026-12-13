"""Normal installer adapter for a qualified source-only successor.

A fresh host completes the original pinned installer in a separate process.
The final phase retains its validation, graphics selection and official create
tail. It replaces only the source transaction, using the successor owner.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import types

HERE = Path(__file__).resolve().parent
PREFIX = Path("/opt/xenoid-fleet")
LEGACY_DESCRIPTOR = "4df0a89a1ede41e58874d0cf08ced29b55f5b201d7175c8dc1e562e89cba1250"
LEGACY_PROGRAM = "ada5991798fdcf76a0090c46cc2bf9a7c5ea5e47460130421d142097760c57ff"
TRANSITION = "1bed044a09f9f050230a5cb6e58112e5e5c7f8d523f9c702f8b4e82a93806d66"
CONTROLLERS = ("ca62f27dd6926f3635640bc92ef3e28129b6c688e44c839e7da5a63e852b718a",
               "292da4fb07bad3736b3f9df6509c7f3338350ac186515c0e5e3e0b63bd21ac9b")
SCHEMA = "dev.xenoid.normal-host-successor/v1"
TAG = "rootfs-graphics-addon-v4"


def need(ok, message):
    if not ok:
        raise RuntimeError("normal_successor_" + message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load(path, digest):
    raw = path.read_bytes()
    need(sha(raw) == digest, "program_pin")
    mod = types.ModuleType("_normal_" + path.stem)
    mod.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), mod.__dict__)
    return mod


def release(raw, expected_sha, candidate, *, check=False):
    """The entry pins this descriptor. A check never authorizes activation."""
    need(sha(raw) == expected_sha, "descriptor_pin")
    manifest = json.loads(raw)
    need(manifest["schema"] == SCHEMA and manifest["tag"] == TAG
         and manifest["parentReleaseSha256"] == LEGACY_DESCRIPTOR
         and manifest["candidate"] == candidate
         and manifest["acceptedControllerSources"] == list(CONTROLLERS), "release_scope")
    active = manifest["runtimeQualified"] is True and manifest["defaultActivation"] is True
    proof = manifest["qualification"]
    if active:
        need(type(proof) is dict and proof.get("currentLiveControllerSha256") in CONTROLLERS,
             "controller_evidence")
        refs = proof.get("evidenceDigests")
        need(type(refs) is dict and refs and all(type(k) is str and k and type(v) is str
             and re.fullmatch("[0-9a-f]{64}", v) for k, v in refs.items()), "qualification_evidence")
    else:
        need(check and manifest["defaultActivation"] is False
             and manifest["runtimeQualified"] is False and proof is None, "release_held")
    return manifest


def ready(value, candidate):
    need(value.get("ok") is True and value.get("readOnly") is True
         and value.get("state") == "committed" and value.get("nativeFilesVerified") == 128
         and value.get("manifestSha256") == candidate["sdk"]
         and value.get("nativeManifestSha256") == candidate["native"]
         and value.get("sdkSha256") == candidate["workerSha256"]
         and value.get("sdkChanges") == value.get("registrationChanges") == 0,
         "source_observation")
    return value


def transaction(host, owner, manifest, *, fresh_default, recover=False, rollback=False):
    """Called under the original installer lock. Service intent has its own record."""
    need(not (recover and rollback), "conflicting_recovery")
    candidate = manifest["candidate"]
    need(manifest["runtimeQualified"] is True and manifest["defaultActivation"] is True,
         "release_held")
    def reader(pin):
        return (pin == candidate["readerSha256"] and
                manifest["qualification"]["currentLiveControllerSha256"] in CONTROLLERS)
    need(reader(owner.report["readerSha256"]), "reader_binding")
    need(not host.readers_pending(), "parent_reader_plan_open")
    host.state = host.state.parent / "functional-successor-default"
    pending = host.readers_pending()
    need(not pending or recover, "explicit_reader_recovery_required")
    try:
        seen = owner.observe()
    except RuntimeError as error:
        if str(error) != "host_transition_pending_recovery" or not recover:
            raise
        seen = None
    if seen is not None and seen["manifestSha256"] == candidate["sdk"]:
        ready(seen, candidate)
        if not (rollback or recover):
            before = host.snapshot()
            host.compare(before, host.snapshot())
            fresh = fresh_default()
            verified = ready(owner.observe(), candidate)
            return {"schema": SCHEMA, "ok": True, "reused": True, "hostSourceReady": True,
                    "sourceObservation": verified, "sdkOrDeviceControlsPerformed": False,
                    "futureGraphicsDefault": fresh, "newDeviceCreated": False}
    elif seen is not None:
        need(seen["manifestSha256"] == candidate["parentSdk"]
             and seen["nativeManifestSha256"] == candidate["parentNative"], "unknown_parent")
    need(not recover or pending or seen is None, "recovery_not_pending")
    need(not rollback or seen["manifestSha256"] == candidate["sdk"], "no_committed_child")
    host.O.private_directory(host.state)
    with host.drained():
        host.quiescent()
        before = host.snapshot()
        host.record("before", before)
        def preserve():
            return host.compare(before, host.snapshot())
        guards = {"assert_quiescent": host.quiescent, "assert_preserved": preserve,
                  "assert_reader": reader}
        fresh = None
        if rollback or seen is None:
            restored = owner.abort(**guards)
            need(restored.get("sourceRestored") is True and
                 restored["manifestSha256"] == candidate["parentSdk"], "restore_unverified")
            seen = owner.observe()
            need(seen == restored, "restored_observation_changed")
        elif not recover:
            host.record("successor-intent", {"native": candidate["native"], "sdk": candidate["sdk"]})
            ready(owner.promote(**guards), candidate)
            host.quiescent()
            preserve()
            seen = ready(owner.observe(), candidate)
            host.record("successor-committed", seen)
            fresh = fresh_default()
        host.quiescent()
        preserve()
        need(owner.observe() == seen, "source_changed")
        host.restore()
        host.after_restore(before)
        host.record("complete", {"sourceObservation": seen, "ownedReaderRecovery": recover,
                                 "explicitRollback": rollback})
    return {"schema": SCHEMA, "ok": True, "reused": False,
            "hostSourceReady": not (rollback or recover), "sourceObservation": seen,
            "ownedRecovery": recover, "explicitRollback": rollback,
            "futureGraphicsDefault": fresh, "newDeviceCreated": False}


def route(prefix, candidate, *, recover, rollback):
    """Route before invoking any parent writer, including on an interrupted host."""
    op = prefix / "functional-source-history" / candidate["sdk"]
    canary = candidate["preservedCanary"]["sdk"]
    canary_op = prefix / "functional-source-history" / canary
    plan = prefix / "functional-successor-default/reader-plan.json"
    pointer = prefix / "panel-scripts/.sdk-compat-overlay.json"
    child_history = os.path.lexists(op) or os.path.lexists(plan)
    if os.path.lexists(pointer):
        need(pointer.is_file() and not pointer.is_symlink() and pointer.stat().st_size <= 4096,
             "pointer_shape")
        selected = json.loads(pointer.read_bytes())["manifestSha256"]
        need(selected != canary, "canary_requires_original_restoration")
        if selected == candidate["sdk"]:
            need(child_history, "child_history_missing")
        if selected == candidate["parentSdk"] and not recover:
            child_history = True
    if child_history or os.path.lexists(canary_op):
        need((prefix / "xenoid-fleet").is_file(), "base_missing_on_registered_host")
        return "successor"
    need(not rollback, "no_committed_child")
    return "parent-recovery" if recover else "bootstrap"


@contextmanager
def arguments(argv):
    old = sys.argv
    try:
        sys.argv = argv
        yield
    finally:
        sys.argv = old


def main(args):
    legacy = HERE / "v3/install.py"
    descriptor = HERE / "v3-release.json"
    prior = load(legacy, LEGACY_PROGRAM)
    t = load(HERE / "patch/functional-successor/transition.py", TRANSITION)
    candidate = t.reviewed()[1]["report"]
    manifest = release(args.release.read_bytes(), args.release_sha256, candidate, check=args.check)
    parent = prior.release(descriptor.read_bytes(), LEGACY_DESCRIPTOR)
    need(manifest["archives"] == parent["archives"], "original_assets")
    argv = [str(legacy), "--manifest", str(descriptor), "--manifest-sha256", LEGACY_DESCRIPTOR,
            "--asset-root", str(args.asset_root)]
    if args.check:
        with arguments(argv + ["--check"]):
            result = prior.main()
        return {**result, "schema": SCHEMA, "successorChecked": True,
                "successorQualified": manifest["runtimeQualified"]}
    mode = route(PREFIX, candidate, recover=args.recover_owned, rollback=args.rollback_successor)
    if mode != "successor":
        first = [sys.executable, "-B", *argv, "--install-only"]
        if args.accept_android_licenses:
            first.append("--accept-android-licenses")
        if mode == "parent-recovery":
            first.append("--recover-owned")
        subprocess.run(first, check=True)
        if mode == "parent-recovery":
            return {"ok": True, "schema": SCHEMA, "parentRecovery": True, "hostSourceReady": False}
    need((PREFIX / "xenoid-fleet").is_file(), "base_not_ready")
    # Keep the original argument parser, receipt selection, validation, install
    # lock and official create tail. The second pass never calls a parent writer.
    def child(host, *, recover, fresh_default):
        owner = t.Transition(host.base, host.upstream)
        return transaction(host, owner, manifest, fresh_default=fresh_default,
                           recover=recover, rollback=args.rollback_successor)
    prior.transaction = child
    if args.install_only or args.rollback_successor or args.recover_owned:
        argv.append("--install-only")
    if args.recover_owned:
        argv.append("--recover-owned")
    with arguments(argv):
        return prior.main()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--release-sha256", required=True)
    parser.add_argument("--asset-root", type=Path, required=True)
    parser.add_argument("--accept-android-licenses", action="store_true")
    parser.add_argument("--install-only", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--recover-owned", action="store_true")
    modes.add_argument("--rollback-successor", action="store_true")
    print(json.dumps(main(parser.parse_args()), sort_keys=True))
