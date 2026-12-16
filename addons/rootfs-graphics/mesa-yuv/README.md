# Android 13 ARM64 Mesa YUV default

Patch 0010 converts verified Xenoid YUV plane addresses into byte offsets while
the allocation is locked. It rejects invalid plane geometry and checks the end
of each imported plane against its allocation before llvmpipe accesses it.
The three changed files in the 27-file DS manifest are listed below. The
remaining 24 entries, file modes and original image preconditions are preserved.

| Library | Bytes | SHA-256 |
| --- | ---: | --- |
| `vendor/lib64/egl/libEGL_mesa.so` | 328184 | `6390727db5a8272309c6d55f1df30231ae16d50aec1b0c6b77d0302bf806da97` |
| `vendor/lib64/hw/vulkan.lvp.so` | 11861480 | `391e519473e14f2778e147ab3e1a1da0360c83f5663e249b24e939268a9afb97` |
| `vendor/lib64/libgallium_dri.so` | 15469712 | `d71b5c7d7ec4dac7eafd233fe8b08a76c45b7b4c38495513a7d77d907a96325b` |

The canonical [candidate manifest](pkg/candidate.json) has ID
`0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2`
and file SHA-256
`072829c9ffa10ef96f6db026ec3aa8b3b26d604f06f6dbd7217b915d3b3d01ef`.
The [standalone installer](../../../install.sh) and the
[panel bootstrap](../../panel-bootstrap/README.md) select this build for new
instances. The [entry script](defaults/entry.sh) includes the DS parent,
three BSDIFF40 deltas, the pinned manifest and the Ubuntu 24.04 adapter.
It verifies the DS sources and the reconstructed Android libraries before
publishing the default. An existing instance with its own graphics receipt
keeps its selection.

## Check or change the default

Run the following from the repository root on a supported ARM64 host.
The first command verifies the package in temporary storage. The second
reports the selected generation on an installed DS or YUV host.

```sh
sudo bash install.sh --check
sudo bash install.sh --status-yuv-default
```

On an existing verified DS host, use `--stage-yuv-default` followed by
`--select-yuv-default` and check for `default=yuv`, `phase=complete` and
the patch ID above. Staging verifies a pre-existing import or reconstructs
it from DS. Selection uses the parent install and instance locks. If a
stopped instance has no graphics directory, inspect it before explicitly
adding `--include-stopped-inheritors` to a selection or rollback. This
changes which default it inherits without starting it or editing its files.

Keep the registry and instance selections unchanged during recovery.
Use `--recover-yuv-default` for an interrupted YUV transition and recheck
the status. For a sustained rollback, first pause creation and restore the
previous panel hook. Otherwise the next panel job will select YUV again.
Then use `--rollback-yuv-default` to return the host default to DS before
any earlier-generation rollback. Changing a host default cannot undo a
device migration.

To reproduce the checked-in entry offline, run
`python3 -IB addons/rootfs-graphics/mesa-yuv/defaults/build.py NEW_FILE`
from the repository root and compare the result with `defaults/entry.sh`.

## Reconstruct the prebuilt libraries

Use Python 3.11 or newer with its standard `bz2` module. This route needs
no compiler or network access. Set `DS_PREBUILT` to a detached copy of
the original DS libraries, either together in a flat directory or at the
three paths above under one root. Set `OUT` to a new directory outside the
input tree. Its parent must already exist.

```sh
export DS_PREBUILT
python3 -IB pkg/test_prebuilt.py
python3 -IB pkg/prebuilt.py --ds "$DS_PREBUILT" --out "$OUT"
```

The decoder verifies the original libraries, [deltas](pkg/deltas) and
candidate manifest before reconstruction. It checks all three results
against the hashes above before creating the flat output directory and
reads the files back afterward. Existing output directories are refused,
including empty ones. Use only a successful run. If a write is interrupted,
keep the partial directory out of staging and retry with a new destination.
Reconstruction supplies three files for review. The verified DS import
still provides the other 24 files. Preserve the [DS notices](notices/)
and corresponding source archives whenever redistributing these artifacts.

## Reproduce the build

Start with a fresh extraction of `xenoid-cpu-pair-ds-sources.tar.xz` from
the `rootfs-graphics-cpu-vulkan-ds` release. Its SHA-256 is
`0e2e61136403d0c13c32b80a7d59c17f050dad11a927a8a0405e71d925b3f20d`.
Follow its `BUILD.md` through step 3. Verify `SHA256SUMS`, unpack pristine
Mesa 25.2.8 (`097842f3e49d996868b38688db87b006f7d4541e93ce86d2f341d8b3e7be7c93`)
as `mesa/`, copy `overlay/.` over it and remove the obsolete source listed
in `REMOVED.txt` from that scratch tree. The overlay already contains patches
0001 through 0009. Keep the upstream notices and the DS archive's
`base-notices/` and `review/MESA-NOTICE.md` with redistributed builds.

The reference build used these inputs.

- Android NDK 27.2.12479018, AArch64 API 33, Clang 18.0.3 and the NDK's
  `llvm-strip`. Set `NDK_BIN` to the NDK LLVM toolchain's host `bin` directory.
- LLVM 20.1.6 headers, matching Android generated headers, `lib/Target/Target.cpp`
  and Android `libLLVM.so` with SHA-256
  `e81d1575f65dea213cead7d6ff11df57881da87aa23ef9b2a6c7a9869855cc9e`.
  Prepare the DS LLVM fallback and libdrm 2.4.123 under `mesa/subprojects/`.
- Native glslangValidator 16.6.0, Meson 1.8.3, Ninja 1.12.1, pkgconf 3.0.10,
  Bison 2.3, Flex 2.6.4, Python 3.14.2, Mako 1.3.10, packaging 25.0 and
  PyYAML 6.0.2. The host checks also need a 64-bit C11 compiler and `patch`.

Export `TASK_ROOT` and `TASK_MESON` as described in the DS build guide.
Set `DS` to the absolute path of the prepared DS directory and
`MANAGER_ROOT` to the full manager source checkout. Start in this directory.

```sh
set -eu
SRC="$PWD"
export DS_BASE="$DS/candidate.json"
export DS_LIBS="$DS/yuv-libs"
BUILD="$DS/android"
(cd "$DS/mesa" && patch -p1 -F 0 < "$SRC/0010-android-yuv-import.patch")
python3 -IB check_import.py "$DS/mesa"
(cd "$DS" && bash build-android.sh)
mkdir "$DS_LIBS"
cp "$BUILD/src/gallium/targets/dri/libgallium_dri.so" "$DS_LIBS/"
cp "$BUILD/src/gallium/targets/lavapipe/vulkan.lvp.so" "$DS_LIBS/"
"$NDK_BIN/llvm-strip" --strip-unneeded "$BUILD/src/egl/libEGL_mesa.so" \
  -o "$DS_LIBS/libEGL_mesa.so"
python3 -IB pkg/build.py --base "$DS_BASE" --libs "$DS_LIBS" --out "$DS/yuv-review"
python3 -IB pkg/build.py --base "$DS_BASE" --libs "$DS_LIBS" --verify pkg/candidate.json
python3 -IB pkg/test_build.py
python3 -IB cold/test_migration.py
python3 -IB legacy/test_chain.py
```

Only EGL is stripped. The builder checks the original DS ID and digest, all
three ARM64 ELF headers, byte lengths and hashes, and the canonical result.
A different build requires separate review and qualification. The Python
transaction tests use the published native reader and simulated filesystems.
The legacy test starts with a synthetic handoff and exercises the v2, DS and
YUV transactions in both directions.

## Native probes

```sh
CC="$NDK_BIN/aarch64-linux-android33-clang"
"$CC" -std=c11 -O2 -Wall -Werror -I"$DS/mesa/include/android_stub" \
  layout.c -ldl -landroid -o "$DS/layout"
"$CC" -std=c11 -O2 -Wall -Werror yuv.c -L"$BUILD/src/egl" \
  -L"$BUILD/src/mapi/es2api" -lEGL_mesa -lGLESv2_mesa -ldl -landroid -o "$DS/yuv"
"$CC" -std=c11 -O2 -Wall -Werror -DXENOID_QA_INSTALLED yuv.c -L"$BUILD/src/egl" \
  -L"$BUILD/src/mapi/es2api" -lEGL_mesa -lGLESv2_mesa -ldl -landroid -o "$DS/yuv-installed"
"$CC" -std=c11 -O2 -Wall -Werror vk-smoke.c -ldl -o "$DS/vk-smoke"
```

Use an isolated Android QA environment with the matched DS runtime libraries.
`layout.c` reports allocation geometry. Run `yuv` in the staging directory
containing the candidate EGL and Gallium libraries. After a controlled cold
installation, `yuv-installed` requires both mappings under `/vendor/lib64/`.
The compile-time flag changes only the mapping check. Both probes render into
a 64 × 32 pbuffer. Verify the file hashes independently in each environment.
`vk-smoke.c` loads the staged `./vulkan.lvp.so` directly and checks CPU device
creation and a graphics queue. It does not certify the Android Vulkan loader.

## Qualification and rollback

Staging and a cold trial on a spare host completed without launching an app.
The synthetic color test checked 1,024 frames and 2,097,152 output pixels
across YUV_420_888 and YV12 at 320 × 192 and 642 × 362. Each RGB channel
had to be within three levels of the reference and alpha had to equal 255.
The installed trial checked the vendor library mapping separately. A cold
rollback to DS was confirmed. Subsequent cold migrations on both legacy and standard
DS installations also passed installed-library readback and manifest checks.
These tests cover synthetic buffer imports and recovery. Long-running app
playback with a working network still needs separate validation.

`cold/migration.py` accepts a nonlegacy DS receipt. `legacy/migration.py`
requires an independently pinned checkpoint for the initial handoff, v2 and DS
archives. Its pinned `ds.py` and `previous.py` readers must remain byte-exact.
The maintenance caller must retain verified imports, manifests, prior operation
directories and an independent backup. Hold the host, instance, SDK and QA
locks, block automatic starts, stop the instance and verify detachment. Use
a private Linux mount namespace and a fresh operation directory on the same
filesystem as the metadata. Verify all 27 files, the receipt and input ownership
before a controlled boot. After interruption, keep the device stopped and
resume or restore the same transaction. Host default selection cannot roll
back a recorded device.
