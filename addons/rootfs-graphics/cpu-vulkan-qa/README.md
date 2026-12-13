# CPU Vulkan public-loader verification

These six test programs use Android's public Vulkan loader and a CPU Vulkan device. They accept no arguments and cannot choose a different driver. They do not install files, reboot, change input services, collect identifiers or use protected buffers. The optional collector checks the test executable hashes and reads the installed Vulkan library hash before and after the probes.

## Build and verify

Use Android NDK 27.2.12479018 with its API 33 AArch64 compiler, shader tools and Python 3. The toolchain path below refers to the NDK installation. Use the NDK host tag for the build machine.

```sh
tool="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/$NDK_HOST_TAG/bin"
out="$(mktemp -d)"
python3 -B build.py --toolchain-bin "$tool" --out "$out"
python3 -B build.py --toolchain-bin "$tool" --out "$out" --render
python3 -B verify.py --assets "$out"
python3 -B ../../../tests/test_cpu_vulkan_qa.py
```

The two commands produce `public-qa.tar.xz` and `public-render.tar.xz` with six executables total. `manifest.json` and `render-manifest.json` contain the archive, input and program hashes. The verifier pins the exact artifacts used for this release. A compiler or shader tool update can change the hashes. Review and requalify a new build before updating pins.

## Collect and evaluate

In an isolated Android test directory containing the six verified executables and `collect.sh`, run `sh collect.sh` as an ordinary account. Capture stdout separately from stderr. Each program can also run individually with no arguments. The collector performs no installation or update. Hash checks cover the locally visible library at `/vendor/lib64/hw/vulkan.lvp.so` and the six tools. The public loader checks exercise their observed behavior independently.

The collector writes one JSON record with `beforeSha256`, `afterSha256`, and `probes`. Each probe entry contains the process exit code in `exit` and its parsed JSON in `result`. The collector's own successful exit only confirms collection. Evaluate each captured record on the host.

```sh
python3 -B verify.py --capture baseline.json --expect v1
python3 -B verify.py --capture candidate.json --expect v2
python3 -B verify.py --capture after-rollback.json --expect v1
```

`v1` is a negative control for the two fixes. The expected failures there establish that the earlier behavior returned. A successful v1 control has `controlMatched=true` and `candidatePassed=false`. A successful candidate requires all six probes, exact counters and both matching hashes. A skipped probe, including unsupported hardware buffers, fails the candidate check. A receipt alone cannot establish that an actual rollback occurred or that application data survived it.

| Probe | Original CPU pair v1 | CPU pair v2 |
| --- | --- | --- |
| layout | Exit 3 with 27 invalid size ranges and 3 changed plane offsets | 88 core and 88 EXT layout queries, 11 verified uploads, 4,416 bytes checked, no drift or invalid range |
| transfer | Exit 77 with extension absent | 56 transfer cases across four formats and seven compression requests, 224 layout checks |
| attachments | Exit 77 with extension absent | 28 render passes including 14 four-sample resolves and 7,084 pixels |
| ahb | 256 pixels with core layout only | 256 pixels with both layouts, a dedicated import and a signaled fence |
| subpass | 20 core and KHR cases, 48 status checks and 5,120 pixels | Same expected behavior |
| astc | 42 formats, 33,624 per-view and 46,236 shared-exponent suite pixels | Same expected behavior |

The layout test checks 1D, 2D and 3D images, layers, mipmaps, BC1, ETC2, ASTC and two- and three-plane YUV. It skips pixel uploads whenever layout metadata fails bounds or consistency checks. The unprotected Android hardware buffer test binds before querying and maps only a separate readback buffer. The ASTC test retains the original synthetic 13 × 9 gradient, constant and HDR fixtures for 4 × 4 blocks. The other thirteen block footprints use compact constant blocks with two updates and three concurrent views. The 12,612 actual HDR checks are included in the shared-exponent suite. This compact regression set covers a subset of the larger offline image corpus.

## Corresponding source

The [two incremental patches](patches) apply in numeric order to the CPU pair v1 source tree. The first enables application requests and readback for [image compression control](https://docs.vulkan.org/refpages/latest/refpages/source/VK_EXT_image_compression_control.html). This CPU driver uses uncompressed storage and reports zero fixed rates. The second corrects [linear subresource sizes and plane offsets](https://docs.vulkan.org/refpages/latest/refpages/source/VkSubresourceLayout.html) while retaining the existing renderer and capabilities. The [binding requirement for Android hardware buffers](https://docs.vulkan.org/refpages/latest/refpages/source/vkGetImageSubresourceLayout.html) still applies.

The complete release overlay already incorporates both fixes. Keep its original notices and the referenced upstream source archives. To reconstruct this overlay, use the CPU pair v1 sources archive, the patched Mesa 25.2.8 checkout, and the final v2 manifest.

```sh
python3 -B build_sources.py --base "$CPU_PAIR_V1_SOURCES" --mesa "$PATCHED_MESA" --candidate "$V2_MANIFEST" --out "$out"
```

The script verifies the 27 target entries and rejects changes beyond the Vulkan library and four reviewed source files. It produces `xenoid-cpu-pair-v2-sources.tar.xz` and `source-manifest.json`. Follow `BUILD.md` in the archive for the Android library build. See [source notices](NOTICES.md).
