# Recovering an externally restarted Xenoid instance

The panel's regular Start operation uses Xenoid `up`. A maintenance tool can
start Docker directly and leave a different start time on the same container.
Android may finish booting before Xenoid has accepted that run. Use the normal
panel Start action to bring up a stopped device. For planned maintenance, finish
with the official Xenoid startup flow and check readiness before releasing the
device.

This optional **host** add-on catches a missed startup after the fact. Install
it on each managed host where that behavior is wanted. It does not modify the
controller, the original Fleet launcher, the pinned Android image, the graphics
package, the worker, or the Xenoid input service. The standalone host installer
does not enable the timer automatically.

## Install from a trusted checkout

Use a supported ARM64 Linux host with systemd, Python 3.10 or later and the
qualified [CPU pair v1](../rootfs-graphics/cpu-pair/README.md),
[CPU Vulkan v2](../rootfs-graphics/cpu-vulkan-v2/README.md) or
[CPU Vulkan DS](../rootfs-graphics/cpu-vulkan-ds/README.md). Each device
must have its own matching 27-file receipt. A host default alone does
not qualify a device for recovery. Keep the checkout
for rollback. The program checks
the installed Fleet, backend and convergence code against the tested revisions.
It refuses a different revision. It expects the managed panel locks and the
original data and graphics receipts.

```bash
cd addons/boot-health
sudo -H /usr/bin/python3 -I -B install.py --check
sudo -H /usr/bin/python3 -I -B boot_health.py --check
sudo -H /usr/bin/python3 -I -B install.py --install
sudo -H /usr/bin/python3 -I -B install.py --status
```

The installer check validates the files and unit ownership. The second command
compares Docker starts with the stored Xenoid records. A stale record produces
a nonzero exit. This inventory also reports an incomplete attempt for the
same start as `needs-review`. Use Doctor for a full runtime assessment. The
installer refuses unmanaged files and starts only the timer. The
first scheduled check is about three minutes later.

## Replace an earlier boot helper

The installer owns the exact helper version it deployed. Keep trusted copies
of both revisions, including each revision's `install.py`, `boot_health.py`
and `boot_health.sha256`. Use a coordinated maintenance window and wait for
the current worker to become idle. Keep a backup of the private state.
Set `OLD` and `NEW` to the respective absolute `addons/boot-health` directories.
Check the result of every step before continuing.

```bash
sudo -H /usr/bin/python3 -I -B "$OLD/install.py" --status
sudo -H /usr/bin/python3 -I -B "$OLD/install.py" --rollback
sudo -H /usr/bin/python3 -I -B "$NEW/install.py" --check
sudo -H /usr/bin/python3 -I -B "$NEW/install.py" --install
sudo -H /usr/bin/python3 -I -B "$NEW/install.py" --status
sudo -H /usr/bin/python3 -I -B /opt/xenoid-boot-health/boot_health.py --check
```

Confirm the timer is active. The last command checks boot records only.
For a failed installation, use the new installer's `--status` to confirm
whether it owns an installation. If present, use the new installer's
`--rollback` before reinstalling the previous helper. Confirm that the
previous helper accepts the graphics selection of every affected device.
For example, a helper limited to v1 and v2 cannot recover DS devices.
Use the old installer's `--install` and `--status` to verify return.
If ownership checks fail, investigate the discrepancy before making changes.
The timer replacement leaves the device graphics selection and private
attempt records in place.

## How recovery works

* A running, owned container must have a previous record for the same container
  and a different start time. Stopped, untracked and replaced containers are
  left alone. There is no operation on devices outside the registered list.
* The timer observes the same start twice at least a minute apart. It attempts
  at most one recovery per host per tick, with one attempt per observed start.
  Active SDK workers, held locks and pending operations defer the repair.
* With the panel and Fleet locks held, the helper checks Android boot, storage
  bindings, the existing graphics receipt and Xenoid input. Each repair
  snapshot rebuilds the exact 27-file manifest digest and checks the live
  Vulkan and DRI libraries against the approved pair for that release.
  Mixed versions and unknown selections block recovery. The Xenoid
  backend verifies the local management connection for this exact running
  instance. It restores a missing route using the existing lease and refuses
  a conflict. This happens before the preview and can leave the correct
  route in place if a later check declines the repair. It accepts a dry
  plan only for recovery on the selected image without building, recreating,
  reseeding or deploying components. Before invoking Xenoid, it resolves the
  live components using the same installed build tools as Fleet. Unknown
  artifacts, a storage migration, a pending hardware replacement, component
  drift outside the pending startup below or an unavailable Google
  services binding block recovery. A stale
  control-plane state can still require the normal protection reconciliation.
* Before applying the plan, it saves and reads back the slot's boot record,
  allocation, storage metadata, saved profile, graphics receipt and configuration
  in a private `/var/lib/xenoid-boot-health/<slot>.before.tar`. This replaces
  the prior archive for that slot. It contains private metadata. Protect it
  like the production configuration. It does not contain the Android data image.
* If the daemon is only listening and all four startup components are pending,
  the initial preview may request location convergence on an active profile.
  After backup, the helper calls the official `daemon ensure` command.
  A second preview and component check must confirm the pending state has
  cleared before `up` can run. Unknown or partially started states require
  investigation. A failure remains visible until an operator reviews it.
* The helper uses the Fleet upstream launcher to run `up --skip-build` on the
  selected instance. Xenoid owns the readiness record. The helper requires
  the original container, start time, image, data volume, data file and profile
  bindings to remain stable. It also checks Xenoid input, staged boot status,
  ADB and a second dry run that must select `reuse`.

For an attended recovery, specify a single numeric slot. This does not wait
for the timer's two observations. It runs the same preflight and acceptance
checks.

```bash
sudo -H /usr/bin/python3 -I -B /opt/xenoid-boot-health/boot_health.py --repair 1
sudo -H xenoid-fleet run 1 -- doctor --require-runtime
sudo journalctl -u xenoid-boot-health.service -n 20
```

A successful `current` result means the start marker already matches.
`recovered` includes the checks above. If you see `needs-review` or a failed
postcondition, inspect the Xenoid status, any pending operation and the live
Doctor report before further maintenance. An incomplete
attempt stays visible for this start even when Xenoid has updated the boot
record. Do not copy an old boot timestamp
over the current record. The repair never requests a stop or a recreation.
The normal Xenoid operation can briefly affect management connections.

## Disable and remove

Wait for the current operation to finish. Run the exact installer version
used for this host.

```bash
sudo -H /usr/bin/python3 -I -B install.py --rollback
sudo -H /usr/bin/python3 -I -B install.py --status
```

Rollback removes the owned timer, service and helper. It keeps private
backups and leaves completed Xenoid startups intact. It does not roll back
user data. Use the existing device backup and restore plan if a full
filesystem restore is required.
