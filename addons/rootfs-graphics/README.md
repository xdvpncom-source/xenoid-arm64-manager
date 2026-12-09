# Rootfs graphics addon v2

Release `rootfs-graphics-addon-v2`, base `v0.1.54`,
`--latest=false`. Publication metadata SHA:
`889943ef503983b922eaa97e2ff88674fd056d9c1e7c14db314f31ba3921f34a`.

The release keeps the existing base image, data binding and Xenoid touch input,
and applies the graphics payload through the existing creation hook. It has113
managed native source files,115 runtime source files and25 payload targets.
The libcutils forwarder enforces real memfd grow/shrink size seals while
retaining the original library's other exports.

Chrome BrowserLeaks completed on the two ordinary QA Chrome instances. Actual
page labels include `! Google Inc. (ARM)` and
`! ANGLE (ARM, Mali-G78, OpenGL ES 3.2)`; the direct WebGL1 and WebGL2 queries
reported the same vendor/renderer without the page's literal `! ` prefix.
The actual HTTP user agent contains `Android 10`; it is not normalized into a
different identity. No JavaScript renderer override or graphics flag was used.
CPU/software execution remains disclosed. These strings do not certify GPU
hardware acceleration, a physical Pixel6a, Google or Widevine.

The explicit CPU Full52 QA profile changes only dual-instance's timeout from
1200 to1800 seconds, retaining the52 gate commands/predicates and fresh5400-second
Full deadline. Each original own Doctor remains separate with900 seconds. The
original default1200 attempt failed and remains failed. CPU results require the
actual policy and runner SHA sidecar; see CPU-QA.md.

Two separate CPU Full52 runs and each run's immediate own Doctor passed.
The later graphics, native9, GLES/Vulkan/WebView and Chrome measurements
passed on those two canaries after both pairs. Original fleet evidence covers
22 source hosts, 68 forward devices plus the two separate canaries, normal
inventory of 70 devices, 630 native probes, 70 readiness checks and the
unchanged final Native13 admission for all 70 devices. Ordinary SDK readback
observes service restoration or
acknowledged finite completion on 62 selected targets and preserves eight
excluded inactive targets. Workflow-health counts remain separate; business
workflow success is not claimed. Full/Doctor qualification of the two
canaries does not imply Full/Doctor qualification of all 70 devices.

See INSTALL.md for the exact check/install command and manual source/rootfs
recovery; see CONTROLLER-INSTALL.md for fresh base versus existing-overlay
migration. Retain all original backups and receipts. The live cold rollback
rehearsal was waived by the user and was not performed; no rollback PASS is
synthesized. No whole-userdata equality is claimed.

The final public runtime files contain only artifact hashes, aggregate counts,
measured API labels and scope limitations. IPs, container/device/native IDs,
HMAC/claim values, run IDs, private paths and raw Doctor logs remain private.

Check the exact downloaded addon before installation. The completed runtime
documents define the measured scope; this command validates the package
and does not authorize rollout.

```sh
sha256sum --check SHA256SUMS
sudo -H python3 install-addon.py \
  --release-metadata publication-files.json \
  --release-metadata-sha256 889943ef503983b922eaa97e2ff88674fd056d9c1e7c14db314f31ba3921f34a \
  --source-archive xenoid-rootfs-graphics-source.tar.gz \
  --payload-archive xenoid-rootfs-graphics-payload.tar.gz \
  --sdk-archive xenoid-manager-sdk-compat.tar.gz \
  --check
```

Keep `qa-tools/graphics_abi.py` beside the installer at that relative path.
The installer pins this offline checker and rejects incompatible gralloc exports
and Mesa lookup names before host checks, source publication or service actions.
A package check does not execute Android libraries or qualify GPU behavior.
The source bundle, SDK archive and published graphics payload remain unchanged.

The public installer source has SHA256
`259dd4922b85d11d7cabf920c95c748dc6fc25b9a29e5eb46598bdd6e9f35f89` and 38 passing
local regression tests. The recorded fleet operations used the original
installer SHA256 `691455dab9a7223898f00a0b440fdf61e149d31e22c8a7d2bc605d3e8140c113`.
Those runtime results do not claim that the public installer successor
was executed on the fleet; native, SDK and payload bytes are unchanged.
