#!/usr/bin/env python3
"""Install the pinned source bundle and optional graphics addon without starting Android."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

NATIVE_APPLY_SHA256 = "256b74a271241b407425d8e44547c363881d13125709dc4ef05e7cb2caa8e305"


def inspect_addon(module, graphics, root, record, target, filename, *, root_only=False):
    module.require(record["path"] == "manager-qa/" + filename, "addon_path_invalid")
    raw, mode = module.regular(root / record["path"])
    module.require(module.sha(raw) == record["sha256"] and len(raw) == record["bytes"]
                   and mode == int(record["mode"], 8), "addon_payload_invalid")
    result = {"record": record, "target": target, "raw": raw, "mode": mode, "changed": False}
    if target is None:
        return result
    module.require(target.name == filename and target.is_absolute(), "addon_target_invalid")
    parent = target.parent.lstat()
    module.require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.geteuid()
                   and not parent.st_mode & 0o022, "addon_parent_invalid")
    if root_only:
        module.require(os.geteuid() == 0, "addon_root_required")
        graphics._parents(target)
        graphics._regular(target)
    before, before_mode = module.regular(target)
    before_sha = module.sha(before)
    module.require(before_sha in [record["sha256"], *record["before_sha256"]], "addon_preimage_mismatch")
    result.update(before=before, beforeSha256=before_sha, beforeMode=before_mode,
                  changed=before_sha != record["sha256"] or before_mode != mode)
    return result


def backup_addon(module, graphics, upstream, planned):
    if not planned["changed"]:
        return
    directory = upstream / ".xenoid/rootfs-graphics-addon-backups" / planned["beforeSha256"]
    for parent in (upstream / ".xenoid", directory.parent, directory):
        if not os.path.lexists(parent):
            parent.mkdir(mode=0o700)
        graphics._directory(parent)
    target = directory / planned["target"].name
    if os.path.lexists(target):
        old, mode = module.regular(target)
        module.require(module.sha(old) == planned["beforeSha256"] and mode == 0o600,
                       "addon_backup_mismatch")
    else:
        module.atomic(target, planned["before"], 0o600)
    metadata = directory / (planned["target"].name + ".json")
    expected = {"target": str(planned["target"]), "sha256": planned["beforeSha256"],
                "mode": planned["beforeMode"]}
    if os.path.lexists(metadata):
        raw, _ = module.regular(metadata)
        module.require(json.loads(raw) == expected, "addon_backup_mismatch")
    else:
        module.atomic(metadata, (json.dumps(expected, sort_keys=True) + "\n").encode(), 0o600)


def publish_addon(module, planned):
    if not planned["changed"]:
        return
    current, _ = module.regular(planned["target"])
    module.require(module.sha(current) == planned["beforeSha256"], "addon_preimage_changed")
    module.atomic(planned["target"], planned["raw"], planned["mode"])
    published, mode = module.regular(planned["target"])
    module.require(module.sha(published) == planned["record"]["sha256"] and mode == planned["mode"],
                   "addon_readback_invalid")


def prepare_payload(module, graphics, bundle, upstream, supplied, *, check):
    specification = graphics.manifest(bundle / "source")
    destination = upstream / ".xenoid/imports/rootfs-graphics" / specification["id"]
    if supplied is not None:
        graphics.validate_payload_directory(bundle / "source", supplied)
    if os.path.lexists(destination):
        graphics.validate_payload_directory(bundle / "source", destination)
        return False
    module.require(supplied is not None, "graphics_payload_required")
    if check:
        return True
    for parent in (upstream / ".xenoid", upstream / ".xenoid/imports", destination.parent):
        if not os.path.lexists(parent):
            parent.mkdir(mode=0o700)
        graphics._parents(parent / "unused")
    temporary = Path(tempfile.mkdtemp(prefix=".graphics-import-", dir=destination.parent))
    try:
        for row in specification["files"]:
            raw, mode = module.regular(supplied / row["path"])
            module.require(module.sha(raw) == row["sha256"] and len(raw) == row["bytes"]
                           and mode == int(row["mode"], 8), "graphics_payload_changed")
            module.atomic(temporary / row["path"], raw, mode)
        graphics.validate_payload_directory(bundle / "source", temporary)
        directories = [temporary, *(path for path in temporary.rglob("*") if path.is_dir())]
        for directory in sorted(directories, key=lambda value: len(value.parts), reverse=True):
            graphics._sync_directory(directory)
        try:
            temporary.rename(destination)
        except OSError:
            graphics.validate_payload_directory(bundle / "source", destination)
        graphics.validate_payload_directory(bundle / "source", destination)
        graphics._sync_directory(destination.parent)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--manager-addon-target", type=Path)
    parser.add_argument("--manager-host-memory-target", type=Path)
    parser.add_argument("--payload-dir", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    bundle = root / "nativebundle"
    if hashlib.sha256((bundle / "apply.py").read_bytes()).hexdigest() != NATIVE_APPLY_SHA256:
        raise RuntimeError("native_bundle_installer_changed")
    spec = importlib.util.spec_from_file_location("native_bundle", bundle / "apply.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    manifest = module.load_bundle(bundle, args.manifest_sha256)
    rollback = manifest["rootfs_graphics_rollback"]
    module.require(rollback["path"] == "rollback-instance.py", "rollback_path_invalid")
    rollback_raw, rollback_mode = module.regular(root / rollback["path"])
    module.require(module.sha(rollback_raw) == rollback["sha256"] and len(rollback_raw) == rollback["bytes"]
                   and rollback_mode == int(rollback["mode"], 8), "rollback_payload_invalid")
    upstream = args.upstream.absolute()
    module.require(upstream.is_dir() and not upstream.is_symlink(), "unsafe_upstream")
    module.inspect(upstream, manifest)
    graphics_spec = importlib.util.spec_from_file_location(
        "rootfs_graphics_payload", bundle / "source/src/xenoid/graphics_patch.py"
    )
    graphics = importlib.util.module_from_spec(graphics_spec)
    graphics_spec.loader.exec_module(graphics)
    addon = inspect_addon(module, graphics, root, manifest["rootfs_graphics_addon"],
                          args.manager_addon_target, "qa_graphics.py")
    memory_addon = inspect_addon(module, graphics, root, manifest["rootfs_graphics_host_memory_addon"],
                                 args.manager_host_memory_target, "qa_host_memory.py", root_only=True)
    payload_changed = prepare_payload(
        module, graphics, bundle, upstream,
        args.payload_dir.absolute() if args.payload_dir is not None else None, check=args.check,
    )
    if not args.check:
        for planned in (addon, memory_addon):
            backup_addon(module, graphics, upstream, planned)
    result = module.apply(upstream, bundle, args.manifest_sha256, check=args.check)
    if not args.check:
        for planned in (addon, memory_addon):
            publish_addon(module, planned)
    print(json.dumps({**result, "addonSelected": args.manager_addon_target is not None,
                      "addonChanges": int(addon["changed"]),
                      "hostMemoryAddonSelected": args.manager_host_memory_target is not None,
                      "hostMemoryAddonChanges": int(memory_addon["changed"]), "payloadChanges": int(payload_changed),
                      "runtimeCommandsExecuted": False}, sort_keys=True))


if __name__ == "__main__":
    main()
