## CPU Vulkan depth and stencil changes

The previous CPU Vulkan v2 source archive is
`xenoid-cpu-pair-v2-sources.tar.xz` with SHA-256
`00d419f7d657650780b2b4940aaed97e47dd557ffe724f2b0db2cab75e9fa4b4`.
It contains the first six source changes. The new `overlay/` already
includes the three subsequent patches for host memory transfers,
host image-to-image copies and queued copies of depth and stencil
aspects. The Android installer replaces only the software Vulkan driver.

To audit the changes independently, verify the previous CPU Vulkan v2
archive and extract its overlay to a fresh directory. Compare the four
original source digests with `review/driver.json`. From the root of
that previous overlay, apply each patch in `review/` in numeric order
with `patch -p1 -F 0`. Verify all four resulting digests and compare
the overlay byte-for-byte with this archive. Skip that step when building
directly from this archive. Keep the existing component licenses under
`base-notices/` and the additional `review/MESA-NOTICE.md`.

The changes cover separate depth and stencil aspects of packed
single-sample images. They make no claim of hardware acceleration,
additional advertised features or full Vulkan conformance.
