# Vulkan on Mesa 25.2.8 with CPU rendering

The four patches record the driver changes in review order.

1. [ASTC decode mode](0001-astc-decode-mode.patch) adds per-view FP16 and
   UNORM8 decoding before texture filtering.
2. [Subpass merge feedback](0002-subpass-merge-feedback.patch) returns
   counts, indices and merge status. Each subpass uses its own rendering
   instance in the current software implementation.
3. [ASTC bounds](0003-astc-bounded-endpoint-reads.patch) limits endpoint
   reads to their encoded data.
4. [Shared exponent](0004-astc-shared-exponent-cpu.patch) adds CPU support
   for the RGB9E5 decode mode, including HDR fixtures.

Changes to internal Gallivm structures require rebuilding the GLES and
Lavapipe drivers together. The [CPU package](../../../addons/rootfs-graphics/cpu-pair/README.md)
contains those two libraries. Use the [source overlay](../../../addons/rootfs-graphics/cpu-pair/BUILD.md)
for the full tested source, including the software renderer configuration.
The four review patches target the prepared source and are already included
in the overlay.

The Android ARM64 canary passed 12 checks, including the public Vulkan
loader ASTC, shared-exponent and subpass tests. Its cold rollback restored
the previous receipt and root filesystem inode. Nine baseline graphics
checks passed after restoration. These results cover the tested paths.
They establish neither full Vulkan conformance nor physical GPU equivalence.


## Android video buffer imports

The [Android YUV source package](../../../addons/rootfs-graphics/mesa-yuv/README.md)
contains patch 0010 for the DS source overlay, the three library hashes,
regression tests and the cold migration code. The EGL producer interface,
Gallium plane bounds and Vulkan consumer are qualified together.
