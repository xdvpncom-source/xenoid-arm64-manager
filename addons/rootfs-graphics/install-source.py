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


import types as _integration_types
def _integration_need(value, code):
 if not value:raise RuntimeError('manager_source_integration_'+code)
def _integration_stamp(s):return(s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
def _integration_raw(path, pin, owner):
 path=Path(path);s=path.lstat();_integration_need(path.resolve(strict=True)==path and stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022 and s.st_size<=2*1024**2,'module_trust')
 with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb')as f:raw=f.read(2*1024**2+1);a=os.fstat(f.fileno())
 _integration_need(_integration_stamp(s)==_integration_stamp(a)==_integration_stamp(path.lstat())and len(raw)==s.st_size and(hashlib.sha256(raw).hexdigest(),len(raw))==tuple(pin),'module_pin_or_identity')
 return raw
def _integration_module(raw, path, name, extra=None):
 value=_integration_types.ModuleType(name);value.__file__=str(path)
 if extra:value.__dict__.update(extra)
 exec(compile(raw,str(path),'exec'),value.__dict__);return value

NATIVE_APPLY_SHA256 = 'a99fa2abbef1fe72de2c8bceb542b7996662b3b078b0e668df56c548b65d6183'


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


def source_transition(module, args):
    """Validate complete opt-in bindings before any payload/source publication."""
    if args.inspect_native_source_transition or args.rollback_native_source_transition:
        module.require(args.source_transition_id is not None and not args.check
                       and args.previous_manifest is None and args.previous_manifest_sha256 is None
                       and args.manager_addon_target is None and args.manager_host_memory_target is None
                       and args.payload_dir is None, "source_transition_action_binding")
        module.require(not args.rollback_native_source_transition or args.source_receipt_sha256 is not None,
                       "source_transition_receipt_required")
        return None
    values = (args.previous_manifest, args.previous_manifest_sha256, args.source_transition_id)
    module.require(all(v is None for v in values) or all(v is not None for v in values),
                   "source_transition_all_or_none")
    module.require(args.source_receipt_sha256 is None, "source_transition_receipt_unbound")
    if args.previous_manifest is None:
        return None
    previous, _ = module._owned(args.previous_manifest, module.RECEIPT_LIMIT)
    module.require(module.sha(previous) == args.previous_manifest_sha256, "source_transition_previous_pin")
    return {"previous_manifest": previous, "previous_manifest_sha256": args.previous_manifest_sha256,
            "transaction_id": args.source_transition_id}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--manager-addon-target", type=Path)
    parser.add_argument("--manager-host-memory-target", type=Path)
    parser.add_argument("--payload-dir", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--previous-manifest", type=Path)
    parser.add_argument("--previous-manifest-sha256")
    parser.add_argument("--source-transition-id")
    parser.add_argument("--source-receipt-sha256")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--inspect-native-source-transition", action="store_true")
    actions.add_argument("--rollback-native-source-transition", action="store_true")
    args = parser.parse_args()
    if args.manifest_sha256 in FUNCTIONAL_NATIVE_FAMILIES:
        raise RuntimeError("functional_source_requires_explicit_typed_api")
    root = Path(__file__).resolve().parent
    bundle = root / "nativebundle"
    if hashlib.sha256((bundle / "apply.py").read_bytes()).hexdigest() != NATIVE_APPLY_SHA256:
        raise RuntimeError("native_bundle_installer_changed")
    spec = importlib.util.spec_from_file_location("native_bundle", bundle / "apply.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    transition = source_transition(module, args)
    if args.inspect_native_source_transition or args.rollback_native_source_transition:
        if args.rollback_native_source_transition:
            result = module.rollback_committed(args.upstream, args.manifest_sha256,
                transaction_id=args.source_transition_id, receipt_sha256=args.source_receipt_sha256)
        else:
            result = module.inspect_committed(args.upstream, args.manifest_sha256,
                transaction_id=args.source_transition_id, receipt_sha256=args.source_receipt_sha256)
        print(json.dumps(result, sort_keys=True))
        return
    manifest = module.load_bundle(bundle, args.manifest_sha256)
    if transition is not None:
        module.reversible_apply(args.upstream, bundle, args.manifest_sha256, check=True, **transition)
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
    if transition is not None:
        result = module.reversible_apply(upstream, bundle, args.manifest_sha256, check=args.check, **transition)
    else:
        result = module.apply(upstream, bundle, args.manifest_sha256, check=args.check)
    if not args.check:
        for planned in (addon, memory_addon):
            publish_addon(module, planned)
    print(json.dumps({**result, "addonSelected": args.manager_addon_target is not None,
                      "addonChanges": int(addon["changed"]),
                      "hostMemoryAddonSelected": args.manager_host_memory_target is not None,
                      "hostMemoryAddonChanges": int(memory_addon["changed"]), "payloadChanges": int(payload_changed),
                      "runtimeCommandsExecuted": False}, sort_keys=True))




FUNCTIONAL_MODULE_PINS = {'install-sdk-compat.py': ('c94211c1803ba080cb1d230c9ebb5f979962dcc13276a9ea5ae758f25443a09f', 68073), 'nativebundle/apply.py': ('a99fa2abbef1fe72de2c8bceb542b7996662b3b078b0e668df56c548b65d6183', 26480)}
FUNCTIONAL_NATIVE_FAMILIES = ('08906f46c448a336cf617eebbf0ab1c48e7c890333c6c996b53beba0bc4957f1', '0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965', '0c3fdcf7d2aa1c86511ac23a55d66bb6ac28e80d45d08319a90a79f79da15d6a', '2c58d98bd3160c35d389c2958b056a9bc7744a3a9a155fae88764a2039843fdb', '3ba56589cbf3eb27a7b5f2e64466696f691d06cd46f86c53d7b4c3cb2abfb211', 'a1fe83627a4ad0823ce3ebdc344b0d0784eb59824301216a070ebe3aa379a03f')

def functional_source_modules(*, owner=0, sdk_root=None):
 root=Path(__file__).resolve().parent;sdk_root=root/'sdk-compat'if sdk_root is None else Path(sdk_root)
 raw=_integration_raw(sdk_root/'install-sdk-compat.py',FUNCTIONAL_MODULE_PINS['install-sdk-compat.py'],owner)
 sdk=_integration_module(raw,sdk_root/'install-sdk-compat.py','_pinned_functional_sdk')
 compat,transition,unused=sdk.functional_source_modules(owner=owner)
 owner_raw=_integration_raw(root/'nativebundle/apply.py',FUNCTIONAL_MODULE_PINS['nativebundle/apply.py'],owner)
 source_owner=_integration_module(owner_raw,root/'nativebundle/apply.py','_original_native_source_owner')
 return sdk,compat,transition,source_owner
def observe_registered_source(base,upstream,*,owner=0,sdk_root=None):
 package=Path(__file__).resolve().parent/'sdk-compat'if sdk_root is None else Path(sdk_root);sdk,compat,transition,source_owner=functional_source_modules(owner=owner,sdk_root=package)
 return sdk.observe_registered(Path(base),package,Path(upstream),owner=owner)
def promote_registered_source(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,bundle,*,assert_quiescent,assert_preserved,owner=0,parent_evidence=None,sdk_root=None):
 """Explicit code-only API. Caller supplies its existing lifecycle guards."""
 _integration_need(callable(assert_quiescent)and callable(assert_preserved),'caller_guards_required')
 package=Path(__file__).resolve().parent/'sdk-compat'if sdk_root is None else Path(sdk_root);sdk,compat,transition,source_owner=functional_source_modules(owner=owner,sdk_root=package)
 old=lambda:sdk.observe_registered(Path(base),package,Path(upstream),owner=owner)
 return transition.promote(Path(upstream),Path(base),new_native_raw,new_sdk_raw,payload,parent_raw,compat,source_owner,Path(bundle),old,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner,parent_evidence=parent_evidence)

if __name__ == "__main__":
    main()
