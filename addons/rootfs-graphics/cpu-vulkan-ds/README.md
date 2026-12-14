# CPU Vulkan depth and stencil installer

This host default updates one ARM64 software driver in the existing 27-file graphics manifest. The three Mesa patches cover host transfers, host image-to-image copies and queued copies of packed depth and stencil aspects. The existing base, controller, Xenoid input files and individual device receipts remain unchanged. The renderer remains software-based.

## Host operations

The normal installer verifies and stages the earlier CPU pair and Vulkan v2 before selecting this default for future instances. The original host installation lock, instance locks and create flow are retained. Devices with a recorded graphics selection or a disabled marker retain it. Selection does not migrate a device. A stopped instance with a verified committed lease, matching allocation and no graphics record inherits the host default. Status counts these instances. Any change to that selection requires `--include-stopped-inheritors` alongside an explicit default operation or `--install-only`. A normal create invocation cannot opt in.

An opt-in changes the effective selection on the next start of each inherited instance. It leaves the lease, allocation, graphics records and running state untouched. The transition records a count and digest of the inherited allocations. Recovery requires the same selections and physical allocation references. Rollback revalidates the current eligible leases and requires the same explicit opt-in. A busy lock reports the category without a host path and prevents switching. Retry only after the owner has finished.

- The package check `--check` verifies the original dependencies, both deltas and native ABI in temporary storage. The existing v1, v3 and v4 package inputs are required. The previous `XENOID_SUCCESSOR_ASSETS` local asset option is retained.
- The explicit host operations are `--status-ds-default`, `--stage-ds-default` and `--select-ds-default`. Each uses the embedded inputs. They require a verified v2 predecessor.
- The `--recover-ds-default` operation resumes a recorded DS transition. The `--rollback-ds-default` operation restores v2 and verifies that the v2 installer recognizes the returned default before releasing ownership. The historical receipts remain archived.
- The older Vulkan and CPU rollback operations apply only after the DS transition has been returned and closed. Host default rollback does not restore device data.

## Reproducing the three release assets

The release tag is `rootfs-graphics-cpu-vulkan-ds`. Its three files are `xenoid-cpu-vulkan-ds-install.sh`, `xenoid-cpu-pair-ds-sources.tar.xz` and `SHA256SUMS`. The source archive includes the complete modified Mesa overlay, build inputs, three incremental review patches, driver digests, runtime manifest and licence notices. The software renderer's original upstream dependencies are still required for compilation. See `BUILD.md` in that archive.

Use the exact published v2 source archive, v2 installer asset and v2 root script. The pinned v2 root is also retained in `tests/fixtures/cpu-vulkan-v2-install.sh`. From this directory, the following command writes only a new local directory.

```sh
python3 -I -B release.py \
  --sources /path/to/xenoid-cpu-pair-v2-sources.tar.xz \
  --previous /path/to/v2/install.sh \
  --entry /path/to/xenoid-cpu-vulkan-v2-install.sh \
  --output /path/to/new-output
```

The builder verifies the v2 input digests, applies the three patches to four source files in memory, verifies the final source and manifest hashes, regenerates the source archive and reproduces the checked-in entry. The entry embeds the exact driver delta. Archive reproducibility is separate from recompilation of the Android binary or testing on a live device. Packaging does not authorize publication.
