"""Registryv3: existing two graphics overlays plus exact optional SDK compatibility."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

SCHEMA = "dev.xenoid.manager-graphics-overlay/v1"
NAMES = {"qa_graphics.py": "rootfs_graphics_addon", "qa_host_memory.py": "rootfs_graphics_host_memory_addon"}
POINTER = ".graphics-addon-overlay.json"


def need(value, code):
    if not value:
        raise RuntimeError("manager_graphics_overlay_" + code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def doc(raw):
    def unique(items):
        value = {}
        for key, item in items:
            need(key not in value, "duplicate_json_key")
            value[key] = item
        return value
    value = json.loads(raw, object_pairs_hook=unique)
    need(isinstance(value, dict), "invalid_document")
    return value


def regular(path, *, owner=0, maximum=2 * 1024 * 1024):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno()); raw = stream.read(maximum + 1); after = os.fstat(stream.fileno())
    need(stat.S_ISREG(before.st_mode) and before.st_uid == owner and before.st_nlink == 1
         and not before.st_mode & 0o022 and len(raw) == before.st_size <= maximum, "untrusted_file")
    fields = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    need(fields(before) == fields(after), "file_changed")
    return raw, stat.S_IMODE(before.st_mode)


def directory(path, *, owner=0):
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and not path.is_symlink() and info.st_uid == owner
         and not info.st_mode & 0o022, "untrusted_directory")


def rows(manifest):
    need(manifest.get("schema") == "dev.xenoid.fleet.native-source-bundle/v1", "manifest_schema")
    selected = {}
    for name, key in NAMES.items():
        row = manifest.get(key)
        need(isinstance(row, dict) and set(row) == {"path", "bytes", "mode", "sha256", "before_sha256"}
             and row["path"] == "manager-qa/" + name and row["mode"] == "0644"
             and type(row["bytes"]) is int and 0 < row["bytes"] <= 1024 * 1024
             and isinstance(row["sha256"], str) and re.fullmatch("[a-f0-9]{64}", row["sha256"])
             and isinstance(row["before_sha256"], list) and row["before_sha256"]
             and all(isinstance(pin, str) and re.fullmatch("[a-f0-9]{64}", pin) for pin in row["before_sha256"]),
             "manifest_row_invalid")
        selected[name] = row
    return selected


def _graphics_select_overlays(base, incoming, *, owner=0):
    """Read registered candidates before deployment; missing registration is unchanged."""
    pointer = base / POINTER
    if not os.path.lexists(pointer):
        return {}
    directory(base, owner=owner)
    raw, mode = regular(pointer, owner=owner)
    need(mode == 0o600, "pointer_mode")
    value = doc(raw)
    need(set(value) == {"schema", "nativeManifestSha256"} and value["schema"] == SCHEMA
         and isinstance(value["nativeManifestSha256"], str)
         and re.fullmatch("[a-f0-9]{64}", value["nativeManifestSha256"]), "pointer_invalid")
    root = base.parent / "graphics-addon-overlays"
    directory(root, owner=owner)
    package = root / value["nativeManifestSha256"]
    directory(package, owner=owner)
    raw, _ = regular(package / "native-manifest.json", owner=owner)
    need(sha(raw) == value["nativeManifestSha256"], "manifest_pin_mismatch")
    selected = rows(doc(raw)); result = {}
    for name, row in selected.items():
        need(isinstance(incoming.get(name), str), "baseline_missing")
        baseline_pin = sha(incoming[name].encode())
        need(baseline_pin in [row["sha256"], *row["before_sha256"]], "baseline_not_recognized")
        raw, mode = regular(package / name, owner=owner)
        need(sha(raw) == row["sha256"] and len(raw) == row["bytes"] and mode == int(row["mode"], 8),
             "payload_pin_mismatch")
        if os.path.lexists(base / name):
            current, current_mode = regular(base / name, owner=owner)
            need(sha(current) in [row["sha256"], *row["before_sha256"]] and current_mode in (0o644, 0o755),
                 "installed_file_unrecognized")
        result[name] = (raw, mode)
    return result


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


def publish(path, raw, mode):
    fd, temporary = tempfile.mkstemp(prefix=".overlay-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw); stream.flush(); os.fchmod(stream.fileno(), mode); os.fsync(stream.fileno())
        os.replace(temporary, path); sync(path.parent)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def register(base, native_raw, payloads, *, owner=0, check=False):
    """Caller holds base/.installer-lock; called only after source install verification."""
    directory(base, owner=owner)
    manifest = doc(native_raw); selected = rows(manifest); pin = sha(native_raw)
    need(set(payloads) == set(NAMES), "payload_names")
    for name, row in selected.items():
        need(sha(payloads[name]) == row["sha256"] and len(payloads[name]) == row["bytes"], "payload_pin_mismatch")
        raw, mode = regular(base / name, owner=owner)
        need(raw == payloads[name] and mode == int(row["mode"], 8), "installed_payload_not_verified")
    record = (json.dumps({"schema": SCHEMA, "nativeManifestSha256": pin}, sort_keys=True) + "\n").encode()
    pointer = base / POINTER
    if os.path.lexists(pointer):
        existing, mode = regular(pointer, owner=owner)
        need(mode == 0o600, "pointer_mode")
        prior = doc(existing)
        need(set(prior) == {"schema", "nativeManifestSha256"} and prior["schema"] == SCHEMA, "pointer_invalid")
    if check:
        return {"ok": True, "check": True, "nativeManifestSha256": pin}
    root = base.parent / "graphics-addon-overlays"
    if not root.exists(): root.mkdir(mode=0o700); sync(root.parent)
    directory(root, owner=owner)
    package = root / pin
    if not package.exists():
        temporary = Path(tempfile.mkdtemp(prefix=".overlay-", dir=root))
        try:
            publish(temporary / "native-manifest.json", native_raw, 0o600)
            for name, row in selected.items(): publish(temporary / name, payloads[name], int(row["mode"], 8))
            sync(temporary); temporary.rename(package); sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    for name, wanted in {"native-manifest.json": native_raw, **payloads}.items():
        raw, mode = regular(package / name, owner=owner)
        expected_mode = 0o600 if name == "native-manifest.json" else int(selected[name]["mode"], 8)
        need(raw == wanted and mode == expected_mode, "retained_payload_changed")
    publish(pointer, record, 0o600)
    return {"ok": True, "check": False, "nativeManifestSha256": pin}

REGISTRY_VERSION=3
SDK_SCHEMA='dev.xenoid.manager-sdk-compat-overlay/v1'
SDK_POINTER='.sdk-compat-overlay.json'
SDK_NATIVE='0842e9b5b2158f76238e954310078c13910e018658a996a5802909dd6ac25d9c'
SDK_BEFORE='e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f'
SDK_AFTER='73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356'
SDK_BYTES=246619
SDK_PATCH='30ceb02fa2ca1b6b7df3a0196fffb480821b544b4cee1a8811bfae1dc0675dbb'
SDK_MANIFEST='0db5d5556feac7175f8ed11692de206725744d5b350cf87418705b26ce865a18'


def sdk_manifest(raw):
    need(sha(raw)==SDK_MANIFEST,'sdk_manifest_pin_mismatch')
    value=doc(raw)
    need(value=={'schema':'dev.xenoid.manager-sdk-compat/v1','nativeManifestSha256':SDK_NATIVE,'path':'script_host.py','mode':'0755','bytes':SDK_BYTES,'beforeSha256':SDK_BEFORE,'afterSha256':SDK_AFTER,'patchSha256':SDK_PATCH},'sdk_manifest_invalid')
    return value


def _sdk_package(base,*,owner=0):
    pointer=base/SDK_POINTER
    if not os.path.lexists(pointer):return None
    raw,mode=regular(pointer,owner=owner);need(mode==0o600,'sdk_pointer_mode');value=doc(raw)
    need(value=={'schema':SDK_SCHEMA,'manifestSha256':SDK_MANIFEST},'sdk_pointer_invalid')
    # SDK compatibility is paired with exactly the unchanged graphics bundle.
    graphics,mode=regular(base/POINTER,owner=owner)
    need(mode==0o600 and doc(graphics)=={'schema':SCHEMA,'nativeManifestSha256':SDK_NATIVE},'sdk_graphics_registration_changed')
    root=base.parent/'sdk-compat-overlays';directory(root,owner=owner);package=root/SDK_MANIFEST;directory(package,owner=owner)
    raw,mode=regular(package/'manifest.json',owner=owner);need(mode==0o600,'sdk_manifest_mode');sdk_manifest(raw)
    raw,mode=regular(package/'script_host.py',owner=owner)
    need(sha(raw)==SDK_AFTER and len(raw)==SDK_BYTES and mode==0o755,'sdk_payload_pin_mismatch')
    return raw,mode


def select_overlays(base,incoming,*,owner=0):
    result=_graphics_select_overlays(base,incoming,owner=owner)
    selected=_sdk_package(base,owner=owner)
    if selected is None:return result
    # The controller's SCRIPT_DIR stays the originale6 source. Only explicitly
    # registered hosts receive the candidate; no global baseline replacement.
    need(isinstance(incoming.get('script_host.py'),str)and sha(incoming['script_host.py'].encode())==SDK_BEFORE,'sdk_controller_baseline_changed')
    if os.path.lexists(base/'script_host.py'):
        current,mode=regular(base/'script_host.py',owner=owner)
        need(sha(current)in{SDK_BEFORE,SDK_AFTER}and mode==0o755,'sdk_installed_file_unrecognized')
    result['script_host.py']=selected
    return result


def register_sdk(base,native_raw,payload,*,owner=0,check=False):
    """Caller holds the existing installer lock and has verified no readers."""
    directory(base,owner=owner);sdk_manifest(native_raw);need(sha(payload)==SDK_AFTER and len(payload)==SDK_BYTES,'sdk_payload_pin_mismatch')
    current,mode=regular(base/'script_host.py',owner=owner);need(current==payload and mode==0o755,'sdk_installed_payload_not_verified')
    graphics,mode=regular(base/POINTER,owner=owner);need(mode==0o600 and doc(graphics)=={'schema':SCHEMA,'nativeManifestSha256':SDK_NATIVE},'sdk_graphics_registration_changed')
    pointer=base/SDK_POINTER
    if os.path.lexists(pointer):_sdk_package(base,owner=owner)
    if check:return{'ok':True,'check':True,'manifestSha256':SDK_MANIFEST,'sdkSha256':SDK_AFTER}
    root=base.parent/'sdk-compat-overlays'
    if not root.exists():root.mkdir(mode=0o700);sync(root.parent)
    directory(root,owner=owner);package=root/SDK_MANIFEST
    if not package.exists():
        temporary=Path(tempfile.mkdtemp(prefix='.sdk-compat-',dir=root))
        try:
            publish(temporary/'manifest.json',native_raw,0o600);publish(temporary/'script_host.py',payload,0o755);sync(temporary);temporary.rename(package);sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    raw,mode=regular(package/'manifest.json',owner=owner);need(raw==native_raw and mode==0o600,'sdk_retained_manifest_changed')
    raw,mode=regular(package/'script_host.py',owner=owner);need(raw==payload and mode==0o755,'sdk_retained_payload_changed')
    record=(json.dumps({'schema':SDK_SCHEMA,'manifestSha256':SDK_MANIFEST},sort_keys=True)+'\n').encode();publish(pointer,record,0o600)
    _sdk_package(base,owner=owner)
    return{'ok':True,'check':False,'manifestSha256':SDK_MANIFEST,'sdkSha256':SDK_AFTER,'registryVersion':3}
