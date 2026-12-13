"""Reproducible source128 successor package and exact SDK73 reader.

This builder never executes the source under review, activates an installer
default, or claims a runtime qualification. Build from a staged source tree
and review the report before pinning a specific result in the installer.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import types

ROOT = Path(__file__).resolve().parent
ADDON = ROOT.parent
BUILDER = "de39116c1cb2280571de825302524168f16b9b6f87a855f12e61a98f8e08b980"
READER = "96dba76be9b2dccdaaf7bc20a0e74a12c66181fe8f2481f170c86bee9e42ee5e"
CANARY_NATIVE = "0c7959721fad66b42deb157b84877dff92b2774de8739fe7ec876318843d2423"
CANARY_SDK = "f637afad2693a50896882af22600d82b9e36aafa463cef2a99b5ad667e4b62e5"
CANARY_READER = "a8c4957835dc5c70102e772343e160e8546d76a61e39b031ead08920c92febcb"
PARENT_ARCHIVE = "c93edea810239eddb525b4e3b4f0a73bd3592a5bef61d2ae4b2c000c3748fef1"
PARENT = "0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965"
PARENT_SDK = "ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019"
WORKER = "73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356"
PATHS = ("src/xenoid/backend.py", "src/xenoid/convergence.py",
         "src/xenoid/device_identity.py", "src/xenoid/live_observe.py",
         "scripts/google_services_smoke_contract.py")
NATIVE_KEY = "nativebundle/manifest.json"
SDK_KEY = "sdk-manifest.json"
PREFIX = "nativebundle/source/"


def need(value, message):
    if not value:
        raise ValueError("successor_" + message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def module(raw, path):
    result = types.ModuleType("_successor_" + path.stem)
    result.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), result.__dict__)
    return result


def builder():
    path = ADDON / "functional-source/build_distribution.py"
    raw = path.read_bytes()
    need(sha(raw) == BUILDER, "parent_builder_changed")
    return module(raw, path)


def parent():
    b = builder()
    need(b.FAMILIES["compatible128"] == (PARENT, PARENT_SDK, 128)
         and b.WORKER == WORKER, "parent_binding")
    entries = b.family_entries("compatible128")
    need(sha(b.archive(entries)) == PARENT_ARCHIVE, "parent_archive_changed")
    return entries


def reader(native, sdk):
    """Emit the existing reader plus one forward binding. Preserve every old row."""
    b = builder()
    raw = b.pinned(ADDON / "sdk-compat/overlay_registry_v3.py", READER)
    binding = {CANARY_SDK: {"native": CANARY_NATIVE, "parent": PARENT_SDK}}
    suffix = ("\n# Source128 host update. The SDK worker stays byte-identical.\n"
              "FUNCTIONAL_FAMILIES = {**FUNCTIONAL_FAMILIES, **"
              + b.canonical(binding).decode().strip() + "}\n")
    previous = raw + suffix.encode()
    need(sha(previous) == CANARY_READER, "canary_reader_changed")
    binding = {sdk: {"native": native, "parent": PARENT_SDK}}
    return (previous + b"\nFUNCTIONAL_FAMILIES = {**FUNCTIONAL_FAMILIES, **"
            + b.canonical(binding).strip() + b"}\n")


def build(payload):
    """Return the reviewed four sources with their exact test-contract update."""
    need(set(payload) == set(PATHS), "host_path_set")
    b = builder()
    entries = parent()
    manifest = json.loads(entries[NATIVE_KEY][0])
    rows = {r["path"]: r for r in manifest["files"]}
    parent_contract = entries[PREFIX + PATHS[-1]][0]
    changes = []
    for path in PATHS:
        row = rows[path]
        raw = payload[path]
        need(type(raw) is bytes and 0 < len(raw) <= 2 * 1024**2
             and b"\x00" not in raw and row["mode"] == "0644", "host_source")
        compile(raw.decode("utf-8"), path, "exec", dont_inherit=True)
        old, new = row["sha256"], sha(raw)
        need(old != new, "unchanged_" + path)
        row.update(sha256=new, bytes=len(raw), before_sha256=[old])
        entries[PREFIX + path] = (raw, 0o644)
        changes.append({"path": path, "beforeSha256": old, "afterSha256": new,
                        "bytes": len(raw)})
    backend = changes[0]
    old_pin = backend["beforeSha256"].encode()
    need(parent_contract.count(old_pin) == 1
         and payload[PATHS[-1]] == parent_contract.replace(old_pin, backend["afterSha256"].encode(), 1),
         "contract_pin_only")
    native_raw = b.canonical(manifest)
    native = sha(native_raw)
    sdk_doc = json.loads(entries[SDK_KEY][0])
    sdk_doc["nativeManifestSha256"] = native
    sdk_raw = b.canonical(sdk_doc)
    sdk = sha(sdk_raw)
    entries[NATIVE_KEY] = (native_raw, 0o644)
    entries[SDK_KEY] = (sdk_raw, 0o644)
    archive = b.archive(entries)
    registry = reader(native, sdk)
    report = {
        "schema": "dev.xenoid.host-source-successor/v1",
        "parentNative": PARENT, "parentSdk": PARENT_SDK,
        "parentArchiveSha256": PARENT_ARCHIVE, "parentReaderSha256": CANARY_READER,
        "preservedCanary": {"native": CANARY_NATIVE, "sdk": CANARY_SDK},
        "native": native, "sdk": sdk, "workerSha256": WORKER,
        "archiveSha256": sha(archive), "readerSha256": sha(registry),
        "sourceFiles": len(rows), "changes": changes,
        "runtimeQualification": None, "defaultActivation": False,
    }
    return {"entries": entries, "reader": registry, "archive": archive,
            "report": report, "reportRaw": b.canonical(report)}


def from_directory(path):
    b = builder()
    root = Path(path).absolute()
    payload = {}
    for name in PATHS:
        p = root / name
        payload[name] = b.read(p)
        need(stat.S_IMODE(p.lstat().st_mode) == 0o644, "source_mode")
    return build(payload)


def write(candidate, output):
    output = Path(output).absolute()
    need(output.parent.resolve(strict=True) == output.parent, "unsafe_output_parent")
    output.mkdir(mode=0o700)
    files = {"source128.tar.gz": candidate["archive"],
             "overlay_registry_successor.py": candidate["reader"],
             "candidate.json": candidate["reportRaw"]}
    for name, raw in files.items():
        with (output / name).open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        need((output / name).read_bytes() == raw, "output_readback")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    candidate = from_directory(options.source)
    if options.output:
        write(candidate, options.output)
    print(candidate["reportRaw"].decode(), end="")
