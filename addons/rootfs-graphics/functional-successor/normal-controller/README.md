# Successor controller installer

The installer updates the controller reader on an existing public panel. The
new registry appends one verified source pair to the canary reader and keeps
previous entries. Both the public reconstruction and the update from the
canary produce the same loader bytes for the corresponding format.
The build reconstructs the approved loader from public inputs, including
the blank line after the registry. It verifies the complete source hash,
the registry hash and the 18 helper inputs used by the SDK. Neither the host
image nor SDK worker is part of this controller installation.

Use `python3 -B ../normal/build_release.py --output NEW_DIR` from this
directory to build both held entries. The standalone `build_release.py`
emits the held controller assets alone. For an offline check, place the
controller assets in a dedicated directory and set
`XENOID_SUCCESSOR_ASSETS` to its absolute path. Run
`bash install-controller.sh --check` from the generated directory on
the controller. A held release permits inspection only.

## Update paths

* A recognized public base passes through the original maintenance and SDK
  owners, then the successor registry owner. An active service is stopped
  once and restarted once. An inactive one stays inactive and reports
  `controllerReady=false`. A later start requires a fresh readiness check.
* An existing public two-stage installation needs both historical owner
  archives. The installer locks and verifies those receipts, checks the
  original stages and applies the successor registry owner. Its rollback
  returns to that two-stage installation.
* Reusing this installer's source requires the matching physical receipts,
  exact backups and closed owner processes. Another inode with identical
  bytes fails verification.
* A separately installed, already running target has a read-only route
  through its pre-existing shared lock. Both `--check` and normal reuse
  verify the protected SDK files, all helper inputs, process generation,
  Python cache, control status and stable observations. The result reports
  `independentOwner=true` and `ownedRollbackAvailable=false`. Recovery stays
  with that installation's original owner. Missing readiness, input drift,
  busy locks or a pending public operation block reuse.
* Unknown sources and earlier private formats require their own owner.
  The historical held public candidate cannot be adopted by this entry.

## Backups and recovery

For public updates the owner retains the original source, a consistent
SQLite backup, protection records and individual stage journals under
`/var/lib/xenoid-controller-normal-v4/<target digest>` by default. Preserve
that directory. An optional `--archive PATH` must select the same path for
subsequent operations. `--rollback` reverses the acknowledged source stages.
`--recover-owned` handles a closed partial operation with a known physical
source generation. The owner checks preserved database contents and never
replaces a live database with an old snapshot. Unknown publication windows
require reconciliation against the owner's physical receipts.

## Release binding

The paired builder accepts matching host and controller qualification
records only after independent verification. Its
`paired_descriptors(qualified_host_bytes, loaded_evidence_sha256)` helper
binds the controller descriptor to a loaded proof digest already present
in the host evidence. The builder validates pins. Release operators retain
the private observations and verify them before selection. No service state,
database, host address or raw evidence belongs in a public descriptor.
