# Install addon v2

This addon targets `rootfs-graphics-addon-v2` on base `v0.1.54`; `--latest=false`.
Read both completed runtime JSON documents for the measured qualification
scope before an operator authorizes a rollout. A package check does not
authorize deployment.

Verify all downloaded files and bind the actual publication metadata, not the
source package's release metadata:

Use the exact SHA-pinned check/install command in [README.md](README.md).

After the exact check passes and rollout is authorized, repeat the same command
without `--check`. Optional existing CLI locations are `--upstream` and
`--state-root`; consult `install-addon.py --help` for their actual defaults.
No force option is documented or required.

The host installer updates managed source/SDK and imports the graphics payload
for the existing future-creation hook. It does not cold-recreate existing
Android instances. Keep the current base image, six stable data-file fields,
Xenoid touch input and app data. Existing instances require the owned normal
stop/recreate/up workflow with their original data binding; do not delete data
or rebuild a base image to activate this addon.

The current package has 113 managed native source files, a 115-file runtime
source map and 25 rootfs payload targets. The two libcutils files implement
real grow/shrink size seals while retaining the original library behind the
forwarder. Identity/touch filters are not a substitute for these kernel facts.

Retain each complete 113-entry source journal. The canary host retains 113
regular preimages; the other 21 hosts retain 112 regular preimages and the
originally absent helper under their original nullable-backup contract.
Retain each original rootfs receipt, backup, source/package metadata and SDK
receipt. A transport timeout is unknown until original read recovery closes
the recorded actor; do not blindly repeat install or lifecycle operations.

Live cold rollback rehearsal was waived by the user and was not performed.
Manual recovery is retained: stop the exact owned target; undo its current25
receipt using the matching25 module and retained backup; restore the original
23 source package, graphics module, descriptor, transaction-test preimage,
payload/project pointers and SDK receipt; then use the pinned original23
module and its original receipt/backup to reapply23 before the original normal
up workflow. Loading the old23 module against the new25 descriptor is not a
complete restoration. Do not weaken receipt schemas or improvise missing
backup/pointer state. This is a manual recipe, not a recorded successful cold
rollback.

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
