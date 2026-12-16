"""Build or verify the detached graphics manifest. No installation or signing."""
import argparse
import hashlib
import json
from pathlib import Path


BASE_ID = "e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf"
BASE_SHA = "a0821eb87cea543f7c9b8408f3cd940a2e8d1671a2fe52d92273b9088aa3882c"
NEW_ID = "0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2"
NEW_SHA = "072829c9ffa10ef96f6db026ec3aa8b3b26d604f06f6dbd7217b915d3b3d01ef"
LIBRARIES = {
    "vendor/lib64/egl/libEGL_mesa.so":
        (328184, "6390727db5a8272309c6d55f1df30231ae16d50aec1b0c6b77d0302bf806da97"),
    "vendor/lib64/hw/vulkan.lvp.so":
        (11861480, "391e519473e14f2778e147ab3e1a1da0360c83f5663e249b24e939268a9afb97"),
    "vendor/lib64/libgallium_dri.so":
        (15469712, "d71b5c7d7ec4dac7eafd233fe8b08a76c45b7b4c38495513a7d77d907a96325b"),
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(doc):
    return (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path, limit):
    require(not path.is_symlink() and path.is_file(), f"expected regular file: {path.name}")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, f"oversized file: {path.name}")
    return raw


def build(base, libs):
    raw = read(base, 65536)
    require(digest(raw) == BASE_SHA, "unexpected DS manifest digest")
    doc = json.loads(raw)
    require(doc.pop("id") == BASE_ID == digest(canonical(doc)), "invalid DS manifest ID")
    rows = {r["path"]: r for r in doc["files"]}
    require(len(rows) == len(doc["files"]) == 27 and LIBRARIES.keys() <= rows.keys(),
            "unexpected graphics manifest layout")
    require(not libs.is_symlink() and libs.is_dir()
            and {p.name for p in libs.iterdir()} == {Path(k).name for k in LIBRARIES},
            "expected exactly three libraries in the input directory")
    for path, (size, sha) in LIBRARIES.items():
        name = Path(path).name
        data = read(libs / name, size)
        require(len(data) == size and digest(data) == sha, f"size or digest mismatch: {name}")
        require(data[:7] == b"\x7fELF\x02\x01\x01" and data[16:20] == b"\x03\x00\xb7\x00",
                f"expected AArch64 ELF shared object: {name}")
        rows[path].update(bytes=size, sha256=sha)
    doc["id"] = digest(canonical(doc))
    result = canonical(doc)
    require(doc["id"] == NEW_ID and digest(result) == NEW_SHA, "unexpected candidate manifest")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path, help="published DS candidate.json")
    parser.add_argument("--libs", required=True, type=Path, help="directory of three rebuilt .so files")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="empty or new output directory")
    action.add_argument("--verify", type=Path, help="candidate.json to check without writing")
    args = parser.parse_args()
    try:
        expected = build(args.base, args.libs)
        path = args.verify
        if args.out is not None:
            args.out.mkdir(mode=0o700, exist_ok=True)
            require(not args.out.is_symlink() and not any(args.out.iterdir()),
                    "output directory must be empty and not a symlink")
            path = args.out / "candidate.json"
            with path.open("xb") as stream:
                stream.write(expected)
        require(read(path, len(expected)) == expected, "candidate differs from canonical bytes")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"id": NEW_ID, "sha256": NEW_SHA, "bytes": len(expected)}, sort_keys=True))


if __name__ == "__main__":
    main()
