#!/usr/bin/env python3
"""Check exact, offline captures from the unprivileged Android public Vulkan probes."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile


ROOT = Path(__file__).resolve().parent
DRIVERS = {
    "v1": "4c667e629bb012329504405621244b92ec13e9b74deef24535e677a5aca811ec",
    "v2": "ea7915f5acc2feb7e9f3d2f01b0b13ece93fdb40cf234b2f4d14c34d7e83afe5",
}
BUNDLES = {
    "manifest.json": ("0d5f8848289f66d05e29aafa7b1a04aacbdd15b5ca908dd7af7055f050ddecb7",
                      "public-qa.tar.xz", {"layout", "transfer", "attachments", "ahb"}),
    "render-manifest.json": ("d45258a4961878d005978fb08f0aa1f9ebe2ca6ec3487407e2a2c981fa43cdeb",
                             "public-render.tar.xz", {"astc", "subpass"}),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def strict_json(data):
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, "duplicate JSON key")
            result[k] = v
        return result

    def reject(_):
        raise ValueError("non-finite JSON number")

    return json.loads(data, object_pairs_hook=pairs, parse_constant=reject)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path, maximum):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= maximum,
            "missing, linked or oversized input")
    return path.read_bytes()


def verify_assets(directory):
    checked = {}
    for name, (pin, archive_name, members) in BUNDLES.items():
        raw = read(directory / name, 8192)
        require(digest(raw) == pin, "manifest hash mismatch")
        manifest = strict_json(raw)
        files = manifest["executables"]
        require(set(files) == members, "wrong executable list")
        data = read(directory / archive_name, 100000)
        require(manifest["archive"] == dict(name=archive_name, bytes=len(data), sha256=digest(data)),
                "archive hash mismatch")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:xz") as tar:
            require(len(tar.getmembers()) == len(files) and set(tar.getnames()) == members,
                    "archive member mismatch")
            for item in tar:
                row = files[item.name]
                require(item.isfile() and item.mode == 0o755 and item.size == row["bytes"],
                        "invalid executable type, mode or size")
                program = tar.extractfile(item).read()
                require(digest(program) == row["sha256"], "executable hash mismatch")
                require(digest(read(ROOT / (item.name + ".c"), 128000)) == row["sourceSha256"],
                        "source hash mismatch")
                for extra, expected in row.get("inputs", {}).items():
                    require(digest(read(ROOT / extra, 128000)) == expected, "shader or vector mismatch")
                checked[item.name] = row["sha256"]
    return checked


def expected(version):
    require(version in DRIVERS, "unknown driver generation")
    current = version == "v2"

    def record(code, **values):
        return {"exit": code, "result": dict(interface="framework-loader", **values)}

    absent = record(77, passed=False, reason="extension_absent")
    return {
        "layout": record(0 if current else 3, passed=current, cpu=True, images=11, multiplanar=4,
                         disjoint=2, coreQueries=88, extQueries=88 if current else 0,
                         outOfBounds=0 if current else 27, layoutChangesAfterBind=0 if current else 3,
                         overlaps=0, nonzeroMips=20, nonzeroLayers=17, depthOverOne=2,
                         uploads=11 if current else 2, verifiedBytes=4416 if current else 384),
        "transfer": record(0, passed=True, cpu=True, extension=True, feature=True, fixedRate=False,
                           compressionDisabled=True, formats=4, requests=7, cases=56, fences=56, layouts=224,
                           nonzeroMipChecks=112, nonzeroLayerChecks=112, transferredBytes=51884,
                           linearMappedBytes=25942) if current else absent,
        "attachments": record(0, passed=True, requests=7, attachmentCases=28, msaa4Resolves=14,
                              checkedPixels=7084, fences=28, layouts=42) if current else absent,
        "ahb": record(0, passed=True, status="pass", reason="verified", vkResult=0, imported=True,
                      bound=True, layout=True, extLayout=current, fence=True, verifiedPixels=256),
        "subpass": record(0, passed=True, paths=2, cases=20, statusChecks=48, checkedPixels=5120, fences=20),
        "astc": record(0, passed=True, formats=42, perViewPixels=33624, rgb9e5SuitePixels=46236,
                       hdrPixels=12612, views=297, fences=99),
    }


def verify_capture(version, capture):
    require(version in DRIVERS, "unknown driver generation")
    require(type(capture) is dict and set(capture) == {"beforeSha256", "afterSha256", "probes"},
            "unexpected capture schema")
    require(capture["beforeSha256"] == capture["afterSha256"] == DRIVERS[version],
            "wrong driver or driver changed during capture")
    probes = capture["probes"]
    target = expected(version)
    require(type(probes) is dict and set(probes) == set(target), "six distinct probes required")
    # JSON serialization distinguishes true from 1, and 0 from false or 0.0.
    for name, wanted in target.items():
        require(json.dumps(probes[name], sort_keys=True, allow_nan=False) == json.dumps(wanted, sort_keys=True),
                "unexpected " + name + " result")
    return {"controlMatched": True, "generation": version, "driverSha256": DRIVERS[version],
            "sixResultsVerified": True, "candidatePassed": version == "v2"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, help="directory with the two archives and pinned manifests")
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--expect", choices=tuple(DRIVERS))
    args = parser.parse_args()
    if bool(args.capture) != bool(args.expect) or not (args.capture or args.assets):
        parser.error("Pass --assets, --capture with --expect, or both")
    output = {}
    try:
        if args.assets:
            output["assets"] = verify_assets(args.assets)
        if args.capture:
            output.update(verify_capture(args.expect, strict_json(read(args.capture, 32768))))
    except (ValueError, KeyError, OSError, tarfile.TarError, RecursionError) as exc:
        print(json.dumps({"controlMatched": False, "error": str(exc)}))
        return 1
    print(json.dumps(output, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
