"""Build the separate reviewed host installer patch, offline.

The package contains the pinned source owner, both original readers, the
predecessor source and the reviewed delta. It has no install-on-extract hook.
Run with --output PATH to create a new archive. Existing outputs are refused.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import types

ROOT = Path(__file__).resolve().parent
ADDON = ROOT.parent


def entries():
    path = ROOT / "transition.py"
    t = types.ModuleType("_source_successor")
    t.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), t.__dict__)
    b, candidate = t.reviewed()
    loader = b.builder()
    original = b.parent()
    files = {}
    for name in ("build.py", "transition.py", "controller.py", "candidate.json", "delta.json"):
        files["functional-successor/" + name] = (loader.read(ROOT / name), 0o644)
    for name, pin in t.CANARY_PINS.items():
        files["functional-successor-canary/" + name] = (loader.pinned(t.CANARY / name, pin), 0o644)
    for name in ("install-source.py", "sdk-compat/install-sdk-compat.py",
                 "sdk-compat/overlay_registry_v3.py", "sdk-compat/source_transition.py",
                 "functional-source/build_distribution.py"):
        files[name] = (loader.read(ADDON / name), 0o644)
    files["functional-source/native/" + b.PARENT] = original[b.NATIVE_KEY]
    files["functional-source/sdk/" + b.PARENT_SDK] = original[b.SDK_KEY]
    files["nativebundle/apply.py"] = original["nativebundle/apply.py"]
    files["SOURCE-NOTICES.md"] = original["SOURCE-NOTICES.md"]
    # Preserve the frozen builder layout, using its content-addressed fallback
    # so this add-on does not shadow a legacy nativebundle/source directory.
    for name, (raw, mode) in original.items():
        if name.startswith(b.PREFIX):
            files["functional-source/payload/" + t.sha(raw)] = (raw, 0o644)
        elif name.startswith("manager-qa/"):
            files["functional-source/" + name] = (raw, mode)
    return loader, candidate, files


def package():
    loader, candidate, files = entries()
    raw = loader.archive(files)
    return raw, {"archiveSha256": hashlib.sha256(raw).hexdigest(),
                 "bytes": len(raw), "files": len(files), "candidate": candidate["report"],
                 "schema": "dev.xenoid.host-source-installer-patch/v1"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raw, summary = package()
    if args.output:
        with args.output.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if args.output.read_bytes() != raw:
            raise RuntimeError("archive_readback")
    print(json.dumps(summary, sort_keys=True))
