#!/usr/bin/env python3
"""Verify the CPU-pair v1 overlay against the tested Mesa checkout and package the v2 sources."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile


ROOT = Path(__file__).resolve().parent
BASE = "9f976ca0f21f2f147a965bab78d2fe704a199f212a5e77676c5fd4cb7e49cd78"
MANIFEST = "2039f2086d8c7d0513be32b38ee967b393cf1dba4598454260955db961de6683"
DRIVER = "ea7915f5acc2feb7e9f3d2f01b0b13ece93fdb40cf234b2f4d14c34d7e83afe5"
CHANGED = {
    "lvp_device.c": "9d663d10d3323f10f767c73d4a5523ebfbb576747aeb99509fe25390fb40367e",
    "lvp_image.c": "55bb5b5e938c91d52de7eed2197d246154fecffc16ea5afb18850388d84200df",
    "lvp_formats.c": "92a8acfc36b77e00b0391206746d8b7d3ca938516dd0f5aad8c1fde48338857c",
    "lvp_private.h": "c8563e7c49a7ed23bcd1a76eb690ad0939cf4849194262c7851d417d37423d61",
}
PATCHES = {
    "0005-lavapipe-image-compression-control.patch": "c1de7c5c30b402305beca4420ce6d9530016c38b08457156cfbcdfcbf5547c0e",
    "0006-lavapipe-linear-layout.patch": "74c1b6f39022ff1627ccb41426aa8b340699d184f214c920d42da5cd4f1b00b7",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def sums(files):
    return "".join(f"{sha(data)}  {name}\n" for name, data in sorted(files.items()) if name != "SHA256SUMS").encode()


def package(base, mesa, candidate, out):
    original = base.read_bytes()
    require(sha(original) == BASE, "Wrong base source archive")
    manifest = candidate.read_bytes()
    require(sha(manifest) == MANIFEST, "Unexpected candidate manifest")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(original), mode="r:xz") as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            require(member.isfile() and not path.is_absolute() and ".." not in path.parts and member.name not in files,
                    "Unexpected source entry")
            files[member.name] = archive.extractfile(member).read()
    require(set(files["SHA256SUMS"].splitlines()) == set(sums(files).splitlines()), "Baseline digest mismatch")
    old, new = (json.loads(value) for value in (files["candidate.json"], manifest))
    before = {f["path"]: f for f in old["files"]}
    after = {f["path"]: f for f in new["files"]}
    target = "vendor/lib64/hw/vulkan.lvp.so"
    require(before.keys() == after.keys() and old["baseImageIds"] == new["baseImageIds"] and len(after) == 27 and
            [k for k in before if before[k] != after[k]] == [target] and after[target]["sha256"] == DRIVER,
            "Expected a Vulkan-only candidate")
    changed = {}
    for key in list(files):
        if not key.startswith("overlay/"):
            continue
        source = mesa / key[len("overlay/"):]
        data = source.read_bytes()
        if data != files[key]:
            require(key == "overlay/src/gallium/frontends/lavapipe/" + source.name, "Unexpected source scope")
            changed[source.name] = sha(data)
            files[key] = data
    require(changed == CHANGED, "Unexpected differences in the source overlay")
    files["candidate.json"] = manifest
    for name, digest in PATCHES.items():
        data = (ROOT / "patches" / name).read_bytes()
        require(sha(data) == digest, "Patch digest mismatch")
        files["review/" + name] = data
    build = files["BUILD.md"].decode()
    build = build.replace("The four review patches are already included in these final sources.",
                          "All six patches are incorporated into the final source overlay.")
    files["BUILD.md"] = (build + """
The two incremental review patches in review/ document changes from the CPU
pair v1 overlay. They are already present in the four updated Lavapipe files.
The control API queries the backend's actual compression state and supports
uncompressed storage on llvmpipe. No fixed-rate encoder is bundled. The linear
layout update computes the size of one subresource and keeps plane offsets
stable before and after binding. The original source and component notices
are retained in base-notices/. Keep these notices with the source distribution.
""").encode()
    files["SHA256SUMS"] = sums(files)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz", format=tarfile.USTAR_FORMAT, preset=6) as archive:
        for key, data in sorted(files.items()):
            item = tarfile.TarInfo(key)
            item.size = len(data)
            item.mode = 0o755 if key == "build-android.sh" else 0o644
            archive.addfile(item, io.BytesIO(data))
    raw = buf.getvalue()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:xz") as archive:
        readback = {m.name:archive.extractfile(m).read() for m in archive}
    require(readback == files and sums(readback) == readback["SHA256SUMS"], "Source read-back mismatch")
    out.mkdir(parents=True, exist_ok=True)
    name = "xenoid-cpu-pair-v2-sources.tar.xz"
    (out / name).write_bytes(raw)
    metadata = dict(name=name, sha256=sha(raw), bytes=len(raw), members=len(files), sourceOverlay=sum(
        k.startswith("overlay/") for k in files), baseNotices=sum(k.startswith("base-notices/") for k in files),
        changed=changed, patches=PATCHES, baselineSource=BASE, candidateManifest=MANIFEST, candidateId=new["id"])
    (out / "source-manifest.json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")
    return metadata


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "mesa", "candidate", "out"):
        p.add_argument("--" + key, type=Path, required=True)
    print(json.dumps(package(**vars(p.parse_args())), indent=2))
