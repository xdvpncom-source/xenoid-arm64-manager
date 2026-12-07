#!/usr/bin/env python3
"""Apply the pinned controller layers in order, preserving their own backups."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import stat

HERE = Path(__file__).resolve().parent
PINS = {
    "maintenance/install-maintenance-tail.py": "c5f3b73c345a6850b9735741382149d62914952318c214c93b784f63c91e6b46",
    "maintenance/device_scripts.py": "a24f20f790aa621eb0f2594b2aae393c68978d29a2b1b2c0919cb2626d8875bf",
    "maintenance/maintenance_tail.py": "a49aace7d94a5af1711b39de7ce8f583ac3bc52b56a9b77cd6a10b1cc9e2f2ba",
    "sdk/install-controller-sdk-overlay.py": '2c1dbb4d11dedcfdabdf413b301aedfadc30b96517ffbba1b9089d7e4e9c4ea6',
}
BASE_SDK = "e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f"
FINAL = 'a386a3f57359b60e0a123de0d134f519b5afafa1fb4cb8bc2dea657132feae8d'


def need(value, code):
    if not value:
        raise RuntimeError("controller_addon_" + code)


def regular(path, owner):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        before = os.fstat(stream.fileno())
        raw = stream.read(4 * 1024 * 1024 + 1)
        after = os.fstat(stream.fileno())
    fields = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    need(stat.S_ISREG(before.st_mode) and before.st_uid == owner and before.st_nlink == 1
         and not before.st_mode & 0o022 and len(raw) == before.st_size <= 4 * 1024 * 1024
         and fields(before) == fields(after), "untrusted_file")
    return raw


def load_layers(payload, owner):
    for parent in (payload, payload / "maintenance", payload / "sdk"):
        info = parent.lstat()
        need(stat.S_ISDIR(info.st_mode) and not parent.is_symlink() and info.st_uid == owner
             and not info.st_mode & 0o022, "untrusted_payload_directory")
    for relative, pin in PINS.items():
        need(hashlib.sha256(regular(payload / relative, owner)).hexdigest() == pin,
             "payload_pin_mismatch")
    modules = []
    for name, relative in (("controller_tail_layer", "maintenance/install-maintenance-tail.py"),
                           ("controller_sdk_layer", "sdk/install-controller-sdk-overlay.py")):
        path = payload / relative
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules.append(module)
    tail, sdk = modules
    candidate = regular(payload / "maintenance/device_scripts.py", owner)
    need(sdk.patched(candidate) and sdk.AFTER_SHA == FINAL and sdk.BEFORE_SHA == tail.SOURCE,
         "layer_mismatch")
    return tail, sdk


def active_operations(database):
    need(database.is_file(), "database_missing")
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=3)
    try:
        db.execute("PRAGMA query_only=ON")
        jobs = db.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0]
        dispatches = db.execute("SELECT COUNT(*) FROM device_script_runs WHERE phase IN ('new','sending')").fetchone()[0]
        return jobs + dispatches
    finally:
        db.close()


def operate(controller_root, tail_archive, sdk_archive, *, mode, restart=False,
            payload=HERE, owner=0, service=None, job_check=None):
    need(mode in {"check", "apply"}, "mode_invalid")
    tail, sdk = load_layers(payload, owner)
    root = controller_root.resolve(strict=True)
    current = hashlib.sha256(regular(root / "device_scripts.py", owner)).hexdigest()
    need(current in {tail.ORIGINAL, tail.OVERLAY, tail.SOURCE, FINAL}, "unrecognized_source")
    need(hashlib.sha256(regular(root / "script_host.py", owner)).hexdigest() == BASE_SDK,
         "global_sdk_changed")
    check = job_check or (lambda: active_operations(Path("/var/lib/xenoid-fleet-control/fleet.sqlite3")))
    results = []
    def release_current():
        need(controller_root.resolve(strict=True) == root, "controller_release_changed")
    release_current()
    if current != FINAL:
        results.append(tail.operate(controller_root, tail_archive, mode=mode, restart=restart,
                       owner=owner, service=service, job_check=check,
                       payload_root=payload / "maintenance"))
        release_current()
    if mode == "check" and current not in {tail.SOURCE, FINAL}:
        # The exact second-layer source was validated above. Its installed-file
        # preconditions become true only after the first layer is committed.
        results.append({"ok": True, "check": True, "requiresFirstLayer": True,
                        "beforeSha256": tail.SOURCE, "afterSha256": FINAL})
    else:
        release_current()
        results.append(sdk.operate(controller_root, sdk_archive, mode=mode, restart=restart,
                       owner=owner, service=service, job_check=check))
        release_current()
    if mode == "apply":
        need(hashlib.sha256(regular(root / "device_scripts.py", owner)).hexdigest() == FINAL,
             "final_source_changed")
    return {"ok": True, "check": mode == "check", "sourceSha256": FINAL,
            "layers": results, "databaseChanged": False, "deviceStateChanged": False,
            "globalSdkChanged": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controller-root", type=Path, default=Path("/opt/xenoid-fleet-panel/current"))
    parser.add_argument("--tail-archive", type=Path,
                        default=Path("/var/lib/xenoid-fleet-control/controller-maintenance-tail") / PINS["maintenance/device_scripts.py"] / PINS["maintenance/maintenance_tail.py"])
    parser.add_argument("--sdk-archive", type=Path,
                        default=Path("/var/lib/xenoid-controller-sdk-overlay") / FINAL)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--apply", action="store_true")
    parser.add_argument("--restart-controller", action="store_true")
    args = parser.parse_args()
    need(os.geteuid() == 0, "root_required")
    print(json.dumps(operate(args.controller_root, args.tail_archive, args.sdk_archive,
          mode="check" if args.check else "apply", restart=args.restart_controller), sort_keys=True))


if __name__ == "__main__":
    main()
