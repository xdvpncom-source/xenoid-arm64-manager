# Controller graphics addon update

This bundle preserves registered graphics helpers and the optional Manager SDK
compatibility patch when the panel reconnects. It also retains the read-only
historical-finalization handling needed after a verified cold boot maintenance
transition. The controller's global SDK file remains the original release file.
No device, identity, receipt, ACK or database value is written by these installers.

Keep the extracted directory together in a root-owned location without group or
other write permission. Check the exact package metadata and SHA256SUMS first.

```sh
python3 install-controller-addon.py --check
python3 install-controller-addon.py --apply --restart-controller
```

The wrapper installs the two pinned layers in order. It accepts only the original
release controller or the exact previously qualified graphics layers. Each layer
keeps its own durable original backup and verifies zero queued/running jobs and
zero new/sending script runs before and after stopping the service. An interrupted
command can be repeated. If the second layer fails, the first layer remains a
valid controller installation and its backup is retained.

Install this controller update before the worker graphics addon. Worker hosts
without an SDK registration keep the original SDK behavior. Registered worker
SDK updates survive later normal panel connections.

Per-device graphics rollback is the normal recovery path. Keep the SDK and
controller compatibility layers installed while any device still uses the
graphics patch; their default behavior also supports devices with graphics
disabled.

To reverse the controller layers too, first roll back graphics on its devices
and keep workers and new-device creation paused. Then roll back each worker's
registered SDK compatibility layer using its retained original SDK backup, and
reverse these controller layers while the panel is quiescent:

```sh
python3 sdk/install-controller-sdk-overlay.py --rollback --restart-controller
python3 maintenance/install-maintenance-tail.py --rollback --restart-controller
```

Each rollback restores the exact source that preceded that layer. Keep the
default operation archives; custom archive arguments must match those used at
installation. Per-device graphics rollback is separate and uses the existing
rootfs checkpoint and data-preserving cold restart. Reverting the controller
alone does not revert device graphics.

Keep new-device creation paused until the compatible addon is installed again:
the retained host graphics descriptor otherwise enables the graphics patch for
new instance UUIDs.
