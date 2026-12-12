#!/usr/bin/env python3
"""Install local, pinned graphics addon archives on an existing v0.1.54 host."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import io
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

LINEAR_ABI_GUARD = Path(__file__).resolve().parent / "qa-tools/graphics_abi.py"
LINEAR_ABI_GUARD_SHA256 = "c367cfefea95de88c4a78566b90cd96d1b8badc4de8a47508fadb0381768446f"
LINEAR_ABI_GUARD_BYTES = 5645

SOURCE = "xenoid-rootfs-graphics-source.tar.gz"
PAYLOAD = "xenoid-rootfs-graphics-payload.tar.gz"
SDK = "xenoid-manager-sdk-compat.tar.gz"
NATIVE_MANIFEST = '6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f'
SOURCE_ARCHIVE_SHA256 = 'b9a922a33a9eb50c261180d7062f6b972984016af9c4b3518741d3e419e3127e'
SDK_MANIFEST = '7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'
SDK_BEFORE = "e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f"
SDK_AFTER = "73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356"
SDK_IDENTITY_OWNER = "23df019e4699d8687401858bf38f4629794637bcc84fb46697f1f6c8d71e7bf3"
SDK_FILES = {'install-sdk-compat.py': ('c94211c1803ba080cb1d230c9ebb5f979962dcc13276a9ea5ae758f25443a09f', 68073), 'overlay_registry_v3.py': ('96dba76be9b2dccdaaf7bc20a0e74a12c66181fe8f2481f170c86bee9e42ee5e', 30371), 'manifest.json': ('7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed', 433), 'script_host.py': ('73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356', 246619), 'script_host.patch': ('30ceb02fa2ca1b6b7df3a0196fffb480821b544b4cee1a8811bfae1dc0675dbb', 3072), 'source_transition.py': ('50283ae3f4b792070347d4ef360926b0f294a6e6b13f938329c12dff9b5fdfbf', 217366)}
UPSTREAM = "c07e56b4aef8cd7e4d56eed11c84781369d29997"
APPLIER = 'a99fa2abbef1fe72de2c8bceb542b7996662b3b078b0e668df56c548b65d6183'
GRAPHICS_ADDON = Path("/opt/xenoid-fleet/panel-scripts/qa_graphics.py")
HOST_MEMORY_ADDON = Path("/opt/xenoid-fleet/panel-scripts/qa_host_memory.py")
CHANGE_FIELDS = ("changes", "addonChanges", "hostMemoryAddonChanges", "payloadChanges")
STATE_SCHEMA = "dev.xenoid.graphics-addon-sdk-install/v2"
TIMERS = ("xenoid-qa-graphics.timer", "xenoid-qa-resources.timer")
SERVICES = ("xenoid-qa-graphics.service", "xenoid-qa-resources.service")
RUNNING = {"active", "activating", "reloading"}
BUSY = RUNNING | {"deactivating"}
SHA = re.compile(r"[0-9a-f]{64}")
WORKER = re.compile(r"xenoid-panel-script@[1-9][0-9]*\.service")
WORKER_STATE = Path("/var/lib/xenoid-panel-scripts")
GRAPHICS_GATES = Path("/var/lib/xenoid-fleet/qa-graphics")
BOUNDARY_MESSAGE = "Waiting for reported renderer: graphics_boundary_busy"
NATIVE_PENDING = ("device-regenerate-v3.json", "device-regenerate-v2.json", "device-regenerate.json", "convergence-v1.json")


class Error(RuntimeError):
    pass


def require(condition, code):
    if not condition:
        raise Error("graphics_addon_" + code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def document(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate_json_key")
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError):
        raise Error("graphics_addon_invalid_json") from None
    require(isinstance(value, dict), "invalid_json")
    return value


def read(path, maximum):
    """Snapshot one bounded regular input without following a final symlink."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
        before = os.fstat(stream.fileno())
        require(stat.S_ISREG(before.st_mode) and before.st_size <= maximum, "input_invalid")
        raw = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
    require(len(raw) == before.st_size <= maximum and
            (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) ==
            (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns), "input_changed")
    return raw


def release_inputs(metadata_path, metadata_sha, source_path, payload_path, sdk_path):
    require(SHA.fullmatch(metadata_sha) is not None, "metadata_pin_invalid")
    raw = read(metadata_path, 128 * 1024)
    require(sha(raw) == metadata_sha, "metadata_pin_mismatch")
    metadata = document(raw)
    require(metadata.get("schema") == "dev.xenoid.graphics-publication-files/v1"
            and metadata.get("nativeManifestSha256") == NATIVE_MANIFEST,
            "metadata_invalid")
    rows = metadata.get("files")
    require(isinstance(rows, list), "metadata_invalid")
    names = [row.get("path") for row in rows if isinstance(row, dict)]
    require(len(names) == len(rows) and len(set(names)) == len(names), "metadata_invalid")
    result = {}
    for name, path, maximum in ((SOURCE, source_path, 16 * 1024 * 1024),
                                 (PAYLOAD, payload_path, 128 * 1024 * 1024),
                                 (SDK, sdk_path, 2 * 1024 * 1024)):
        row = next((row for row in rows if row["path"] == name), None)
        require(row is not None and type(row.get("bytes")) is int and
                0 < row["bytes"] <= maximum and SHA.fullmatch(str(row.get("sha256", ""))) is not None,
                "archive_pin_invalid")
        archive = read(path, maximum)
        require(len(archive) == row["bytes"] and sha(archive) == row["sha256"], "archive_pin_mismatch")
        if name == SOURCE:
            require(row["sha256"] == SOURCE_ARCHIVE_SHA256, "native_source_archive_changed")
        result[name] = archive
    return metadata, result


def relative(name):
    path = PurePosixPath(name)
    require(isinstance(name, str) and name and not path.is_absolute() and
            all(part not in {"", ".", ".."} for part in name.split("/")) and
            "\\" not in name and "\0" not in name and str(path) == name,
            "archive_path_invalid")
    return path


def extract(raw, destination, *, maximum):
    """Extract only bounded ordinary files into an empty, private directory."""
    require(not destination.exists(), "extraction_destination_exists")
    destination.mkdir(mode=0o700)
    total, seen = 0, set()
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
            for member in archive:
                path = relative(member.name)
                require(member.isfile() and not member.issparse() and member.name not in seen
                        and member.mode in {0o644, 0o755}, "archive_member_invalid")
                seen.add(member.name)
                total += member.size
                require(0 <= member.size <= maximum and total <= maximum and len(seen) <= 2048,
                        "archive_expansion_limit")
                target = destination / path
                target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                stream = archive.extractfile(member)
                require(stream is not None, "archive_member_invalid")
                with stream, target.open("xb") as output:
                    remaining = member.size
                    while remaining:
                        chunk = stream.read(min(1024 * 1024, remaining))
                        require(bool(chunk), "archive_truncated")
                        output.write(chunk)
                        remaining -= len(chunk)
                    output.flush()
                    os.fchmod(output.fileno(), member.mode)
                    os.fsync(output.fileno())
    except (tarfile.TarError, EOFError):
        raise Error("graphics_addon_archive_invalid") from None
    require(bool(seen), "archive_empty")


def file_matches(root, row):
    path = root / relative(row["path"])
    raw = read(path, 192 * 1024 * 1024)
    require(sha(raw) == row["sha256"] and len(raw) == row["bytes"] and
            stat.S_IMODE(path.stat().st_mode) == int(row["mode"], 8), "package_file_mismatch")


def validate_sdk_package(root):
    require(root.is_dir() and not root.is_symlink(), "sdk_package_missing")
    actual = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
    require(actual == set(SDK_FILES) and not any(path.is_symlink() for path in root.rglob("*")),
            "sdk_package_files_invalid")
    for name, (pin, size) in SDK_FILES.items():
        path = root / name
        raw = read(path, size + 1)
        require(len(raw) == size and sha(raw) == pin and
                stat.S_IMODE(path.stat().st_mode) in {0o644, 0o755}, "sdk_package_pin_mismatch")
        if name.endswith(".py"):
            compile(raw, name, "exec")
    descriptor = document(read(root / "manifest.json", 1024))
    require(descriptor == {
        "schema": "dev.xenoid.manager-sdk-compat/v1",
        "nativeManifestSha256": '6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f',
        "path": "script_host.py", "mode": "0755", "bytes": 246619,
        "beforeSha256": SDK_BEFORE, "afterSha256": SDK_AFTER,
        "patchSha256": SDK_FILES["script_host.patch"][0]}, "sdk_descriptor_invalid")
    return descriptor


def load_sdk_tools(root):
    """Load only exact prevalidated owner code; no installer action occurs."""
    validate_sdk_package(root)
    def load(name, path):
        spec = importlib.util.spec_from_file_location(name, path)
        require(spec is not None and spec.loader is not None, "sdk_import_invalid")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    registry = load("_pinned_sdk_registry", root / "overlay_registry_v3.py")
    previous = sys.modules.get("overlay_registry_v3")
    sys.modules["overlay_registry_v3"] = registry
    try:
        installer = load("_pinned_sdk_installer", root / "install-sdk-compat.py")
    finally:
        if previous is None:
            del sys.modules["overlay_registry_v3"]
        else:
            sys.modules["overlay_registry_v3"] = previous
    return installer.registry, installer


def sdk_installed(base, sdk_root, upstream, *, owner=0):
    """Observe a committed reversible install without stopping active readers."""
    registry, worker = load_sdk_tools(sdk_root)
    registry.directory(base, owner=owner)
    fd = os.open(base / ".installer-lock", os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == owner and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) in {0o600, 0o644}, "sdk_owner_lock_invalid")
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        current, mode = registry.regular(base / "script_host.py", owner=owner)
        require(mode == 0o755 and sha(current) in {SDK_BEFORE, SDK_AFTER}, "sdk_source_unrecognized")
        pointer = worker.pointer(base, owner=owner)
        if sha(current) == SDK_BEFORE and pointer is None:
            return False
        graphics, native = worker.graphics_state(base, owner=owner)
        worker.verify_native(upstream, native, owner=owner)
        archive = base.parent / "sdk-compat-install" / SDK_MANIFEST
        if pointer is None:
            # Source publication may have been interrupted before registration.
            require(archive.is_dir() and not archive.is_symlink(), "sdk_backup_required")
            return False
        registry._sdk_package(base, owner=owner)
        for directory in (archive.parent, archive):
            registry.directory(directory, owner=owner)
            require(stat.S_IMODE(directory.stat().st_mode) == 0o700, "sdk_archive_not_private")
        raw, mode = registry.regular(archive / "operation.json", owner=owner)
        require(mode == 0o600, "sdk_operation_mode_invalid")
        record = registry.doc(raw)
        if record.get("state") != "committed":
            return False
        fields = {"schema", "target", "manifestSha256", "beforeSha256", "afterSha256",
                  "originalScriptSha256", "originalScriptBackup", "originalPointerState",
                  "originalPointerSha256", "graphicsPointerSha256", "nativeManifestSha256",
                  "identityOwnerSha256", "sequence", "state", "eventFile", "eventSha256"}
        require(set(record) == fields and record["schema"] == worker.SCHEMA
                and record["target"] == str(base / "script_host.py")
                and record["manifestSha256"] == SDK_MANIFEST
                and record["beforeSha256"] == record["originalScriptSha256"] == SDK_BEFORE
                and record["afterSha256"] == SDK_AFTER
                and record["originalScriptBackup"] == "original-script_host.py"
                and record["originalPointerState"] == "original-pointer-state.json"
                and record["originalPointerSha256"] is None
                and record["graphicsPointerSha256"] == sha(graphics)
                and record["nativeManifestSha256"] == registry.SDK_NATIVE
                and record["identityOwnerSha256"] == SDK_IDENTITY_OWNER
                and type(record["sequence"]) is int and 1 <= record["sequence"] <= 999999
                and record["eventFile"] == "event-" + str(record["sequence"]).zfill(6) + ".json",
                "sdk_commit_invalid")
        backup, mode = registry.regular(archive / "original-script_host.py", owner=owner)
        require(mode == 0o600 and sha(backup) == SDK_BEFORE, "sdk_backup_changed")
        old_pointer, mode = registry.regular(archive / "original-pointer-state.json", owner=owner)
        require(mode == 0o600 and registry.doc(old_pointer) == {"present": False, "sha256": None},
                "sdk_original_pointer_changed")
        old_graphics, mode = registry.regular(archive / "graphics-pointer-before.json", owner=owner)
        require(mode == 0o600 and old_graphics == graphics, "sdk_graphics_pointer_changed")
        event_raw, mode = registry.regular(archive / record["eventFile"], owner=owner)
        require(mode == 0o600 and sha(event_raw) == record["eventSha256"] and registry.doc(event_raw) == {
            "schema": "dev.xenoid.manager-sdk-compat-event/v1", "sequence": record["sequence"],
            "state": "committed", "manifestSha256": SDK_MANIFEST, "sdkSha256": SDK_AFTER,
            "originalScriptSha256": SDK_BEFORE, "sdkPointerSha256": sha(pointer),
            "graphicsPointerSha256": sha(graphics), "nativeFilesVerified": 113, "managerFilesVerified": 2},
            "sdk_commit_event_changed")
        return sha(current) == SDK_AFTER
    finally:
        os.close(fd)


def linear_abi_guard():
    """Execute only the published checker bytes, without importing native source."""
    try:
        raw = read(LINEAR_ABI_GUARD, 65536)
    except FileNotFoundError:
        raise Error("graphics_addon_linear_abi_guard_missing") from None
    require(len(raw) == LINEAR_ABI_GUARD_BYTES and sha(raw) == LINEAR_ABI_GUARD_SHA256,
            "linear_abi_guard_changed")
    spec = importlib.util.spec_from_file_location("_pinned_linear_gralloc_abi", LINEAR_ABI_GUARD)
    require(spec is not None, "linear_abi_guard_invalid")
    module = importlib.util.module_from_spec(spec)
    # Compile the exact checked snapshot; never reopen it through the loader.
    exec(compile(raw, str(LINEAR_ABI_GUARD), "exec"), module.__dict__)
    return module


def validate_package(root, metadata):
    source, payload = root / "source", root / "payload"
    validate_sdk_package(root / "sdk")
    require(metadata["nativeManifestSha256"] == NATIVE_MANIFEST, "native_manifest_changed")
    require(not any(path.is_symlink() for path in root.rglob("*")), "package_symlink")
    info = document(read(source / "distribution.json", 128 * 1024))
    require(info.get("schema") == "dev.xenoid.rootfs-graphics-source-distribution/v1"
            and info.get("upstreamRevision") == UPSTREAM
            and info.get("sourceBaseTree") == metadata.get("sourceBaseTree")
            and info.get("nativeManifestSha256") == metadata["nativeManifestSha256"]
            and info.get("nativeApplySha256") == APPLIER
            and SHA.fullmatch(str(info.get("graphicsPatchId", ""))) is not None,
            "distribution_invalid")
    for path, digest in (("install-source.py", info.get("installerSha256")),
                         ("nativebundle/apply.py", APPLIER),
                         ("nativebundle/manifest.json", info["nativeManifestSha256"])):
        require(sha(read(source / path, 2 * 1024 * 1024)) == digest, "source_pin_mismatch")
    native = document(read(source / "nativebundle/manifest.json", 2 * 1024 * 1024))
    require(native.get("schema") == "dev.xenoid.fleet.native-source-bundle/v1"
            and native.get("upstream_revision") == UPSTREAM, "native_manifest_invalid")
    rows = native.get("files")
    require(isinstance(rows, list) and rows, "native_manifest_invalid")
    allowed = {"distribution.json", "install-source.py",
               "nativebundle/apply.py", "nativebundle/manifest.json"}
    allowed.update(name for name in ("README.en.md", "README.fa.md") if (source / name).is_file())
    for row in rows:
        file_matches(source / "nativebundle/source", row)
        name = "nativebundle/source/" + row["path"]
        require(name not in allowed, "package_duplicate_file")
        allowed.add(name)
    for key, info_key, expected_path in (
        ("rootfs_graphics_addon", "addon", "manager-qa/qa_graphics.py"),
        ("rootfs_graphics_host_memory_addon", "hostMemoryAddon", "manager-qa/qa_host_memory.py"),
        ("rootfs_graphics_rollback", "rollback", "rollback-instance.py"),
    ):
        row = native[key]
        require(row == info[info_key] and row.get("path") == expected_path, "distribution_manifest_mismatch")
        file_matches(source, row)
        allowed.add(row["path"])
    actual = {path.relative_to(source).as_posix() for path in source.rglob("*") if path.is_file()}
    require(actual == allowed, "undeclared_source_file")
    specification = document(read(source / "nativebundle/source/data/graphics/rootfs-patch.json", 128 * 1024))
    body = {key: value for key, value in specification.items() if key != "id"}
    canonical = (json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()
    require(specification.get("id") == sha(canonical) == info["graphicsPatchId"]
            and document(read(payload / "manifest.json", 128 * 1024)) == specification,
            "graphics_manifest_mismatch")
    allowed_payload = {"manifest.json"}
    for row in specification["files"]:
        file_matches(payload / "payload", row)
        name = "payload/" + row["path"]
        require(name not in allowed_payload, "package_duplicate_file")
        allowed_payload.add(name)
    actual = {path.relative_to(payload).as_posix() for path in payload.rglob("*") if path.is_file()}
    require(actual == allowed_payload, "undeclared_payload_file")
    checker = linear_abi_guard()
    try:
        checker.validate_payload(payload / "payload")
    except checker.GraphicsAbiError as error:
        raise Error(str(error)) from None
    return info


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, value):
    fd, temporary = tempfile.mkstemp(prefix="." + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fchmod(stream.fileno(), 0o600)
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def private_directory(path):
    require(path.is_absolute(), "state_path_invalid")
    for parent in reversed((path, *path.parents)):
        if not parent.exists():
            parent.mkdir(mode=0o700)
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid in {0, os.geteuid()} and
                (not info.st_mode & 0o022 or bool(info.st_mode & stat.S_ISVTX)), "state_path_untrusted")
    require(path.stat().st_uid == os.geteuid() and stat.S_IMODE(path.stat().st_mode) == 0o700,
            "state_directory_not_private")


@contextmanager
def install_lock(state):
    private_directory(state)
    fd = os.open(state / "install.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o600, "install_lock_invalid")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def worker_cgroup_matches(group, name):
    return (isinstance(group, str) and group.startswith("/system.slice/")
            and group.endswith("/" + name) and ".." not in PurePosixPath(group).parts
            and str(PurePosixPath(group)) == group)


OVERLAY_SCHEMA = 'dev.xenoid.manager-graphics-overlay/v1'

OVERLAY_NAMES = {'qa_graphics.py': 'rootfs_graphics_addon', 'qa_host_memory.py': 'rootfs_graphics_host_memory_addon'}

OVERLAY_POINTER = '.graphics-addon-overlay.json'

def overlay_need(value, code):
    if not value:
        raise Error('graphics_addon_manager_overlay_' + code)

def overlay_sha(raw):
    return hashlib.sha256(raw).hexdigest()

def overlay_document(raw):

    def unique(items):
        value = {}
        for key, item in items:
            overlay_need(key not in value, 'duplicate_json_key')
            value[key] = item
        return value
    value = json.loads(raw, object_pairs_hook=unique)
    overlay_need(isinstance(value, dict), 'invalid_document')
    return value

def overlay_regular(path, *, owner=0, maximum=2 * 1024 * 1024):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        raw = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
    overlay_need(stat.S_ISREG(before.st_mode) and before.st_uid == owner and (before.st_nlink == 1) and (not before.st_mode & 18) and (len(raw) == before.st_size <= maximum), 'untrusted_file')
    fields = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    overlay_need(fields(before) == fields(after), 'file_changed')
    return (raw, stat.S_IMODE(before.st_mode))

def overlay_directory(path, *, owner=0):
    info = path.lstat()
    overlay_need(stat.S_ISDIR(info.st_mode) and (not path.is_symlink()) and (info.st_uid == owner) and (not info.st_mode & 18), 'untrusted_directory')

def overlay_rows(manifest):
    overlay_need(manifest.get('schema') == 'dev.xenoid.fleet.native-source-bundle/v1', 'manifest_schema')
    selected = {}
    for name, key in OVERLAY_NAMES.items():
        row = manifest.get(key)
        overlay_need(isinstance(row, dict) and set(row) == {'path', 'bytes', 'mode', 'sha256', 'before_sha256'} and (row['path'] == 'manager-qa/' + name) and (row['mode'] == '0644') and (type(row['bytes']) is int) and (0 < row['bytes'] <= 1024 * 1024) and isinstance(row['sha256'], str) and re.fullmatch('[a-f0-9]{64}', row['sha256']) and isinstance(row['before_sha256'], list) and row['before_sha256'] and all((isinstance(pin, str) and re.fullmatch('[a-f0-9]{64}', pin) for pin in row['before_sha256'])), 'manifest_row_invalid')
        selected[name] = row
    return selected

def overlay_select(base, incoming, *, owner=0):
    """Read registered candidates before deployment; missing registration is unchanged."""
    pointer = base / OVERLAY_POINTER
    if not os.path.lexists(pointer):
        return {}
    overlay_directory(base, owner=owner)
    raw, mode = overlay_regular(pointer, owner=owner)
    overlay_need(mode == 384, 'pointer_mode')
    value = overlay_document(raw)
    overlay_need(set(value) == {'schema', 'nativeManifestSha256'} and value['schema'] == OVERLAY_SCHEMA and isinstance(value['nativeManifestSha256'], str) and re.fullmatch('[a-f0-9]{64}', value['nativeManifestSha256']), 'pointer_invalid')
    root = base.parent / 'graphics-addon-overlays'
    overlay_directory(root, owner=owner)
    package = root / value['nativeManifestSha256']
    overlay_directory(package, owner=owner)
    raw, _ = overlay_regular(package / 'native-manifest.json', owner=owner)
    overlay_need(overlay_sha(raw) == value['nativeManifestSha256'], 'manifest_pin_mismatch')
    selected = overlay_rows(overlay_document(raw))
    result = {}
    for name, row in selected.items():
        overlay_need(isinstance(incoming.get(name), str), 'baseline_missing')
        baseline_pin = overlay_sha(incoming[name].encode())
        overlay_need(baseline_pin in [row['sha256'], *row['before_sha256']], 'baseline_not_recognized')
        raw, mode = overlay_regular(package / name, owner=owner)
        overlay_need(overlay_sha(raw) == row['sha256'] and len(raw) == row['bytes'] and (mode == int(row['mode'], 8)), 'payload_pin_mismatch')
        if os.path.lexists(base / name):
            current, current_mode = overlay_regular(base / name, owner=owner)
            overlay_need(overlay_sha(current) in [row['sha256'], *row['before_sha256']] and current_mode in (420, 493), 'installed_file_unrecognized')
        result[name] = (raw, mode)
    return result

def overlay_sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def overlay_publish(path, raw, mode):
    fd, temporary = tempfile.mkstemp(prefix='.overlay-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        overlay_sync(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

def overlay_register(base, native_raw, payloads, *, owner=0, check=False):
    """Caller holds base/.installer-lock; called only after source install verification."""
    overlay_directory(base, owner=owner)
    manifest = overlay_document(native_raw)
    selected = overlay_rows(manifest)
    pin = overlay_sha(native_raw)
    overlay_need(set(payloads) == set(OVERLAY_NAMES), 'payload_names')
    for name, row in selected.items():
        overlay_need(overlay_sha(payloads[name]) == row['sha256'] and len(payloads[name]) == row['bytes'], 'payload_pin_mismatch')
        raw, mode = overlay_regular(base / name, owner=owner)
        overlay_need(raw == payloads[name] and mode == int(row['mode'], 8), 'installed_payload_not_verified')
    record = (json.dumps({'schema': OVERLAY_SCHEMA, 'nativeManifestSha256': pin}, sort_keys=True) + '\n').encode()
    pointer = base / OVERLAY_POINTER
    if os.path.lexists(pointer):
        existing, mode = overlay_regular(pointer, owner=owner)
        overlay_need(mode == 384, 'pointer_mode')
        prior = overlay_document(existing)
        overlay_need(set(prior) == {'schema', 'nativeManifestSha256'} and prior['schema'] == OVERLAY_SCHEMA, 'pointer_invalid')
    if check:
        return {'ok': True, 'check': True, 'nativeManifestSha256': pin}
    root = base.parent / 'graphics-addon-overlays'
    if not root.exists():
        root.mkdir(mode=448)
        overlay_sync(root.parent)
    overlay_directory(root, owner=owner)
    package = root / pin
    if not package.exists():
        temporary = Path(tempfile.mkdtemp(prefix='.overlay-', dir=root))
        try:
            overlay_publish(temporary / 'native-manifest.json', native_raw, 384)
            for name, row in selected.items():
                overlay_publish(temporary / name, payloads[name], int(row['mode'], 8))
            overlay_sync(temporary)
            temporary.rename(package)
            overlay_sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    for name, wanted in {'native-manifest.json': native_raw, **payloads}.items():
        raw, mode = overlay_regular(package / name, owner=owner)
        expected_mode = 384 if name == 'native-manifest.json' else int(selected[name]['mode'], 8)
        overlay_need(raw == wanted and mode == expected_mode, 'retained_payload_changed')
    overlay_publish(pointer, record, 384)
    return {'ok': True, 'check': False, 'nativeManifestSha256': pin}


@contextmanager
def drain_readers(host, units, *, timeout=300, clock=time.monotonic, sleep=time.sleep):
    """Hold the existing shared gates until workers reach a proven boundary.

    A fresh boundary event is required: waiting alone can race with a worker
    which passed its exclusive boundary immediately before our shared hold.
    """
    require(type(timeout) is int and 1 <= timeout <= 3600, "drain_timeout_invalid")
    deadline = clock() + timeout
    names = sorted(name for name in units if WORKER.fullmatch(name))
    with host.hold_worker_gates(names, deadline):
        initial = {name: host.worker_snapshot(name) for name in names}
        for name, state in initial.items():
            if state["active"]:
                require(state["trusted"], "drain_worker_binding_unverified")
            else:
                require(not state["pending"], "drain_inactive_transaction_pending")
        completed = set()
        while True:
            ready = True
            for name in names:
                before = initial[name]
                state = host.worker_snapshot(name)
                if not state["active"]:
                    require(not state["pending"], "drain_inactive_transaction_pending")
                    if before["active"]:
                        require(state["runState"] in {"completed", "stopped", "failed"}
                                and state["runIdentity"] == before["runIdentity"], "drain_worker_changed")
                        completed.add(name)
                    continue
                require(state["trusted"] and before["active"]
                        and state["processIdentity"] == before["processIdentity"]
                        and state["runIdentity"] == before["runIdentity"], "drain_worker_changed")
                if (state["pending"] or state["runState"] not in {"waiting", "queued"}
                        or state["boundarySequence"] <= before["eventSequence"]):
                    ready = False
            current = host.units()
            require(not any(WORKER.fullmatch(name) and value in BUSY and name not in initial
                            for name, value in current.items()), "drain_new_worker_started")
            if ready:
                yield {"completedWorkers": completed}
                return
            require(clock() < deadline, "workers_not_quiescent_retry_after_current_iteration")
            sleep(min(0.25, max(0, deadline - clock())))


class Host:
    def __init__(self, upstream, addon):
        self.upstream, self.addon = upstream, addon
        self.host_memory_addon = HOST_MEMORY_ADDON

    def prerequisite(self):
        require(sys.platform == "linux" and os.geteuid() == 0, "linux_root_required")
        require(self.upstream.is_dir() and not self.upstream.is_symlink() and self.addon.is_file()
                and Path("/opt/xenoid-fleet/xenoid-fleet").is_file(),
                "v54_required_run_pinned_base_installer_install_only_first")
        for target, expected in ((self.addon, GRAPHICS_ADDON), (self.host_memory_addon, HOST_MEMORY_ADDON)):
            require(target == expected, "manager_target_invalid")
            for parent in reversed(target.parents):
                info = parent.lstat()
                require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                        "manager_parent_untrusted")
            info = target.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                    and not info.st_mode & 0o022, "manager_target_untrusted")
        result = subprocess.run(["/opt/xenoid-fleet/xenoid-fleet", "--version"], capture_output=True,
                                text=True, timeout=15, check=False)
        require(result.returncode == 0 and result.stdout.strip() == "xenoid-fleet v0.1.54",
                "v54_required_run_pinned_base_installer_install_only_first")

    def installer(self, package, metadata, *, check):
        command = [sys.executable, "-B", str(package / "source/install-source.py"),
                   "--upstream", str(self.upstream), "--manifest-sha256", metadata["nativeManifestSha256"],
                   "--manager-addon-target", str(self.addon),
                   "--manager-host-memory-target", str(self.host_memory_addon),
                   "--payload-dir", str(package / "payload/payload")]
        if check:
            command.append("--check")
        result = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        require(result.returncode == 0, "source_check_failed" if check else "source_install_failed_retry_same_command")
        answer = document(result.stdout)
        require(answer.get("ok") is True and answer.get("runtimeCommandsExecuted") is False,
                "source_result_invalid")
        require(answer.get("addonSelected") is True and answer.get("hostMemoryAddonSelected") is True
                and all(type(answer.get(name)) is int and answer[name] >= 0 for name in CHANGE_FIELDS),
                "source_result_invalid")
        return answer

    def units(self):
        result = subprocess.run(["systemctl", "list-units", "--all", "--output=json", "--no-pager"],
                                capture_output=True, text=True, timeout=30, check=False)
        require(result.returncode == 0, "service_inventory_failed")
        rows = json.loads(result.stdout)
        require(isinstance(rows, list), "service_inventory_invalid")
        return {row["unit"]: row["active"] for row in rows
                if row.get("unit") in TIMERS + SERVICES or WORKER.fullmatch(str(row.get("unit", "")))}

    def _graphics_gate_initializer(self):
        # Both pinned SDK versions enter this exact helper before running a
        # worker. An unrecognised worker implementation must never get a gate.
        import types
        require(self.addon == GRAPHICS_ADDON, "drain_gate_helper_target_invalid")
        helper_raw = None
        for path, pins in (
                (self.addon, {"3dde4657f65bb41f2c972666d9645db8c24ca2e50df242889e38515759f01dcc"}),
                (self.addon.parent / "script_host.py", {SDK_BEFORE, SDK_AFTER})):
            require(path.resolve(strict=True) == path, "drain_gate_owner_alias")
            for parent in path.parents:
                info = parent.lstat()
                require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0
                        and not info.st_mode & 0o022, "drain_gate_owner_parent_untrusted")
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0
                    and info.st_nlink == 1 and not info.st_mode & 0o022,
                    "drain_gate_owner_untrusted")
            raw = read(path, 4 * 1024 * 1024)
            require(sha(raw) in pins, "drain_gate_protocol_unverified")
            if path == self.addon:
                helper_raw = raw
        helper = types.ModuleType("original_graphics_gate_initializer")
        helper.__file__ = str(self.addon)
        exec(compile(helper_raw, str(self.addon), "exec"), helper.__dict__)
        require(helper.STATE == GRAPHICS_GATES and helper.OWNER == 0,
                "drain_gate_owner_namespace_invalid")
        return helper

    def _initialize_inactive_worker_gate(self, name, path):
        require(WORKER.fullmatch(name) is not None, "drain_worker_name_invalid")
        number = name.split("@", 1)[1].split(".", 1)[0]
        require(path == GRAPHICS_GATES / (number + ".lock"), "drain_gate_path_invalid")
        helper = self._graphics_gate_initializer()

        def inactive():
            result = subprocess.run(["systemctl", "show", name,
                "--property=Id,LoadState,ActiveState,MainPID,ControlPID"],
                capture_output=True, text=True, timeout=5, check=False)
            require(result.returncode == 0, "drain_worker_unavailable")
            rows = result.stdout.splitlines()
            props = dict(line.split("=", 1) for line in rows if "=" in line)
            require(len(rows) == 5 and props == {"Id": name, "LoadState": "loaded",
                    "ActiveState": "inactive", "MainPID": "0", "ControlPID": "0"},
                    "drain_missing_gate_worker_not_inactive")
            snapshot = self.worker_snapshot(name)
            require(snapshot["active"] is False and snapshot["pending"] is False,
                    "drain_missing_gate_worker_active_or_pending")
            return props, snapshot

        before = inactive()
        if os.path.lexists(GRAPHICS_GATES):
            parent = GRAPHICS_GATES.lstat()
            require(GRAPHICS_GATES.resolve(strict=True) == GRAPHICS_GATES
                    and stat.S_ISDIR(parent.st_mode) and parent.st_uid == parent.st_gid == 0
                    and stat.S_IMODE(parent.st_mode) == 0o700, "drain_gate_unavailable")
        else:
            parent = GRAPHICS_GATES.parent.lstat()
            require(GRAPHICS_GATES.parent.resolve(strict=True) == GRAPHICS_GATES.parent
                    and stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0
                    and not parent.st_mode & 0o022, "drain_gate_parent_untrusted")
        # The source-owned helper creates and validates its ordinary gate and
        # takes an exclusive, nonblocking lock. It starts no worker or job.
        with helper.lifecycle_gate(number, worker=False) as fd:
            held, current = os.fstat(fd), path.lstat()
            require((held.st_dev, held.st_ino) == (current.st_dev, current.st_ino)
                    and held.st_size == 0, "drain_initialized_gate_changed")
            require(inactive() == before, "drain_worker_changed_during_gate_initialization")
            self._graphics_gate_initializer()

    @contextmanager
    def hold_worker_gates(self, names, deadline):
        with ExitStack() as stack:
            for name in names:
                number = name.split("@", 1)[1].split(".", 1)[0]
                path = GRAPHICS_GATES / (number + ".lock")
                # A loaded, inactive historical slot may not have run since
                # this protocol was installed. Initialise only its proven
                # source-owned gate, retaining the normal shared drain below.
                if not os.path.lexists(path):
                    self._initialize_inactive_worker_gate(name, path)
                parent = path.parent.lstat()
                require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == 0 and not parent.st_mode & 0o077,
                        "drain_gate_unavailable")
                fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
                stack.callback(os.close, fd)
                info = os.fstat(fd)
                require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                        and not info.st_mode & 0o077, "drain_gate_untrusted")
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        require(time.monotonic() < deadline, "workers_not_quiescent_retry_after_current_iteration")
                        time.sleep(0.1)
            yield

    def worker_snapshot(self, name):
        require(WORKER.fullmatch(name), "drain_worker_name_invalid")
        number = name.split("@", 1)[1].split(".", 1)[0]
        result = subprocess.run(["systemctl", "show", name,
            "--property=Type,ActiveState,SubState,MainPID,ControlPID,ControlGroup"],
            capture_output=True, text=True, timeout=5, check=False)
        require(result.returncode == 0, "drain_worker_unavailable")
        props = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        is_active = props.get("ActiveState") in BUSY
        native_config = self.upstream / ".xenoid/instances" / ("phone-" + number) / "config.json"
        native_instance = None
        if native_config.exists():
            configured = document(read(native_config, 1024 * 1024))
            native_instance = configured.get("instance_id")
            require(isinstance(native_instance, str)
                    and re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", native_instance),
                    "drain_native_identity_unverified")
        native_pending = bool(native_instance and any(os.path.lexists(Path("/root/.xenoid/instances") / native_instance / file)
                                                     for file in NATIVE_PENDING))
        path = WORKER_STATE / number / "runs.db"
        if not path.exists():
            require(not is_active, "drain_worker_database_missing")
            return {"active": False, "trusted": False, "pending": native_pending, "runState": None,
                    "runIdentity": None, "processIdentity": None, "eventSequence": 0, "boundarySequence": 0}
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                "drain_database_untrusted")
        if Path(str(path) + "-wal").exists():
            require(Path(str(path) + "-shm").exists(), "drain_readonly_database_unavailable")
        connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            connection.execute("PRAGMA query_only=ON")
            connection.execute("BEGIN")
            pending = connection.execute("SELECT COUNT(*) FROM regeneration_receipts WHERE json_valid(document)=0 OR json_extract(document,'$.status') IS NULL OR json_extract(document,'$.status')!='committed'").fetchone()[0]
            rows = connection.execute("SELECT id,state,config FROM runs WHERE current=1").fetchall()
            require(len(rows) <= 1 and (rows or not is_active), "drain_current_run_invalid")
            row = rows[0] if rows else None
            config = document(row[2]) if row else {}
            event_seq = connection.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
            boundary = connection.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE run_id=? AND message=?",
                                          (row[0], BOUNDARY_MESSAGE)).fetchone()[0] if row else 0
            connection.rollback()
        finally:
            connection.close()
        instance = config.get("instance_id")
        tag = config.get("resource_tag")
        expected_cid = config.get("expected_container_id")
        trusted = bool(row and config.get("run_id") == row[0] and instance == native_instance
            and isinstance(instance, str) and re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", instance)
            and isinstance(tag, str) and re.fullmatch(r"[a-f0-9]{12}", tag)
            and isinstance(expected_cid, str) and SHA.fullmatch(expected_cid))
        if instance and isinstance(instance, str) and re.fullmatch(r"[a-f0-9-]{36}", instance):
            pending = bool(pending) or native_pending or any(os.path.lexists(Path("/root/.xenoid/instances") / instance / file)
                                                            for file in NATIVE_PENDING)
        process_identity = None
        if is_active:
            require(trusted and props.get("Type") == "simple" and props.get("ActiveState") == "active"
                    and props.get("SubState") == "running" and props.get("ControlPID") == "0",
                    "drain_worker_binding_unverified")
            pid = props.get("MainPID", "")
            require(pid.isdigit() and int(pid) > 0, "drain_worker_binding_unverified")
            proc = Path("/proc") / pid
            with (proc / "cmdline").open("rb") as stream:
                command_line = stream.read(64 * 1024 + 1)
            require(len(command_line) <= 64 * 1024, "drain_worker_binding_unverified")
            fields = command_line.split(b"\0")
            marker = b"/opt/xenoid-fleet/panel-scripts/script_host.py"
            require(marker in fields and fields[fields.index(marker)+1:fields.index(marker)+3] == [b"worker", number.encode()],
                    "drain_worker_binding_unverified")
            group = props.get("ControlGroup", "")
            require(worker_cgroup_matches(group, name) and ("0::" + group) in (proc / "cgroup").read_text().splitlines(),
                    "drain_worker_binding_unverified")
            ticks = (proc / "stat").read_text().rsplit(")", 1)[1].split()[19]
            process_identity = (pid, ticks)
            observed = subprocess.run(["docker", "--host", "unix:///var/run/docker.sock", "container", "inspect", expected_cid],
                                      capture_output=True, text=True, timeout=5, check=False)
            require(observed.returncode == 0, "drain_runtime_binding_unverified")
            containers = json.loads(observed.stdout)
            require(len(containers) == 1, "drain_runtime_binding_unverified")
            container = containers[0]; labels = container.get("Config", {}).get("Labels", {})
            require(container.get("Id") == expected_cid and container.get("State", {}).get("Running") is True
                    and labels.get("dev.xenoid.owner") == "xenoid" and labels.get("dev.xenoid.instance_name") == "phone-" + number
                    and labels.get("dev.xenoid.instance_id") == instance and labels.get("dev.xenoid.resource_tag") == tag,
                    "drain_runtime_binding_unverified")
        return {"active": is_active, "trusted": trusted, "pending": bool(pending),
                "runState": row[1] if row else None,
                "runIdentity": (row[0], sha(row[2].encode())) if row else None,
                "processIdentity": process_identity, "eventSequence": event_seq, "boundarySequence": boundary}

    def drain(self, units):
        return drain_readers(self, units, timeout=300)

    @contextmanager
    def deployment_lock(self):
        path = self.addon.parent / ".installer-lock"
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                    and not info.st_mode & 0o022, "deployment_lock_untrusted")
            deadline = time.monotonic() + 30
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    require(time.monotonic() < deadline, "deployment_owner_busy")
                    time.sleep(0.1)
            yield
        finally:
            os.close(fd)

    def overlay_matches(self, package, metadata):
        pointer = self.addon.parent / OVERLAY_POINTER
        if not os.path.lexists(pointer):
            return False
        record = overlay_document(overlay_regular(pointer)[0])
        require(set(record) == {"schema", "nativeManifestSha256"} and record["schema"] == OVERLAY_SCHEMA
                and isinstance(record["nativeManifestSha256"], str) and SHA.fullmatch(record["nativeManifestSha256"]),
                "overlay_pointer_invalid")
        if record.get("nativeManifestSha256") != metadata["nativeManifestSha256"]:
            return False
        incoming = {name: read(package / "source/manager-qa" / name, 1024 * 1024).decode() for name in OVERLAY_NAMES}
        return len(overlay_select(self.addon.parent, incoming)) == 2

    def register_overlay(self, package, metadata):
        native = read(package / "source/nativebundle/manifest.json", 2 * 1024 * 1024)
        require(sha(native) == metadata["nativeManifestSha256"], "overlay_native_pin_changed")
        payloads = {name: read(package / "source/manager-qa" / name, 1024 * 1024) for name in OVERLAY_NAMES}
        return overlay_register(self.addon.parent, native, payloads)

    def sdk_matches(self, package, metadata):
        return sdk_installed(self.addon.parent, package / "sdk", self.upstream)

    def sdk_installer(self, package, metadata, *, check):
        validate_sdk_package(package / "sdk")
        command = [sys.executable, "-B", str(package / "sdk/install-sdk-compat.py"),
                   "--package", str(package / "sdk"), "--manifest-sha256", SDK_MANIFEST,
                   "--upstream", str(self.upstream), "--check" if check else "--apply"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        require(result.returncode == 0, "sdk_check_failed" if check else "sdk_install_failed_retry_same_command")
        answer = document(result.stdout)
        require(answer.get("ok") is True and answer.get("manifestSha256") == SDK_MANIFEST
                and answer.get("runtimeCommandsExecuted") is False and answer.get("serviceChanged") is False,
                "sdk_result_invalid")
        if check:
            require(type(answer.get("sdkChanges")) is int and type(answer.get("registrationChanges")) is int,
                    "sdk_result_invalid")
        else:
            require(answer.get("state") == "committed" and answer.get("sdkSha256") == SDK_AFTER,
                    "sdk_result_invalid")
        return answer

    def control(self, action, names):
        if names:
            result = subprocess.run(["systemctl", action, *names], capture_output=True,
                                    text=True, timeout=180, check=False)
            require(result.returncode == 0, "service_" + action + "_failed_retry_same_command")


def publish_package(temporary, state, key, metadata):
    destination = state / key
    if destination.exists():
        require(destination.is_dir() and not destination.is_symlink(), "package_path_invalid")
        validate_package(destination, metadata)
        return destination
    # Stage on the destination filesystem; publish only a complete validated tree.
    staging = Path(tempfile.mkdtemp(prefix=".package-", dir=state))
    try:
        for name in ("source", "payload", "sdk"):
            shutil.copytree(temporary / name, staging / name, copy_function=shutil.copy2)
        validate_package(staging, metadata)
        for path in staging.rglob("*"):
            if path.is_file():
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
        for directory in sorted((staging, *(p for p in staging.rglob("*") if p.is_dir())),
                                key=lambda p: len(p.parts), reverse=True):
            sync_directory(directory)
        staging.rename(destination)
        sync_directory(state)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return destination


def install(temporary, metadata, state, host):
    info = validate_package(temporary, metadata)
    archive_pins = {row["path"]: row["sha256"] for row in metadata["files"]}
    key = archive_pins[SOURCE] + "-" + archive_pins[PAYLOAD] + "-" + archive_pins[SDK]
    with install_lock(state):
        package = publish_package(temporary, state, key, metadata)
        precheck = host.installer(package, metadata, check=True)
        progress = state / "active-install.json"
        if (not progress.exists() and all(precheck.get(name) == 0 for name in CHANGE_FIELDS)
                and host.overlay_matches(package, metadata) and host.sdk_matches(package, metadata)):
            return {"ok": True, "reused": True, "patchId": info["graphicsPatchId"],
                    "package": str(package), "runtimeCommandsExecuted": False,
                    "existingDeviceStateModified": False}
        if progress.exists():
            record = document(read(progress, 128 * 1024))
            require(record.get("schema") == STATE_SCHEMA and record.get("package") == key
                    and isinstance(record.get("restore"), list)
                    and all(name in TIMERS + SERVICES or WORKER.fullmatch(str(name)) for name in record["restore"]),
                    "different_install_pending")
        else:
            record = {"schema": STATE_SCHEMA, "package": key, "restore": [], "phase": "prepared"}
        units = host.units()
        # Do not terminate a user iteration or its recorded regeneration.
        with host.drain(units) as drained:
            units = host.units()
            completed_workers = drained["completedWorkers"]
            # An activating oneshot must stop before source publication, but its
            # pre-existing job failure must not turn verified source into a failed
            # installation. Timers schedule those jobs again through their normal
            # lifecycle. Filter older recovery records by the same policy.
            record["restore"] = sorted(
                ({name for name in record["restore"] if name not in SERVICES}
                 | {name for name, active in units.items() if active in RUNNING and name not in SERVICES})
                - completed_workers
            )
            record["phase"] = "stopping"
            atomic(progress, record)
            # Timers first: a running oneshot reports activating, not active.
            host.control("stop", list(TIMERS))
            host.control("stop", sorted(set(SERVICES) | {name for name, active in units.items()
                                                        if WORKER.fullmatch(name) and active in BUSY}))
            require(all(active not in BUSY for active in host.units().values()), "service_still_running")
            record["phase"] = "installing"
            atomic(progress, record)
            with host.deployment_lock():
                answer = host.installer(package, metadata, check=False)
                verified = host.installer(package, metadata, check=True)
                require(all(verified.get(name) == 0 for name in CHANGE_FIELDS),
                        "installed_files_unverified_retry_same_command")
                host.register_overlay(package, metadata)
            # The SDK owner acquires this same installer lock itself. Release
            # deployment_lock before calling it; keep all service readers held.
            record["phase"] = "installing-sdk"
            atomic(progress, record)
            sdk_answer = host.sdk_installer(package, metadata, check=False)
            sdk_verified = host.sdk_installer(package, metadata, check=True)
            require(sdk_verified.get("sdkChanges") == 0 and sdk_verified.get("registrationChanges") == 0
                    and host.sdk_matches(package, metadata), "sdk_unverified_retry_same_command")
            record["phase"] = "restoring"
            atomic(progress, record)
            # Restore previously active workers and timers. Never synchronously
            # restart a oneshot whose earlier runtime diagnostic may have failed.
            host.control("start", [name for name in record["restore"] if name not in TIMERS])
            host.control("start", [name for name in record["restore"] if name in TIMERS])
            atomic(state / "installed.json", {"schema": STATE_SCHEMA, "package": key,
                                              "patchId": info["graphicsPatchId"], "sdkManifestSha256": SDK_MANIFEST,
                                              "sdkArchiveSha256": archive_pins[SDK], "complete": True})
            progress.unlink()
            sync_directory(state)
            return {"ok": True, "patchId": info["graphicsPatchId"], "source": answer, "sdk": sdk_answer,
                    "package": str(package), "runtimeCommandsExecuted": False,
                    "existingDeviceStateModified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-metadata", required=True, type=Path)
    parser.add_argument("--release-metadata-sha256", required=True)
    parser.add_argument("--source-archive", required=True, type=Path)
    parser.add_argument("--payload-archive", required=True, type=Path)
    parser.add_argument("--sdk-archive", required=True, type=Path)
    parser.add_argument("--upstream", type=Path, default=Path("/opt/xenoid-fleet/upstream"))
    parser.add_argument("--state-root", type=Path, default=Path("/opt/xenoid-fleet/graphics-addon"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    host = Host(args.upstream.absolute(), GRAPHICS_ADDON)
    metadata, archives = release_inputs(args.release_metadata, args.release_metadata_sha256,
                                         args.source_archive, args.payload_archive, args.sdk_archive)
    with tempfile.TemporaryDirectory(prefix="xenoid-graphics-addon-") as temporary:
        root = Path(temporary)
        extract(archives[SOURCE], root / "source", maximum=32 * 1024 * 1024)
        extract(archives[PAYLOAD], root / "payload", maximum=192 * 1024 * 1024)
        extract(archives[SDK], root / "sdk", maximum=3 * 1024 * 1024)
        info = validate_package(root, metadata)
        host.prerequisite()
        if args.check:
            result = {"ok": True, "check": True, "patchId": info["graphicsPatchId"],
                      "source": host.installer(root, metadata, check=True),
                      "sdkPackageValidated": True, "sdkManifestSha256": SDK_MANIFEST, "runtimeCommandsExecuted": False,
                      "existingDeviceStateModified": False}
        else:
            result = install(root, metadata, args.state_root.absolute(), host)
    print(json.dumps(result, sort_keys=True))




FUNCTIONAL_CONSUMERS = {'sdk-compat/overlay_registry_v3.py': ('96dba76be9b2dccdaaf7bc20a0e74a12c66181fe8f2481f170c86bee9e42ee5e', 30371), 'sdk-compat/source_transition.py': ('50283ae3f4b792070347d4ef360926b0f294a6e6b13f938329c12dff9b5fdfbf', 217366), 'sdk-compat/install-sdk-compat.py': ('c94211c1803ba080cb1d230c9ebb5f979962dcc13276a9ea5ae758f25443a09f', 68073), 'install-source.py': ('5b8c4a290813811e4d932b88ecb8b011fe7335a4af8b27e2c2a7aa554acdd716', 15075), 'controller-update/functional/device_scripts.py': ('aef7c38cea98727e52234c137270b21c5acdf94fd23516d81907df9c42d5f8d6', 147206), 'controller-update/functional/install-controller-functional-overlay.py': ('b346df871ea82f4ce14c751a62b4cbad6b7eef98c449c7fb8e172eb53e0df475', 18814)}
PUBLIC128_RELEASE_BINDING = None

def functional_source_components(source_root,sdk_root,*,owner=0):
 """Load exact code-only integration; distribution/activation is separate."""
 source_root=Path(source_root);sdk_root=Path(sdk_root)
 def load(path,pin,name):
  info=path.lstat();require(path.resolve(strict=True)==path and stat.S_ISREG(info.st_mode)and info.st_uid==owner and info.st_nlink==1 and not info.st_mode&0o022,'functional_module_trust')
  raw=read(path,2*1024**2);require((sha(raw),len(raw))==tuple(pin),'functional_module_pin');module=type(sys)(name);module.__file__=str(path);exec(compile(raw,str(path),'exec'),module.__dict__);return module
 sdk=load(sdk_root/'install-sdk-compat.py',FUNCTIONAL_CONSUMERS['sdk-compat/install-sdk-compat.py'],'_source_functional_sdk');sdk.functional_source_modules(owner=owner)
 source=load(source_root/'install-source.py',FUNCTIONAL_CONSUMERS['install-source.py'],'_source_functional_installer')
 return source,sdk

COMPATIBLE_RELEASE_BINDING=None
EXTERNAL_CALLER_EVIDENCE=None
if __name__ == "__main__":
    try:
        main()
    except (Error, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        error = sys.exc_info()[1]
        code = str(error) if isinstance(error, Error) else "graphics_addon_validation_or_host_operation_failed"
        print(json.dumps({"ok": False, "error": code,
                          "recovery": "If services were paused, retry the same pinned addon command."}, sort_keys=True))
        raise SystemExit(1)
