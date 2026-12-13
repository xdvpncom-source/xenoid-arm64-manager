#!/usr/bin/env python3
"""Build standalone, public-loader-only Android tests. This script never deploys them."""
import argparse
import hashlib
import io
import json
import lzma
from pathlib import Path
import re
import subprocess
import struct
import tarfile


ROOT = Path(__file__).resolve().parent
PROBES = ("layout", "transfer", "attachments", "ahb")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def archive(files):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, data in sorted(files.items()):
            item = tarfile.TarInfo(name)
            item.mode = 0o755
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    return lzma.compress(stream.getvalue(), preset=6)


def shader(tool, directory):
    shader_tool = tool.parents[4] / "shader-tools" / tool.parent.name
    spv = directory / "decode_mode.spv"
    subprocess.run([str(shader_tool / "glslc"), "--target-env=vulkan1.1", "-O",
                    str(ROOT / "decode_mode.comp"), "-o", str(spv)], check=True)
    subprocess.run([str(shader_tool / "spirv-val"), "--target-env", "vulkan1.1", str(spv)], check=True)
    words = ",".join(hex(x[0]) for x in struct.iter_unpack("<I", spv.read_bytes()))
    (directory / "decode_mode_spv.h").write_text("static const uint32_t compute_code[]={" + words + "};\n")


def build(tool, out, probes=PROBES, filename="public-qa.tar.xz", manifest="manifest.json"):
    out.mkdir(parents=True, exist_ok=True)
    records, executables = {}, {}
    compiler = tool / "aarch64-linux-android33-clang"
    flags = ["-std=c17", "-Wall", "-Wextra", "-Werror", "-Wformat=2", "-Oz",
             "-fstack-protector-strong", "-D_FORTIFY_SOURCE=2", "-ffunction-sections", "-fdata-sections"]
    link = ["-Wl,-z,max-page-size=16384,-z,relro,-z,now,-z,noexecstack,--strip-all,--gc-sections"]
    for name in probes:
        source = ROOT / (name + ".c")
        path = out / name
        lines = source.read_text()
        if 'dlopen("libvulkan.so"' not in lines or any(x in lines for x in
                ("vk_icd", "argv[", "deviceName", "deviceID", "vendorID", "pipelineCacheUUID")):
            raise ValueError(f"{name} must use the Android loader exclusively and omit identifiers")
        compile_args = [str(compiler), *flags, source.name]
        libraries = ["-ldl"] + (["-landroid"] if name == "ahb" else ["-lm"] if name == "astc" else [])
        if name == "astc":
            shader(tool, out)
            compile_args.extend(["-I", str(out.resolve())])
        subprocess.run([*compile_args, *link, *libraries, "-o", str(path.resolve())], cwd=ROOT, check=True)
        analysis = subprocess.run([*compile_args, "--analyze", "-Xanalyzer", "-analyzer-output=text", "-o", "/dev/null"],
                                  cwd=ROOT, capture_output=True, check=True, text=True)
        if analysis.stderr.strip():
            raise ValueError(analysis.stderr)
        elf = subprocess.check_output([str(tool / "llvm-readelf"), "--wide", "-h", "-l", "-d", "--dyn-syms", str(path)], text=True)
        deps = sorted(re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", elf))
        expected = ["libc.so", "libdl.so"] + (["libandroid.so"] if name == "ahb" else ["libm.so"] if name == "astc" else [])
        if sorted(expected) != deps or "AArch64" not in elf or "NOW PIE" not in elf:
            raise ValueError(f"Unexpected ELF for {name}: {deps}")
        raw = path.read_bytes()
        if b"vk_icd" in raw or b"libvulkan.so\0" not in raw or b"vkGetInstanceProcAddr\0" not in raw:
            raise ValueError(f"Unexpected Vulkan dispatch symbols in {name}")
        records[name] = dict(sha256=digest(raw), bytes=len(raw), sourceSha256=digest(source.read_bytes()), needed=deps)
        if name == "astc":
            records[name]["inputs"] = {p: digest((ROOT / p).read_bytes()) for p in ("astc_vectors.h", "decode_mode.comp")}
        executables[name] = raw
    packed = archive(executables)
    (out / filename).write_bytes(packed)
    meta = {"schema": "cpu-vulkan-public-qa/v1", "target": "android-33-arm64-v8a",
            "interface": "framework-loader", "executables": records,
            "archive": {"name": filename, "bytes": len(packed), "sha256": digest(packed)}}
    (out / manifest).write_text(json.dumps(meta, sort_keys=True, indent=2) + "\n")
    return meta


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--toolchain-bin", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--render", action="store_true", help="Build ASTC and subpass regressions only")
    args = cli.parse_args()
    extra = (("astc", "subpass"), "public-render.tar.xz", "render-manifest.json") if args.render else ()
    print(json.dumps(build(args.toolchain_bin.resolve(), args.out.resolve(), *extra), indent=2))
