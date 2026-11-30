# Rootfs graphics addon

Addon release tag: `rootfs-graphics-addon-v1`. This is a separate addon release and must be published with `--latest=false`, preserving the original v0.1.54 installer release.

The host must already run Xenoid Fleet v0.1.54. Existing hosts should use this addon directly. For a fresh host, run the original pinned v0.1.54 installer with `--install-only` first.

If a Fleet panel deploys the Manager helpers, extract the separate pinned `xenoid-rootfs-graphics-controller.tar.gz` and follow the [controller update](CONTROLLER-INSTALL.md) once before updating its worker hosts. Keep the extracted directory together. It preserves registered graphics helpers and the optional SDK compatibility patch when the panel reconnects, and recognizes independently verified historical finalizations after an approved cold boot maintenance transition. It never creates a ledger transition or completes unfinished work. The controller's global SDK stays at the base release. A CLI-only installation without that panel deployment owner does not need this controller step.

Download `install-addon.py`, `publication-files.json`, the source/payload archives, `xenoid-manager-sdk-compat.tar.gz`, and `SHA256SUMS` from this exact addon release. Download the other assets too if checking the complete checksum list. The metadata pin for this package is:

`b4f67379b329a51c9dce36d09d9091419ad91718a981173fc609ddecfff47d5c`

```sh
sha256sum --check SHA256SUMS
sudo -H python3 install-addon.py \
  --release-metadata publication-files.json \
  --release-metadata-sha256 b4f67379b329a51c9dce36d09d9091419ad91718a981173fc609ddecfff47d5c \
  --source-archive xenoid-rootfs-graphics-source.tar.gz \
  --payload-archive xenoid-rootfs-graphics-payload.tar.gz \
  --sdk-archive xenoid-manager-sdk-compat.tar.gz \
  --check
```

Remove `--check` from the same command to install. It validates all three archives and waits for an existing worker to reach a proved safe boundary; unfinished or mismatched transactions cause a refusal before any service is stopped. It then pauses source-reading services, verifies the native installation, registers both graphics helpers, and installs the separately backed-up SDK compatibility layer before restoring previously active workers and timers. The SDK change preserves ordinary-user execution through the existing Docker wrapper. One-shot diagnostics resume through their normal timer schedule. Existing device images and data are unchanged by this installation step. Device activation uses normal Fleet startup after a rollback checkpoint.

New instances receive the patch during their existing creation/startup flow. For an existing controller-tracked SDK run, cold activation also requires the audited pause, owned-CID/ledger/baseline handoff and same-run resume sequence. The standalone cold-start examples cover untracked devices; the host installer itself performs no Android lifecycle or ownership migration.

Read [English instructions](README.en.md), [راهنمای فارسی](README.fa.md), and [installation recovery notes](INSTALL.md) for activation and per-device rollback. The original base installer is not the addon update path.

Recorded graphics checks use the explicitly pinned source and payload evidence. Ordinary Doctor completed on 2 qualification instances. Full Doctor evidence: not claimed. Complete Pixel 6a equivalence is unverified. Fleet deployment verified: true.

The optional [CPU Doctor command](cpu-doctor.py), kept beside `diagnostic_cold_profile_budget.py`, gives only the cold-profile observation up to 30 seconds within the original 300-second live deadline, retaining all 41 acceptance checks. It calls the original ordinary Doctor and preserves its report and exit status inside an explicitly identified diagnostic envelope. It does not change the installed base Doctor's 10-second per-call limit or install any source. Download both files from this release, verify their checksums, then run:

```sh
sudo -H python3 cpu-doctor.py --project-root /path/to/xenoid --instance phone-1
```

Use the actual native project directory and instance name. The utility refuses a different source version and performs no Android start, repair or configuration change. See the English or Persian instructions for the distinction.

The separate [SDK qualification](manager-sdk-compat-validation.json) records actual GLES/native-fence and Vulkan calls through the installed Manager Broker at UID 2000, with the saved runtime and workflow preserved.

The Chrome 158 comparison used an existing libcutils compatibility prerequisite equally in the isolated original and patched environments. That prerequisite is separate from this 23-file graphics payload and was not applied to production by the graphics test.
