#!/usr/bin/env python3
BEFORE_SHA='a24f20f790aa621eb0f2594b2aae393c68978d29a2b1b2c0919cb2626d8875bf'
AFTER_SHA='a386a3f57359b60e0a123de0d134f519b5afafa1fb4cb8bc2dea657132feae8d'
OLD_FRAGMENT=b'INSTALL = \'\'\'\nimport fcntl, json, os, stat, sys, tempfile\n"""Strict, optional host overlay for the two graphics Manager helpers."""\nimport hashlib\nimport json\nimport os\nfrom pathlib import Path\nimport re\nimport stat\nimport tempfile\n\nSCHEMA = "dev.xenoid.manager-graphics-overlay/v1"\nNAMES = {"qa_graphics.py": "rootfs_graphics_addon", "qa_host_memory.py": "rootfs_graphics_host_memory_addon"}\nPOINTER = ".graphics-addon-overlay.json"\n\n\ndef need(value, code):\n    if not value:\n        raise RuntimeError("manager_graphics_overlay_" + code)\n\n\ndef sha(raw):\n    return hashlib.sha256(raw).hexdigest()\n\n\ndef doc(raw):\n    def unique(items):\n        value = {}\n        for key, item in items:\n            need(key not in value, "duplicate_json_key")\n            value[key] = item\n        return value\n    value = json.loads(raw, object_pairs_hook=unique)\n    need(isinstance(value, dict), "invalid_document")\n    return value\n\n\ndef regular(path, *, owner=0, maximum=2 * 1024 * 1024):\n    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)\n    with os.fdopen(fd, "rb") as stream:\n        before = os.fstat(stream.fileno()); raw = stream.read(maximum + 1); after = os.fstat(stream.fileno())\n    need(stat.S_ISREG(before.st_mode) and before.st_uid == owner and before.st_nlink == 1\n         and not before.st_mode & 0o022 and len(raw) == before.st_size <= maximum, "untrusted_file")\n    fields = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)\n    need(fields(before) == fields(after), "file_changed")\n    return raw, stat.S_IMODE(before.st_mode)\n\n\ndef directory(path, *, owner=0):\n    info = path.lstat()\n    need(stat.S_ISDIR(info.st_mode) and not path.is_symlink() and info.st_uid == owner\n         and not info.st_mode & 0o022, "untrusted_directory")\n\n\ndef rows(manifest):\n    need(manifest.get("schema") == "dev.xenoid.fleet.native-source-bundle/v1", "manifest_schema")\n    selected = {}\n    for name, key in NAMES.items():\n        row = manifest.get(key)\n        need(isinstance(row, dict) and set(row) == {"path", "bytes", "mode", "sha256", "before_sha256"}\n             and row["path"] == "manager-qa/" + name and row["mode"] == "0644"\n             and type(row["bytes"]) is int and 0 < row["bytes"] <= 1024 * 1024\n             and isinstance(row["sha256"], str) and re.fullmatch("[a-f0-9]{64}", row["sha256"])\n             and isinstance(row["before_sha256"], list) and row["before_sha256"]\n             and all(isinstance(pin, str) and re.fullmatch("[a-f0-9]{64}", pin) for pin in row["before_sha256"]),\n             "manifest_row_invalid")\n        selected[name] = row\n    return selected\n\n\ndef select_overlays(base, incoming, *, owner=0):\n    """Read registered candidates before deployment; missing registration is unchanged."""\n    pointer = base / POINTER\n    if not os.path.lexists(pointer):\n        return {}\n    directory(base, owner=owner)\n    raw, mode = regular(pointer, owner=owner)\n    need(mode == 0o600, "pointer_mode")\n    value = doc(raw)\n    need(set(value) == {"schema", "nativeManifestSha256"} and value["schema"] == SCHEMA\n         and isinstance(value["nativeManifestSha256"], str)\n         and re.fullmatch("[a-f0-9]{64}", value["nativeManifestSha256"]), "pointer_invalid")\n    root = base.parent / "graphics-addon-overlays"\n    directory(root, owner=owner)\n    package = root / value["nativeManifestSha256"]\n    directory(package, owner=owner)\n    raw, _ = regular(package / "native-manifest.json", owner=owner)\n    need(sha(raw) == value["nativeManifestSha256"], "manifest_pin_mismatch")\n    selected = rows(doc(raw)); result = {}\n    for name, row in selected.items():\n        need(isinstance(incoming.get(name), str), "baseline_missing")\n        baseline_pin = sha(incoming[name].encode())\n        need(baseline_pin in [row["sha256"], *row["before_sha256"]], "baseline_not_recognized")\n        raw, mode = regular(package / name, owner=owner)\n        need(sha(raw) == row["sha256"] and len(raw) == row["bytes"] and mode == int(row["mode"], 8),\n             "payload_pin_mismatch")\n        if os.path.lexists(base / name):\n            current, current_mode = regular(base / name, owner=owner)\n            need(sha(current) in [row["sha256"], *row["before_sha256"]] and current_mode in (0o644, 0o755),\n                 "installed_file_unrecognized")\n        result[name] = (raw, mode)\n    return result\n\n\nfrom pathlib import Path\nbase = Path(\'/opt/xenoid-fleet/panel-scripts\')\nbase.mkdir(mode=0o755, exist_ok=True)\nfor path in (base.parent, base):\n    info = path.lstat()\n    if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:\n        raise SystemExit(\'Unsafe remote helper directory\')\nfiles = json.load(sys.stdin)\nif set(files) != {\'script_host.py\',\'script_runtime.py\',\'shared_policy.py\',\'qa_lifecycle.py\',\'qa_vpn_probe.py\',\'qa_input_ready.py\',\'qa_ui_reader.py\',\'qa_google_reset.py\',\'qa_device_profile.py\',\'qa_profile_runtime.py\',\'qa_ui_preferences.py\',\'qa_resource_runtime.py\',\'qa_fresh6a.py\',\'qa_host_memory.py\',\'qa_control_routes.py\',\'identity_reservations.py\',\'qa_graphics.py\',\'default-bluejay-policy.json\'}:\n    raise SystemExit(\'Invalid helper files\')\nwith open(base / \'.installer-lock\', \'a\') as lock:\n    fcntl.flock(lock, fcntl.LOCK_EX)\n    overlays = select_overlays(base, files)\n    for name, content in files.items():\n        raw, mode = overlays[name] if name in overlays else (content.encode(), 0o644 if name.endswith(\'.json\') else 0o755)\n        dest = base / name\n        if dest.is_file() and not dest.is_symlink() and dest.stat().st_uid == 0 and dest.stat().st_mode & 0o777 == mode and dest.read_bytes() == raw:\n            continue\n        with tempfile.NamedTemporaryFile(dir=base, delete=False) as temp:\n            temp.write(raw)\n            temp.flush()\n            os.fchmod(temp.fileno(), mode)\n            os.fsync(temp.fileno())\n        os.replace(temp.name,dest)\n\'\'\'\n'
NEW_FRAGMENT=b'INSTALL = \'\\nimport fcntl, json, os, stat, sys, tempfile\\n"""Registryv3: existing two graphics overlays plus exact optional SDK compatibility."""\\nimport hashlib\\nimport json\\nimport os\\nfrom pathlib import Path\\nimport re\\nimport stat\\nimport tempfile\\n\\nSCHEMA = "dev.xenoid.manager-graphics-overlay/v1"\\nNAMES = {"qa_graphics.py": "rootfs_graphics_addon", "qa_host_memory.py": "rootfs_graphics_host_memory_addon"}\\nPOINTER = ".graphics-addon-overlay.json"\\n\\n\\ndef need(value, code):\\n    if not value:\\n        raise RuntimeError("manager_graphics_overlay_" + code)\\n\\n\\ndef sha(raw):\\n    return hashlib.sha256(raw).hexdigest()\\n\\n\\ndef doc(raw):\\n    def unique(items):\\n        value = {}\\n        for key, item in items:\\n            need(key not in value, "duplicate_json_key")\\n            value[key] = item\\n        return value\\n    value = json.loads(raw, object_pairs_hook=unique)\\n    need(isinstance(value, dict), "invalid_document")\\n    return value\\n\\n\\ndef regular(path, *, owner=0, maximum=2 * 1024 * 1024):\\n    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)\\n    with os.fdopen(fd, "rb") as stream:\\n        before = os.fstat(stream.fileno()); raw = stream.read(maximum + 1); after = os.fstat(stream.fileno())\\n    need(stat.S_ISREG(before.st_mode) and before.st_uid == owner and before.st_nlink == 1\\n         and not before.st_mode & 0o022 and len(raw) == before.st_size <= maximum, "untrusted_file")\\n    fields = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)\\n    need(fields(before) == fields(after), "file_changed")\\n    return raw, stat.S_IMODE(before.st_mode)\\n\\n\\ndef directory(path, *, owner=0):\\n    info = path.lstat()\\n    need(stat.S_ISDIR(info.st_mode) and not path.is_symlink() and info.st_uid == owner\\n         and not info.st_mode & 0o022, "untrusted_directory")\\n\\n\\ndef rows(manifest):\\n    need(manifest.get("schema") == "dev.xenoid.fleet.native-source-bundle/v1", "manifest_schema")\\n    selected = {}\\n    for name, key in NAMES.items():\\n        row = manifest.get(key)\\n        need(isinstance(row, dict) and set(row) == {"path", "bytes", "mode", "sha256", "before_sha256"}\\n             and row["path"] == "manager-qa/" + name and row["mode"] == "0644"\\n             and type(row["bytes"]) is int and 0 < row["bytes"] <= 1024 * 1024\\n             and isinstance(row["sha256"], str) and re.fullmatch("[a-f0-9]{64}", row["sha256"])\\n             and isinstance(row["before_sha256"], list) and row["before_sha256"]\\n             and all(isinstance(pin, str) and re.fullmatch("[a-f0-9]{64}", pin) for pin in row["before_sha256"]),\\n             "manifest_row_invalid")\\n        selected[name] = row\\n    return selected\\n\\n\\ndef _graphics_select_overlays(base, incoming, *, owner=0):\\n    """Read registered candidates before deployment; missing registration is unchanged."""\\n    pointer = base / POINTER\\n    if not os.path.lexists(pointer):\\n        return {}\\n    directory(base, owner=owner)\\n    raw, mode = regular(pointer, owner=owner)\\n    need(mode == 0o600, "pointer_mode")\\n    value = doc(raw)\\n    need(set(value) == {"schema", "nativeManifestSha256"} and value["schema"] == SCHEMA\\n         and isinstance(value["nativeManifestSha256"], str)\\n         and re.fullmatch("[a-f0-9]{64}", value["nativeManifestSha256"]), "pointer_invalid")\\n    root = base.parent / "graphics-addon-overlays"\\n    directory(root, owner=owner)\\n    package = root / value["nativeManifestSha256"]\\n    directory(package, owner=owner)\\n    raw, _ = regular(package / "native-manifest.json", owner=owner)\\n    need(sha(raw) == value["nativeManifestSha256"], "manifest_pin_mismatch")\\n    selected = rows(doc(raw)); result = {}\\n    for name, row in selected.items():\\n        need(isinstance(incoming.get(name), str), "baseline_missing")\\n        baseline_pin = sha(incoming[name].encode())\\n        need(baseline_pin in [row["sha256"], *row["before_sha256"]], "baseline_not_recognized")\\n        raw, mode = regular(package / name, owner=owner)\\n        need(sha(raw) == row["sha256"] and len(raw) == row["bytes"] and mode == int(row["mode"], 8),\\n             "payload_pin_mismatch")\\n        if os.path.lexists(base / name):\\n            current, current_mode = regular(base / name, owner=owner)\\n            need(sha(current) in [row["sha256"], *row["before_sha256"]] and current_mode in (0o644, 0o755),\\n                 "installed_file_unrecognized")\\n        result[name] = (raw, mode)\\n    return result\\n\\n\\ndef sync(path):\\n    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)\\n    try: os.fsync(fd)\\n    finally: os.close(fd)\\n\\n\\ndef publish(path, raw, mode):\\n    fd, temporary = tempfile.mkstemp(prefix=".overlay-", dir=path.parent)\\n    try:\\n        with os.fdopen(fd, "wb") as stream:\\n            stream.write(raw); stream.flush(); os.fchmod(stream.fileno(), mode); os.fsync(stream.fileno())\\n        os.replace(temporary, path); sync(path.parent)\\n    finally:\\n        if os.path.exists(temporary): os.unlink(temporary)\\n\\n\\ndef register(base, native_raw, payloads, *, owner=0, check=False):\\n    """Caller holds base/.installer-lock; called only after source install verification."""\\n    directory(base, owner=owner)\\n    manifest = doc(native_raw); selected = rows(manifest); pin = sha(native_raw)\\n    need(set(payloads) == set(NAMES), "payload_names")\\n    for name, row in selected.items():\\n        need(sha(payloads[name]) == row["sha256"] and len(payloads[name]) == row["bytes"], "payload_pin_mismatch")\\n        raw, mode = regular(base / name, owner=owner)\\n        need(raw == payloads[name] and mode == int(row["mode"], 8), "installed_payload_not_verified")\\n    record = (json.dumps({"schema": SCHEMA, "nativeManifestSha256": pin}, sort_keys=True) + "\\\\n").encode()\\n    pointer = base / POINTER\\n    if os.path.lexists(pointer):\\n        existing, mode = regular(pointer, owner=owner)\\n        need(mode == 0o600, "pointer_mode")\\n        prior = doc(existing)\\n        need(set(prior) == {"schema", "nativeManifestSha256"} and prior["schema"] == SCHEMA, "pointer_invalid")\\n    if check:\\n        return {"ok": True, "check": True, "nativeManifestSha256": pin}\\n    root = base.parent / "graphics-addon-overlays"\\n    if not root.exists(): root.mkdir(mode=0o700); sync(root.parent)\\n    directory(root, owner=owner)\\n    package = root / pin\\n    if not package.exists():\\n        temporary = Path(tempfile.mkdtemp(prefix=".overlay-", dir=root))\\n        try:\\n            publish(temporary / "native-manifest.json", native_raw, 0o600)\\n            for name, row in selected.items(): publish(temporary / name, payloads[name], int(row["mode"], 8))\\n            sync(temporary); temporary.rename(package); sync(root)\\n        finally:\\n            if temporary.exists():\\n                import shutil\\n                shutil.rmtree(temporary)\\n    for name, wanted in {"native-manifest.json": native_raw, **payloads}.items():\\n        raw, mode = regular(package / name, owner=owner)\\n        expected_mode = 0o600 if name == "native-manifest.json" else int(selected[name]["mode"], 8)\\n        need(raw == wanted and mode == expected_mode, "retained_payload_changed")\\n    publish(pointer, record, 0o600)\\n    return {"ok": True, "check": False, "nativeManifestSha256": pin}\\n\\nREGISTRY_VERSION=3\\nSDK_SCHEMA=\\\'dev.xenoid.manager-sdk-compat-overlay/v1\\\'\\nSDK_POINTER=\\\'.sdk-compat-overlay.json\\\'\\nSDK_NATIVE=\\\'6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f\\\'\\nSDK_BEFORE=\\\'e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f\\\'\\nSDK_AFTER=\\\'73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356\\\'\\nSDK_BYTES=246619\\nSDK_PATCH=\\\'30ceb02fa2ca1b6b7df3a0196fffb480821b544b4cee1a8811bfae1dc0675dbb\\\'\\nSDK_MANIFEST=\\\'7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed\\\'\\n\\n\\ndef sdk_manifest(raw):\\n    need(sha(raw)==SDK_MANIFEST,\\\'sdk_manifest_pin_mismatch\\\')\\n    value=doc(raw)\\n    need(value=={\\\'schema\\\':\\\'dev.xenoid.manager-sdk-compat/v1\\\',\\\'nativeManifestSha256\\\':SDK_NATIVE,\\\'path\\\':\\\'script_host.py\\\',\\\'mode\\\':\\\'0755\\\',\\\'bytes\\\':SDK_BYTES,\\\'beforeSha256\\\':SDK_BEFORE,\\\'afterSha256\\\':SDK_AFTER,\\\'patchSha256\\\':SDK_PATCH},\\\'sdk_manifest_invalid\\\')\\n    return value\\n\\n\\ndef _sdk_package(base,*,owner=0):\\n    pointer=base/SDK_POINTER\\n    if not os.path.lexists(pointer):return None\\n    raw,mode=regular(pointer,owner=owner);need(mode==0o600,\\\'sdk_pointer_mode\\\');value=doc(raw)\\n    need(value=={\\\'schema\\\':SDK_SCHEMA,\\\'manifestSha256\\\':SDK_MANIFEST},\\\'sdk_pointer_invalid\\\')\\n    # SDK compatibility is paired with exactly the unchanged graphics bundle.\\n    graphics,mode=regular(base/POINTER,owner=owner)\\n    need(mode==0o600 and doc(graphics)=={\\\'schema\\\':SCHEMA,\\\'nativeManifestSha256\\\':SDK_NATIVE},\\\'sdk_graphics_registration_changed\\\')\\n    root=base.parent/\\\'sdk-compat-overlays\\\';directory(root,owner=owner);package=root/SDK_MANIFEST;directory(package,owner=owner)\\n    raw,mode=regular(package/\\\'manifest.json\\\',owner=owner);need(mode==0o600,\\\'sdk_manifest_mode\\\');sdk_manifest(raw)\\n    raw,mode=regular(package/\\\'script_host.py\\\',owner=owner)\\n    need(sha(raw)==SDK_AFTER and len(raw)==SDK_BYTES and mode==0o755,\\\'sdk_payload_pin_mismatch\\\')\\n    return raw,mode\\n\\n\\ndef select_overlays(base,incoming,*,owner=0):\\n    result=_graphics_select_overlays(base,incoming,owner=owner)\\n    selected=_sdk_package(base,owner=owner)\\n    if selected is None:return result\\n    # The controller\\\'s SCRIPT_DIR stays the originale6 source. Only explicitly\\n    # registered hosts receive the candidate; no global baseline replacement.\\n    need(isinstance(incoming.get(\\\'script_host.py\\\'),str)and sha(incoming[\\\'script_host.py\\\'].encode())==SDK_BEFORE,\\\'sdk_controller_baseline_changed\\\')\\n    if os.path.lexists(base/\\\'script_host.py\\\'):\\n        current,mode=regular(base/\\\'script_host.py\\\',owner=owner)\\n        need(sha(current)in{SDK_BEFORE,SDK_AFTER}and mode==0o755,\\\'sdk_installed_file_unrecognized\\\')\\n    result[\\\'script_host.py\\\']=selected\\n    return result\\n\\n\\ndef register_sdk(base,native_raw,payload,*,owner=0,check=False):\\n    """Caller holds the existing installer lock and has verified no readers."""\\n    directory(base,owner=owner);sdk_manifest(native_raw);need(sha(payload)==SDK_AFTER and len(payload)==SDK_BYTES,\\\'sdk_payload_pin_mismatch\\\')\\n    current,mode=regular(base/\\\'script_host.py\\\',owner=owner);need(current==payload and mode==0o755,\\\'sdk_installed_payload_not_verified\\\')\\n    graphics,mode=regular(base/POINTER,owner=owner);need(mode==0o600 and doc(graphics)=={\\\'schema\\\':SCHEMA,\\\'nativeManifestSha256\\\':SDK_NATIVE},\\\'sdk_graphics_registration_changed\\\')\\n    pointer=base/SDK_POINTER\\n    if os.path.lexists(pointer):_sdk_package(base,owner=owner)\\n    if check:return{\\\'ok\\\':True,\\\'check\\\':True,\\\'manifestSha256\\\':SDK_MANIFEST,\\\'sdkSha256\\\':SDK_AFTER}\\n    root=base.parent/\\\'sdk-compat-overlays\\\'\\n    if not root.exists():root.mkdir(mode=0o700);sync(root.parent)\\n    directory(root,owner=owner);package=root/SDK_MANIFEST\\n    if not package.exists():\\n        temporary=Path(tempfile.mkdtemp(prefix=\\\'.sdk-compat-\\\',dir=root))\\n        try:\\n            publish(temporary/\\\'manifest.json\\\',native_raw,0o600);publish(temporary/\\\'script_host.py\\\',payload,0o755);sync(temporary);temporary.rename(package);sync(root)\\n        finally:\\n            if temporary.exists():\\n                import shutil\\n                shutil.rmtree(temporary)\\n    raw,mode=regular(package/\\\'manifest.json\\\',owner=owner);need(raw==native_raw and mode==0o600,\\\'sdk_retained_manifest_changed\\\')\\n    raw,mode=regular(package/\\\'script_host.py\\\',owner=owner);need(raw==payload and mode==0o755,\\\'sdk_retained_payload_changed\\\')\\n    record=(json.dumps({\\\'schema\\\':SDK_SCHEMA,\\\'manifestSha256\\\':SDK_MANIFEST},sort_keys=True)+\\\'\\\\n\\\').encode();publish(pointer,record,0o600)\\n    _sdk_package(base,owner=owner)\\n    return{\\\'ok\\\':True,\\\'check\\\':False,\\\'manifestSha256\\\':SDK_MANIFEST,\\\'sdkSha256\\\':SDK_AFTER,\\\'registryVersion\\\':3}\\n\\nfrom pathlib import Path\\nbase = Path(\\\'/opt/xenoid-fleet/panel-scripts\\\')\\nbase.mkdir(mode=0o755, exist_ok=True)\\nfor path in (base.parent, base):\\n    info = path.lstat()\\n    if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode & 0o022:\\n        raise SystemExit(\\\'Unsafe remote helper directory\\\')\\nfiles = json.load(sys.stdin)\\nif set(files) != {\\\'script_host.py\\\',\\\'script_runtime.py\\\',\\\'shared_policy.py\\\',\\\'qa_lifecycle.py\\\',\\\'qa_vpn_probe.py\\\',\\\'qa_input_ready.py\\\',\\\'qa_ui_reader.py\\\',\\\'qa_google_reset.py\\\',\\\'qa_device_profile.py\\\',\\\'qa_profile_runtime.py\\\',\\\'qa_ui_preferences.py\\\',\\\'qa_resource_runtime.py\\\',\\\'qa_fresh6a.py\\\',\\\'qa_host_memory.py\\\',\\\'qa_control_routes.py\\\',\\\'identity_reservations.py\\\',\\\'qa_graphics.py\\\',\\\'default-bluejay-policy.json\\\'}:\\n    raise SystemExit(\\\'Invalid helper files\\\')\\nwith open(base / \\\'.installer-lock\\\', \\\'a\\\') as lock:\\n    fcntl.flock(lock, fcntl.LOCK_EX)\\n    overlays = select_overlays(base, files)\\n    for name, content in files.items():\\n        raw, mode = overlays[name] if name in overlays else (content.encode(), 0o644 if name.endswith(\\\'.json\\\') else 0o755)\\n        dest = base / name\\n        if dest.is_file() and not dest.is_symlink() and dest.stat().st_uid == 0 and dest.stat().st_mode & 0o777 == mode and dest.read_bytes() == raw:\\n            continue\\n        with tempfile.NamedTemporaryFile(dir=base, delete=False) as temp:\\n            temp.write(raw)\\n            temp.flush()\\n            os.fchmod(temp.fileno(), mode)\\n            os.fsync(temp.fileno())\\n        os.replace(temp.name,dest)\\n\'\n'
"""Exact controller-source patch with durable backup and optional controlled restart."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile
import time


def need(value, code):
    if not value: raise RuntimeError('controller_overlay_' + code)


def digest(raw): return hashlib.sha256(raw).hexdigest()


def regular(path, owner=0):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        before=os.fstat(stream.fileno()); raw=stream.read(4*1024*1024+1); after=os.fstat(stream.fileno())
    need(stat.S_ISREG(before.st_mode) and before.st_uid==owner and before.st_nlink==1
         and not before.st_mode&0o022 and len(raw)==before.st_size<=4*1024*1024,'file_untrusted')
    key=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
    need(key(before)==key(after),'file_changed')
    return raw,before


def sync(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)


def publish(path, raw, mode):
    fd,name=tempfile.mkstemp(prefix='.controller-overlay-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb')as f:f.write(raw);f.flush();os.fchmod(f.fileno(),mode);os.fsync(f.fileno())
        os.replace(name,path);sync(path.parent)
    finally:
        if os.path.exists(name):os.unlink(name)


def write_json(path, value): publish(path,(json.dumps(value,sort_keys=True)+'\n').encode(),0o600)


def patched(raw):
    need(digest(raw)==BEFORE_SHA and raw.count(OLD_FRAGMENT)==1,'source_before_mismatch')
    value=raw.replace(OLD_FRAGMENT,NEW_FRAGMENT,1)
    need(digest(value)==AFTER_SHA,'patch_result_mismatch')
    return value


class Service:
    def state(self):
        r=subprocess.run(['systemctl','show','xenoid-fleet-control.service','--property=ActiveState,MainPID'],capture_output=True,text=True,check=True,timeout=15)
        values=dict(line.split('=',1)for line in r.stdout.splitlines()if '='in line)
        return values
    def stop(self):
        subprocess.run(['systemctl','stop','xenoid-fleet-control.service'],check=True,timeout=60)
        state=self.state();need(state.get('ActiveState')in {'inactive','failed'}and state.get('MainPID')=='0','controller_not_stopped')
    def start(self):
        subprocess.run(['systemctl','start','xenoid-fleet-control.service'],check=True,timeout=60)
        need(self.state().get('ActiveState')=='active','controller_not_started')


def active_jobs(database):
    need(database.is_file(),'panel_database_missing')
    conn=sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=3)
    try:
        conn.execute('PRAGMA query_only=ON')
        return conn.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0]
    finally:conn.close()


def operate(controller_root, archive, *, mode, restart=False, service=None, job_check=None, owner=0, fault=lambda phase:None):
    need(mode in {'check','apply','rollback'},'mode_invalid')
    source=controller_root.resolve(strict=True)/'device_scripts.py'
    need(digest(regular(controller_root.resolve(strict=True)/'script_host.py',owner)[0])=='e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f','controller_sdk_baseline_changed')
    need(digest(regular(controller_root.resolve(strict=True)/'maintenance_tail.py',owner)[0])=='a49aace7d94a5af1711b39de7ce8f583ac3bc52b56a9b77cd6a10b1cc9e2f2ba','controller_tail_changed')
    raw,meta=regular(source,owner); current=digest(raw)
    need(current in {BEFORE_SHA,AFTER_SHA},'unrecognized_source')
    if mode=='check':
        if current==BEFORE_SHA:patched(raw)
        return {'ok':True,'check':True,'wouldChange':current!=AFTER_SHA,'beforeSha256':current,'afterSha256':AFTER_SHA,'serviceChanged':False}
    service=service or Service();job_check=job_check or(lambda:active_jobs(Path('/var/lib/xenoid-fleet-control/fleet.sqlite3')))
    parent=archive.parent
    parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    for directory in (parent,):
        info=directory.lstat();need(stat.S_ISDIR(info.st_mode)and not directory.is_symlink()and info.st_uid==owner and not info.st_mode&0o077,'archive_parent_untrusted')
    archive.mkdir(mode=0o700,exist_ok=True);sync(parent)
    info=archive.lstat();need(stat.S_ISDIR(info.st_mode)and not archive.is_symlink()and info.st_uid==owner and not info.st_mode&0o077,'archive_untrusted')
    lock=os.open(archive/'operation.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        lock_info=os.fstat(lock)
        need(stat.S_ISREG(lock_info.st_mode) and lock_info.st_uid==owner and lock_info.st_nlink==1
             and not lock_info.st_mode&0o077,'lock_untrusted')
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        record_path=archive/'operation.json'; backup=archive/'original-device_scripts.py'
        if record_path.exists():
            record=json.loads(regular(record_path,owner)[0])
            need(record.get('target')==str(source)and record.get('beforeSha256')==BEFORE_SHA and record.get('afterSha256')==AFTER_SHA,'archive_scope_changed')
            original,oldmeta=regular(backup,owner);need(digest(original)==BEFORE_SHA,'backup_changed')
        else:
            need(mode=='apply'and current==BEFORE_SHA,'backup_required')
            original=raw; publish(backup,original,0o600)
            record={'schema':'dev.xenoid.controller-overlay-install/v1','target':str(source),'beforeSha256':BEFORE_SHA,'afterSha256':AFTER_SHA,'mode':stat.S_IMODE(meta.st_mode),'phase':'prepared'}
            write_json(record_path,record)
        desired=AFTER_SHA if mode=='apply'else BEFORE_SHA
        if current==desired and record.get('phase')==('applied'if mode=='apply'else'rolled-back'):
            restored=False
            if record.get('wasActive')and service.state().get('ActiveState')!='active':
                need(restart,'pending_controller_activation_requires_restart');need(job_check()==0,'panel_jobs_active');service.start();restored=True
            return {'ok':True,'reused':True,'mode':mode,'sourceSha256':current,'serviceChanged':restored}
        state=service.state();was_active=state.get('ActiveState')in {'active','activating','reloading'}
        need(restart or not was_active,'controller_must_be_quiescent_or_restart_requested')
        need(job_check()==0,'panel_jobs_active')
        record['wasActive']=record.get('wasActive',was_active);record['phase']='stopping';write_json(record_path,record)
        if was_active:service.stop()
        try:
            need(job_check()==0,'panel_jobs_became_active')
            need(controller_root.resolve(strict=True)/'device_scripts.py'==source,'controller_release_changed')
            latest,_=regular(source,owner);need(digest(latest)==current,'source_changed_before_publish')
            target=patched(original)if mode=='apply'else original
            publish(source,target,record['mode']);fault('source-published')
            need(digest(regular(source,owner)[0])==desired,'source_readback_failed')
            record['phase']='activation-pending';write_json(record_path,record)
            if record['wasActive']:service.start()
            record['phase']='applied'if mode=='apply'else'rolled-back';write_json(record_path,record)
        except BaseException:
            # Restore exact old source if activation fails. Never touch the DB.
            observed=digest(regular(source,owner)[0])
            if mode=='apply'and observed==AFTER_SHA:
                service.stop();publish(source,original,record['mode'])
                observed=BEFORE_SHA
                record['phase']='activation-failed-restored';write_json(record_path,record)
            elif observed==current:
                record['phase']='aborted-before-publish';write_json(record_path,record)
            if record['wasActive'] and observed in {BEFORE_SHA,AFTER_SHA} and service.state().get('ActiveState')!='active':
                service.start()
            raise
        return {'ok':True,'mode':mode,'sourceSha256':desired,'serviceChanged':record['wasActive'],'databaseChanged':False}
    finally:os.close(lock)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--controller-root',type=Path,default=Path('/opt/xenoid-fleet-panel/current'))
    p.add_argument('--archive',type=Path,default=Path('/var/lib/xenoid-controller-sdk-overlay')/AFTER_SHA)
    modes=p.add_mutually_exclusive_group(required=True);modes.add_argument('--check',action='store_true');modes.add_argument('--apply',action='store_true');modes.add_argument('--rollback',action='store_true')
    p.add_argument('--restart-controller',action='store_true')
    args=p.parse_args();need(os.geteuid()==0,'root_required')
    mode='check'if args.check else'apply'if args.apply else'rollback'
    print(json.dumps(operate(args.controller_root,args.archive,mode=mode,restart=args.restart_controller),sort_keys=True))


if __name__=='__main__':main()
