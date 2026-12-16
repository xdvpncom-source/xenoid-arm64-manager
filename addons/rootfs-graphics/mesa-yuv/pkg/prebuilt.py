"""Reconstruct the three pinned YUV libraries from a detached DS directory."""

import argparse
import bz2
import hashlib
import json
import os
from pathlib import Path
import struct


HERE = Path(__file__).resolve().parent
MANIFEST_SHA = "072829c9ffa10ef96f6db026ec3aa8b3b26d604f06f6dbd7217b915d3b3d01ef"
# DS byte count and hash, then BSDIFF40 byte count and hash.
INPUTS = {
    "vendor/lib64/egl/libEGL_mesa.so": (
        327624, "7d70f3cba467ea562308bdfa97929e4fc6077c220940a4f3d91452ddf7e9beef",
        5425, "ffc534cf4ac5b74bd40c7af0d9accb564d22683dfdb232eeae9cbba0d302d0e4"),
    "vendor/lib64/hw/vulkan.lvp.so": (
        11860528, "dba72650e7a9b0f6e5b1ae5a1f1f0d8a2094b9a1d56624d3d325297e0456a596",
        34578, "6baf60c8f34cc7d9747e3cdb7bfe1506cd1ad3a9e63c4296649ee4cade618219"),
    "vendor/lib64/libgallium_dri.so": (
        15469216, "0691564be7dc6eba340602873fd26b2f9e3f1c51d33adf69196342d05f090941",
        73974, "e1a630b2a2aa25a5878834fc722ef11aa184d26664f08dfcb4f4aa5e7d3d9ae2"),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pinned(path, size, expected):
    require(path.is_file() and not path.is_symlink() and path.resolve() == path,
            f"expected regular file: {path.name}")
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    require(len(raw) == size and sha(raw) == expected, f"size or digest mismatch: {path.name}")
    return raw


def unpack(raw, limit):
    reader = bz2.BZ2Decompressor()
    decoded = reader.decompress(raw, max_length=limit + 1)
    require(reader.eof and not reader.unused_data and len(decoded) <= limit, "bad bzip2 stream")
    return decoded


def reconstruct(old, patch, size):
    """Decode only the bounded, in-range BSDIFF40 runs used by this release."""
    magic, nc, nd, output_size = struct.unpack_from("<8sQQQ", patch)
    require(magic == b"BSDIFF40" and output_size == size and 32 + nc + nd < len(patch),
            "bad delta header")
    split = 32 + nc
    controls = unpack(patch[32:split], 8192)
    diff = unpack(patch[split:split + nd], size)
    extra = unpack(patch[split + nd:], size)
    require(len(controls) % 24 == 0 and len(diff) + len(extra) == size, "bad delta lengths")
    out = bytearray()
    pos = d = e = 0
    for add, copy, seek in struct.iter_unpack("<QQQ", controls):
        require(0 <= pos <= len(old) - add and d + add <= len(diff)
                and e + copy <= len(extra) and add + copy > 0, "bad delta run")
        out.extend((a + b) & 255 for a, b in zip(old[pos:pos + add], diff[d:d + add]))
        out.extend(extra[e:e + copy])
        d += add
        e += copy
        # BSDIFF40 uses sign-magnitude little-endian integers for relative seeks.
        pos += add + (seek if seek < 1 << 63 else -(seek - (1 << 63)))
    require(len(out) == size and d == len(diff) and e == len(extra), "incomplete delta")
    return out


def build(ds, out):
    require(not os.path.lexists(out), "output must be a new directory")
    require(ds.is_dir() and not ds.is_symlink(), "invalid DS directory")
    ds = ds.resolve(strict=True)
    out = out.parent.resolve(strict=True) / out.name
    require(ds not in out.parents, "output must be outside DS")
    flat = any(os.path.lexists(ds / Path(k).name) for k in INPUTS)
    tree = any(os.path.lexists(ds / k) for k in INPUTS)
    require(flat != tree, "expected one flat or vendor-tree DS layout")
    manifest = json.loads(pinned(HERE / "candidate.json", 7233, MANIFEST_SHA))
    rows = {r["path"]: r for r in manifest["files"]}
    inputs = {}
    for path, (size, digest, delta_size, delta_sha) in INPUTS.items():
        name = Path(path).name
        old = pinned(ds / (name if flat else path), size, digest)
        patch = pinned(HERE / "deltas" / (name + ".bsdiff"), delta_size, delta_sha)
        inputs[path] = old, patch
    results = {}
    for path, (old, patch) in inputs.items():
        row = rows[path]
        data = reconstruct(old, patch, row["bytes"])
        require(sha(data) == row["sha256"], "reconstructed library mismatch")
        results[Path(path).name] = data

    # Validate all inputs and outputs before making the first filesystem change.
    out.mkdir(mode=0o700)
    for name, data in results.items():
        dest = out / name
        with dest.open("xb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), 0o644)
        pinned(dest, len(data), sha(data))
    return {"id": manifest["id"], "libraries": {k: sha(v) for k, v in results.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ds", type=Path, required=True, help="DS files or DS tree containing vendor/")
    parser.add_argument("--out", type=Path, required=True, help="new directory outside the DS input")
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.ds, args.out), sort_keys=True))
    except (OSError, ValueError, struct.error) as error:
        parser.error(str(error))
