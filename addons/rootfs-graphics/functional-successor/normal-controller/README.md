# Controller installation and recovery

The v4 controller reader recognizes the new host source package and retains
the previous registry entries. Run the controller update on an existing
panel before updating managed hosts. The upstream panel bootstrap remains
a prerequisite.

Use `bash install.sh --controller --check` for inspection. Run
`bash install.sh --controller` to apply the selected update.
`bash install-controller.sh` uses the same pinned entry. These commands do
not install a host image, replace the SDK worker or create a device.

## Supported installations

* On a recognized public base, the installer applies the original maintenance
  and SDK stages before updating the registry. A running service is stopped
  once and restarted after the source changes. An inactive service stays
  inactive and reports `controllerReady=false`. Check readiness after startup.
* An existing two-stage installation requires both historical backup
  directories. Supply them with `--public-tail-archive` and
  `--public-sdk-archive`. The installer verifies those records and updates
  only the registry stage. Rollback returns to the two-stage version.
* If this installer already owns the update, it verifies the source,
  backups and completed operation records before reuse.
* A compatible running controller installed independently can be reused
  read-only. The installer checks the loaded source, Python cache, process,
  control status and SDK helper files. The result reports
  `independentOwner=true` and `ownedRollbackAvailable=false`. Rollback stays
  with the original installer.

Resolve active jobs, pending operations or conflicting source records
before retrying an update. A matching source digest alone cannot establish
ownership of a previous installation.

## Backups and recovery

Keep the original source, SQLite backup and stage journals together.
If you chose `--archive PATH`, use the same directory on subsequent runs.
`--controller --rollback` reverses only source stages recorded by this
installer. `--controller --recover-owned` handles a known partial operation
after the previous owner exits. Recovery checks database contents and
leaves the live database in place.

## Release verification

Use the [paired release builder](../README.md#verification-and-release)
to reproduce both entries. The standalone `build_release.py` generates
held controller assets for inspection. The controller descriptor binds
the loaded reader to the paired host release through a whole-file evidence
digest. The original reports stay private.

The offline builder reads `v4-inputs.json.gz` so updates under `qa/` cannot
change the historical v4 release. Its contents are the 18 UTF-8 files listed
in `../reader_check.py` from commit `0ba6773b45c354aabd31327af826f3673a5c0206`,
encoded by filename with `json.dumps(files, sort_keys=True, separators=(",", ":"))`.
The SHA-256 of that uncompressed JSON must match the published `sdkInputSha256`.
The snapshot stays out of the installation archives. The running controller
check still reads the actual helper files on disk.
