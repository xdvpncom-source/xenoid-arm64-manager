The payload contains Mesa llvmpipe and Lavapipe, LLVM, libdrm, the Android NDK C++ runtime, an Android-derived gralloc implementation and Xenoid graphics probes and startup scripts. Each component retains its own license.

| Component | Included material |
| --- | --- |
| Mesa 25.2.8 and libdrm 2.4.123 | Pinned upstream archives, original license files and the full applied Mesa patch series |
| LLVM 20.1.6 | Apache-2.0 with LLVM Exceptions notice, pinned source URL and digest in the fetch recipe, and the unmodified Target.cpp input used by the build |
| Android NDK 27.2.12479018 | NDK and toolchain notices covering the redistributed C++ runtime and statically linked runtime portions |
| ASTC HDR helper | Arm's Apache-2.0 header, license and scalar adaptation source, with its upstream commit recorded in the source |
| Android gralloc | Apache-2.0 source headers, complete used gralloc source and build scripts |
| Xenoid probes, host code and scripts | GPL-3.0-or-later default license, original NOTICE and applicable file-specific notices |

`xenoid-rootfs-graphics-sources-licenses.tar.gz` carries the source inputs, recipes and license texts. `files.json` identifies those files by SHA-256. The upstream Mesa, libdrm and glslang archives are included. LLVM and common CMake source URLs and hashes are pinned by `source/project/native/mesa-build/fetch_sources.py`.

The distributed host integration remains a source addon for the pinned Xenoid revision. The complete original source overlay is included in the source package. Redistribution should preserve the license texts, source notices, modification patches and corresponding build inputs alongside the binary payload.

The recorded CPU implementation and public graphics labels describe the tested compatibility profile. The package grants no Google certification, Widevine provisioning or graphics conformance certification.
