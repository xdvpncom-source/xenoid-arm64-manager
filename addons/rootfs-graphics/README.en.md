This addon installs the tested CPU graphics payload into each device’s stopped rootfs through the existing Xenoid startup path. It retains the configured Docker image and records the graphics payload separately. Device data and native Xenoid input stay under their current owners.

In the isolated Chrome 158 test, both WebGL versions reported the unmasked vendor `Google Inc. (ARM)` and renderer `ANGLE (ARM, Mali-G78, OpenGL ES 3.2)`. The usual masked values remained `WebKit` and `WebKit WebGL`. Rendering runs on the CPU with Mesa llvmpipe/Lavapipe. These measured labels do not establish complete Pixel 6a capability, extension, limit or performance equivalence. The Chrome comparison used the separate compatibility prerequisite described below; it was not a Chrome test on every production device.

The source package contains the installer, rollback helper, pinned source manifest, Manager graphics adapter and the Manager memory-guard update. The payload package contains 23 graphics files, including the Bluejay allocator loaded by applications. Keep the sources and license package with any redistribution of the payload.

The memory-guard update checks an existing guard through a read-only mount. This keeps the original rootfs bytes intact during a cold rollback. It preserves the existing replacement behavior when the stock guard is still present.

The host must already run Xenoid Fleet v0.1.54. On a fresh host, use its existing pinned installer with `--install-only` first. The commands below do not create a Docker image.

If the Fleet panel deploys the Manager helpers, extract `xenoid-rootfs-graphics-controller.tar.gz` and follow `CONTROLLER-INSTALL.md` on that controller first. Keep the extracted directory together. It preserves the registered graphics helpers and SDK compatibility patch, and recognizes already finalized historical requests after separately verified cold boot maintenance. It does not update ledger records or finish pending workflows. The controller global SDK remains at the base release. A CLI-only host without that deployment owner does not need the controller step.

1. Download the release files, verify their SHA-256 sums, then check the installed source and complete payload. Replace the metadata placeholder with the SHA-256 advertised by the release.

   ```sh
   sha256sum --check SHA256SUMS
   sudo -H python3 install-addon.py \
     --release-metadata publication-files.json \
     --release-metadata-sha256 METADATA_SHA256_FROM_RELEASE \
     --source-archive xenoid-rootfs-graphics-source.tar.gz \
     --payload-archive xenoid-rootfs-graphics-payload.tar.gz \
     --sdk-archive xenoid-manager-sdk-compat.tar.gz \
     --check
   ```

2. Run the same command without `--check` to install the source and immutable payload. The addon first waits for a proved safe worker boundary; unfinished or mismatched transactions cause a refusal before stopping services. It then pauses source-reading services, verifies installation, registers the two Manager helpers, installs the separately backed-up SDK compatibility patch, and restores the previously active workers and timers. One-shot diagnostics resume through their normal timer schedule. It does not run Android lifecycle commands. If installation fails after pausing services, retry the same pinned command to recover. Read `INSTALL.md` before operating on a production host.

For an existing controller-tracked SDK run, complete the audited pause, owned-CID/ledger/baseline handoff and same-run resume sequence around cold activation. The standalone cold-start examples below cover untracked devices. The host installer installs source and payload without migrating Android runtime ownership.

3. New devices use the existing Fleet or panel creation commands. For an existing device, extract the source archive to obtain its rollback helper, record a checkpoint, then use normal startup. Replace device `1` consistently for another instance. For multiple devices, use the existing panel queue or activate one device at a time on each host. Different hosts may proceed independently.

   ```sh
   mkdir addon
   tar -xzf xenoid-rootfs-graphics-source.tar.gz -C addon
   sudo -H python3 addon/rollback-instance.py \
     --upstream /opt/xenoid-fleet/upstream --instance phone-1 --checkpoint
   sudo -H xenoid-fleet run 1 -- up --skip-build
   sudo -H xenoid-fleet graphics status 1
   sudo -H xenoid-fleet run 1 -- doctor --require-runtime
   ```

4. Restore that device when needed with the rollback helper.

   ```sh
   sudo -H python3 addon/rollback-instance.py \
     --upstream /opt/xenoid-fleet/upstream --instance phone-1
   ```

Rollback restores the original rootfs inode and leaves the patch disabled for that device. The host descriptor remains available for other devices and future device creation. Use the addon installer for repeated installation; the original base installer is not the addon update path.

Only when reapplying the patch after a rollback, explicitly re-enable that device before normal startup. Installing the addon again preserves its disabled marker. New devices with new instance UUIDs enable the patch automatically and do not need this step. For `phone-1`, keep the rollback helper extracted in step 3 and run:

```sh
sudo -H python3 addon/rollback-instance.py \
  --upstream /opt/xenoid-fleet/upstream --instance phone-1 --checkpoint
sudo -H python3 -B - <<'PY'
import json
import os
import sys
from pathlib import Path

root = Path("/opt/xenoid-fleet/upstream")
os.chdir(root)
sys.path.insert(0, str(root / "src"))
from xenoid.backend import RuntimeManager
from xenoid.config import resolve_instance
from xenoid.graphics_patch import enable

context, config, lease = resolve_instance(
    "phone-1", project_root=root, migrate_legacy=False
)
manager = RuntimeManager(context, config, lease)
with manager.instance_operation_lock():
    result = enable(root, context.state_root / "graphics-patch")
if result.get("enabled") is not True:
    raise SystemExit("Graphics payload is not installed")
print(json.dumps(result))
PY
sudo -H xenoid-fleet run 1 -- up --skip-build
sudo -H xenoid-fleet graphics status 1
sudo -H xenoid-fleet run 1 -- doctor --require-runtime
```

Replace both `phone-1` and the Fleet device number `1` consistently for another device. The Python command verifies the payload and updates the per-device choice under the existing instance lock; normal startup then applies the patch.

See `same-image-graphics-validation.json` for the measured scope and its exact source and payload hashes. A complete ordinary Doctor report and a passed `--full` Doctor are recorded separately. Complete Pixel 6a equivalence is not claimed.

The base Doctor limits each cold-profile observation to 10 seconds. On a measured CPU-only runtime, reading the complete matching profile required more time. The separately identified fleet diagnostic policy allows only that observation up to 30 seconds, within the original 300-second live deadline and with all 41 acceptance checks retained. It leaves the installed base Doctor unchanged. The timing policy is retained in a separate qualification record; native Doctor JSON keeps its original schema.

To reproduce that timing policy, download the optional `cpu-doctor.py` and `diagnostic_cold_profile_budget.py` from this addon release, keep them in the same directory, and verify their entries in `SHA256SUMS`. Then run:

```sh
sudo -H python3 cpu-doctor.py --project-root /path/to/xenoid --instance phone-1
```

Replace the project directory and instance with your existing installation. This separate command calls the original ordinary Doctor with `--require-runtime`; it starts or repairs nothing and installs no files. It refuses source versions outside the exact qualified pins. The output has schema `dev.xenoid.cpu-doctor/v1`: `doctor` contains the original report, while `diagnosticPolicy` records the timing, source hashes and original report hash. The original Doctor exit status and failed checks are preserved. This command does not run `--full` or change the default CLI.

The Chrome 158 comparison uses an existing libcutils compatibility prerequisite equally in the isolated original and patched environments. That prerequisite is separate from the 23-file graphics payload and was not applied to production by this graphics test.
