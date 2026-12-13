# Source for the two Mesa ARM64 software libraries

Use pristine Mesa 25.2.8 from the v2 source archive. Its tarball
`mesa-25.2.8.tar.xz` has SHA-256
`097842f3e49d996868b38688db87b006f7d4541e93ce86d2f341d8b3e7be7c93`.
The accompanying `overlay/` is the complete set of modified or added
source files against pristine Mesa in src, include, bin and the top-level
Meson files. It includes the actual CPU backend, ASTC and subpass changes.
The four review patches are already included in these final sources.

1. Run `sha256sum -c SHA256SUMS`. Extract the pristine Mesa tree as
   `mesa/` and copy `overlay/.` over `mesa/`. Remove the obsolete sources listed in `REMOVED.txt` only from that scratch tree. Use the Android preparation
   and dependency instructions from the v2 source archive for the
   LLVM 20.1.6 headers and generated headers, libLLVM.so, libdrm 2.4.123,
   glslang 16.6.0 and the Android NDK 27.2.12479018 (API 33).
2. Keep the software renderer configuration. Apply no renderer profile,
   additional driver patches or driver overrides. Place libdrm under
   `mesa/subprojects/libdrm-2.4.123`. Create an absolute `TASK_ROOT`
   with `sources/llvm`, `llvm-generated-include` and an empty
   `empty-pkgconfig` directory. Put the host build tools on PATH.
3. Substitute the absolute paths for `@TOOLS@` (TASK_ROOT), `@NDK_BIN@`
   (the NDK prebuilt toolchain bin) and `@LIBLLVM@` (the Android shared
   LLVM library) in the two templates. Save the configured cross file as
   `$TASK_ROOT/android-aarch64.ini` and the LLVM fallback definition as
   `mesa/subprojects/llvm/meson.build`.
4. Export TASK_ROOT and TASK_MESON (path to Meson) and run
   `bash build-android.sh` in this directory. The two delivered files
   are `android/src/gallium/targets/lavapipe/vulkan.lvp.so` and
   `android/src/gallium/targets/dri/libgallium_dri.so`. Use the linker
   outputs directly. The driver pair uses the existing Android runtime
   dependencies. No other tool or library from this build is installed.

SHA-256 digests in candidate.json bind the tested artifacts. Reproduction
across toolchains has not been established. A different binary requires
a new manifest and testing. Retain the notices and the v2 and v3 source
archives for the unchanged runtime, allocator, helper and official input.
