# Experimental Vulkan patches for Mesa 25.2.8

These two source patches are available for review. The v4 installer does
not load them. A full driver build and live Android tests are still pending.

## Patch order

1. [ASTC decode mode](0001-astc-decode-mode.patch) adds per-view FP16 and
   UNORM8 decoding before texture filtering. The sampler and block caches
   distinguish the two modes. sRGB keeps its existing behavior. The optional
   shared-exponent mode remains disabled.
2. [Subpass merge feedback](0002-subpass-merge-feedback.patch) reports the
   count, index and merge status for each successful render pass. The current
   implementation starts a separate rendering instance for each subpass.
   The feedback reflects that behavior and explicit merge restrictions.

Both patches edit `lvp_device.c`. They target the project's prepared Mesa
source tree. The [v2 source archive](https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v2/xenoid-rootfs-graphics-sources-licenses.tar.gz)
and [v3 source supplement](https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v3/xenoid-fresh27-sources-licenses.tar.gz)
provide the base. See `BUILD.md` in the supplement for source preparation.
Keep the original Mesa license notices with the source.

## Verification

The 11 input files matched the published source digests. Applying the
patches in order reproduced all 12 files of the combined candidate.
Reversing them in reverse order restored all 11 original files.

Seven changed compilation units passed compilation with warnings treated
as errors. Static analysis of `vk_render_pass.c` reported the same six
warnings before and after the changes. The new feedback helper had none.

The ASTC patch changes internal Gallivm structures. Rebuild the GLES and
Lavapipe drivers together before testing. Live verification still needs
to cover simultaneous views at different precisions, texture updates,
filtered sampling, subpass feedback and pixel readback on Android.
