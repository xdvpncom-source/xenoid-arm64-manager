# CPU Vulkan v2 host default

The normal installer selects CPU Vulkan v2 after verifying the complete CPU-pair v1 default. It changes exactly one library, `vendor/lib64/hw/vulkan.lvp.so`. The two generations share the same 26 other file contents, including Xenoid input and the multitouch contract. The original host installation, base descriptor, per-instance records, data volumes, SDK services and running containers stay in place.

## Public installer

The repository root `install.sh` authenticates `entry.sh` by SHA-256. A standalone root script uses the identical [published entry](https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-cpu-vulkan-v2/xenoid-cpu-vulkan-v2-install.sh). The controller and v0.1.54 base dispatch are unchanged. Run from the repository root on the original supported Linux ARM64 host.

- `sudo -H bash install.sh --check` verifies the original source and graphics packages and the reconstructed CPU v2 ABI in temporary storage. It never creates a device.
- `sudo -H bash install.sh --install-only` selects v2 without creating a device. The normal invocation runs the original capacity and create steps only after successful selection. Repeating the install on v2 verifies the active receipt and leaves its pointer in place.
- `sudo -H bash install.sh --status-vulkan-default` checks the existing host using only the embedded release payload. The other small host-only options are `--stage-vulkan-default`, `--select-vulkan-default`, `--recover-vulkan-default` and `--rollback-vulkan-default`. They work without redownloading the original archives. The full install and package check still need the same v1, v3 and v4 assets as [CPU-pair v1](../cpu-pair/README.md). Set `XENOID_SUCCESSOR_ASSETS` to a directory of authenticated local assets for offline use.
- Explicit rollback goes one generation at a time. Use `--rollback-vulkan-default` first. Only use `--rollback-cpu-default` to also restore the generation before CPU v1. The installer archives the closed v2 handback receipt before this second transition. `--recover-cpu-default`, `--recover-owned` and `--rollback-successor` retain their original scope.
- For an interrupted source update, restore its existing reader plan with `--recover-owned` when needed. Use `--recover-vulkan-default` only for an interrupted v2 pointer or handback. An ordinary retry never resumes an unverified transition or creates devices after an incomplete selection.

## Public source and reproducibility

The GPU-independent Vulkan change is distributed as a Linux BSDIFF40 patch against the pinned Android ARM64 software driver. The [v2 source and licenses archive](https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-cpu-vulkan-v2/xenoid-cpu-pair-v2-sources.tar.xz) has SHA-256 `00d419f7d657650780b2b4940aaed97e47dd557ffe724f2b0db2cab75e9fa4b4`. Its build instructions and notices supplement the [original CPU release and licenses](../cpu-pair/BUILD.md). Retain both source sets and notices when redistributing.

From this directory, reproduce the public installer and root entry with the previous published CPU v1 root, original delta and v2 source archive. The builder checks their digests, including the previous root and every embedded dependency. Generated files contain no host data.

```sh
python3 -I -B public_release.py --previous /path/to/cpu-v1/install.sh \
  --delta /path/to/lvp-v1-layout.bsdiff --sources /path/to/xenoid-cpu-pair-v2-sources.tar.xz \
  --output /path/to/new-release
```

The generated `xenoid-cpu-vulkan-v2-install.sh` is the repository's `entry.sh`. Publish it alongside the source archive under tag `rootfs-graphics-cpu-vulkan-v2`. No new base image is required.

## Standalone host package

Supply the pinned parent tools archive and the 149902-byte BSDIFF40 delta from the same qualified release. The output must be a new directory.

```sh
python3 -I -B build_release.py --tools /path/to/xenoid-functional-successor-tools.tar.gz \
  --delta /path/to/lvp-v1-layout.bsdiff --out /path/to/host-payload
```

The small payload includes the unchanged CPU-pair v1 script, the original preservation and reader helpers, the delta, the installer and their checksums. Authenticate the checksums against the release before execution. Use a private, root-owned directory, one executable installer and four read-only inputs. No network, source download or build environment is needed at runtime.

## Procedure

Run as root, from the verified release directory. Each invocation returns JSON. An unsuccessful invocation exits nonzero. No operation stops services or evicts active locks.

```sh
sha256sum --check SHA256SUMS
/usr/bin/python3 -I -B install.py --check
/usr/bin/python3 -I -B install.py --stage
/usr/bin/python3 -I -B install.py --status
```

Check verifies the v1 source payload and owner, native reader and ABI, all hashes, ARM64 exports and linkage, capacity, and current instance selections. Stage publishes the 27-file v2 import and versioned manifest without selecting them. It requires about 95 MiB plus 32 MiB of free space. Retrying stage after interruption verifies each completed file and resumes from the remaining files. A separate live functional test is required before promotion.

```sh
/usr/bin/python3 -I -B install.py --select-default
/usr/bin/python3 -I -B install.py --status
```

Existing instance receipts and disabled markers take precedence. When `stoppedInheritors` is nonzero, inspect the stopped allocations before using `--include-stopped-inheritors` with selection, rollback or recovery. These allocations lack a selection and will inherit the host default on their next start. Unrecorded running instances, pending operations, unavailable official input, an unexpected owner or changed physical references block the transition.

## Handback and interrupted operations

```sh
/usr/bin/python3 -I -B install.py --rollback
/usr/bin/python3 -I -B install.py --status
```

Rollback is scoped to the default. Keep both immutable imports available to any instance that recorded one of them. The v2 journal and content-addressed backups live under `/opt/xenoid-fleet/functional-cpu-vulkan-v2`. Selection leaves the v1 owner untouched. At handback, the restored v1 pointer has a new physical identity. The installer archives the original v1 receipt, renews only its `after` reference and verifies the unchanged v1 installer reports an idempotent success. Always return the default to v1 before using older generation rollback tools.

A status of `prepared` or `returning` requires `--recover` to finish the recorded direction. The installer checks the original instance evidence, prepared file identity and current selection before recovery. Never replace a pointer manually or edit a receipt. A detected physical or scope change requires investigation.

## Tests

Run `python3 -I -B -m unittest discover -s tests -p "test_cpu_vulkan_v2*.py"` from the repository root. Set `XENOID_TEST_PARENTS` to the older release assets directory, `XENOID_TEST_CPU` to the CPU-pair assets directory and `XENOID_TEST_VK_DELTA` to the delta file to include the native-reader integration tests. They use local temporary fixtures and simulate the Docker and systemd boundary.
