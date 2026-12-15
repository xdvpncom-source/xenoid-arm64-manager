# Panel preflight for CPU Vulkan DS

The standalone controller reader and the panel's device creation hook have
different jobs. The v4 reader validates the host source and SDK package.
This update changes the two places where a supported panel prepares a host
before installing or creating an instance. An earlier hook ran the historical
113-file installer against an already upgraded source tree.

The new hook verifies the 128-file source manifest and its journal, including
the Git base and any tracked edits outside the package. It also checks the
paired SDK registration, both panel helpers, and the published DS installer's
status before and after the host checks. A partial upgrade, stale boot record
or different default stops creation. For a busy DS lock the hook retries
only the status check, with up to 21 seconds of backoff. Continued contention
stops the job. Hosts with stopped allocations can reuse an already active
DS default only when both status reads confirm zero changes, the number of
inherited selections stays constant and the registry bytes match. The hook
never opts stopped instances into a transition. For an empty base without
a previous installation it delegates to the pinned DS installer with
`--install-only`. That initial host setup requires the published release assets.
An existing DS host can use the packaged inputs offline.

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
   boot, the data volume, the 27 installed files, GLES and Vulkan readback,
   Xenoid input, and the boot helper. Do not select an occupied ID.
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
