# Panel preflight for Mesa YUV

The panel checks the host before installation and device creation. It verifies
the 128-file source manifest, the native journal, the Git revision and tracked
edits outside the package. It also checks SDK registration, the panel helpers
and the active graphics default. The [Mesa YUV entry](../rootfs-graphics/mesa-yuv/defaults/entry.sh)
includes Ubuntu 24.04 support. The bundle retains the previous Noble adapter
for historical DS verification.

| Host state | Preparation |
| --- | --- |
| Empty, with no DS installation | Verify the empty registry and instance directories, run `--install-only`, require both DS and YUV receipts, and check YUV twice. Initial setup needs the published release assets. |
| DS installed, no YUV journal | Check `--status-ds-default`, the boot records, helpers and registry. With zero stopped inheritors, run `--stage-yuv-default` followed by `--select-yuv-default`. Require an unchanged YUV status on readback. |
| YUV journal present | Use `--status-yuv-default` before and after helper checks. The hook requires a complete generation, matching registry bytes and a stable count of inherited selections. |

The host helper's read-only check can report a verified DS default without
changing it. The creation hook requires the YUV manifest. An interrupted
transition, unconfirmed boot, missing parent receipt on a populated host,
or unresolved status stops creation. Resolve the cause before trying again.
A pending v4 reader plan requires its matching completion receipt.
Busy status reads and confirmed lock conflicts before staging or selection
allow up to 22 attempts each, with at most 42 seconds of backoff per step.
The hook stops on an ambiguous write result or a changed selection.
The hook never invokes recovery or opts stopped devices into a transition.

The hook maintains the model RAM report and boot-health timer. The model
report reads configured capacity. It leaves Android APIs and container memory
limits alone. The boot helper archives the preceding version during a supported
upgrade. The hook never selects an existing instance for migration, schedules
a script, or drives the touchscreen. Normal device creation, including the
panel's existing Chrome setting, stays with the original panel.

## Building and staging

Run `python3 -IB addons/panel-bootstrap/build.py NEW_DIRECTORY` in a trusted
manager checkout. The build reads the exact host installer and helper files
from that checkout and checks their digests. Save both output digests and
transfer the two generated files to a new root-owned directory on the
controller. Verify both digests before execution. Retain the directory
for checking or restoring this deployment.

The installer supports the exact public panel source hashes in `install.py`.
It requires an idle controller and restarts only the controller service when
switching code. Use a maintenance window, preserve pending work and confirm
the selected server has sufficient storage and memory. From the staged
directory run `python3 -IB install.py check --host HOST_ID --sha256 PANEL_SHA256`,
substituting the canary host number and the builder's digest for panel.py.
The check reports the recognized source version and controller availability.
It does not check live Android state.

Use the same arguments with the following actions, in order.

1. `canary` selects the new hook only on the chosen host. The old hook remains
   in place for all other hosts. A prior canary on that host can be upgraded
   by providing its verified module digest with `--previous-canary`.
2. Run an ordinary creation job with an unused ID on that host. Verify Android
   boot, the data volume, the 27-file YUV receipt and the EGL, Vulkan and
   Gallium hashes against the [candidate](../rootfs-graphics/mesa-yuv/pkg/candidate.json).
   Check GLES and Vulkan readback, Xenoid input and the boot helper.
3. `all` changes the default hook for subsequent panel jobs, after canary
   verification. This alone does not run host jobs or migrate any devices.

## Restoring

Use `restore` with the same staged files, host and package digest to restore
the original jobs module. The content-addressed modules, old package and
source history stay on disk. A failed controller restart triggers automatic
restoration of the previous jobs module. Existing devices and host selections
remain unchanged by restoring the controller. To return a previously upgraded
boot helper to its archived version, use the [host recovery procedure](../boot-health/README.md)
with the matching installer. Retain the source history and the host cache.
