# Mesa CPU default for new Xenoid instances

The host extension uses the v4 source installer, unchanged v3 packages and the
original Xenoid input service. The new archive contains two Android ARM64
libraries. The installer reconstructs and checks the full 27-file package with
the installed native reader. It changes only the two graphics library sizes and
hashes in the new manifest. Mesa llvmpipe and Lavapipe render on the CPU.

The installer keeps the original v4 controller entry and the canonical
25-file descriptor. Existing instances keep their recorded graphics
selection. An active journal or an unknown default prevents the change.
Instances without recorded selections block the change by default. A separate migration and
rollback procedure is required to upgrade an existing device.

## Host commands

Use the selected root installer on a supported Xenoid host.

- `bash install.sh --check` checks the pinned packages in temporary storage.
- `bash install.sh --install-only` selects the CPU default without creating
  any instances. A normal installation also runs the existing official
  capacity and creation step after verification.
- `bash install.sh --rollback-cpu-default` returns the future default to the
  previous 27-file selection. Devices created since activation keep their
  recorded choice. Both packages and their versioned manifests remain.
- `bash install.sh --recover-cpu-default` completes a recorded interrupted
  pointer transaction. Use it after the prior process has stopped.
  Confirm the current selection before deciding whether to roll back.
- `--recover-owned` and `--rollback-successor` retain the v4 source
  lifecycle. Restore the graphics default before restoring the v4 source.

When a stopped instance has never recorded a graphics selection, it
inherits the host default on its next graphics apply. To include those
instances explicitly, use `--install-only --include-stopped-inheritors`.
The installer checks the committed Xenoid allocation, stopped container,
operation lock and absence of a graphics directory. It verifies the
inherited selection before and after the change. No stopped instance is
started or written to. The result gives the count in `stoppedInheritors`.
Use the same flag with `--rollback-cpu-default` or `--recover-cpu-default`
while such instances remain. Once a device records its selection, changing
the default no longer changes its choice.

Use the new host entry for repeat runs. The previous installer checks the
physical pointer inode and timestamps. The new layer retains that original
receipt, saves its own operation history in
`/opt/xenoid-fleet/functional-cpu-pair` and checks the physical pointer it
actually published or restored. It refuses to adopt a replaced file even
when that file has matching bytes. The pointer change is atomic, uses the
original install and instance locks and leaves the previous payload intact.

For offline operation, set `XENOID_SUCCESSOR_ASSETS` to a directory with
the v4 descriptor and tools, its five pinned v3 archives, and the CPU
release files. This is a package location. All digest checks still apply.

## Validation

Set `XENOID_TEST_PARENTS` to a local directory with
`functional-successor-release.json`, `xenoid-functional-successor-tools.tar.gz`
and all five v3 archives. Set `XENOID_TEST_CPU` to the directory containing
`xenoid-cpu-libraries.tar.xz`. From the manager root, run

```sh
python3 -B tests/test_cpu_pair_installer.py -v
python3 -O -B tests/test_cpu_pair_installer.py -v
```

The tests exercise the real payloads, loader and ABI checks, native default
selection, existing receipts, interrupted publication and rollback. On
unprivileged test hosts only the file ownership of fixture files is modeled.
The tests never start an Android device. The device migration's live checks
and the host installer's checks have separate scopes.

## Packaging and sources

The immutable v3 and v4 assets remain under their existing release tags.
Build a held package in a new directory with

```sh
python3 -B build_release.py --assets ASSETS --v4-entry ORIGINAL_V4_INSTALL_SH --output NEW_DIRECTORY
```

The builder requires the two pinned archives from this release. A held
descriptor permits checks only and produces no replacement root entry.
For activation provide the verified canary receipt, complete fleet summary
and verbose local test log with `--canary`, `--fleet` and `--tests`.
The release retains digests only. Never publish per-host reports.

Keep the [CPU sources and notices](BUILD.md) and the original source sets
available together with the binary release.

- [v2 source and licenses](https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v2/xenoid-rootfs-graphics-sources-licenses.tar.gz)
- [v3 source supplement](https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v3/xenoid-fresh27-sources-licenses.tar.gz)
- [CPU source supplement](https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-cpu-pair-v1/xenoid-cpu-pair-sources.tar.xz)
