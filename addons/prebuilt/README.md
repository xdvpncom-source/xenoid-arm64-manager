# Prebuilt Android targets for panel installs

This controller add-on handles first installation on a new Ubuntu 24.04 ARM64
server. Use **Install** in the existing panel and select one device for a first
boot check. Use the default graphics setting. The same cache check runs before
direct creation on an empty, already prepared host. The standalone shell
installer and previously allocated hosts keep their existing behavior.

The controller keeps one verified copy of the
[component release](https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/tag/android13-arm64-prebuilt-6d9219477df9).
It sends prebuilt cargo-ndk before the v0.1.54 host installer, then prepares the
128-file source and CPU Vulkan DS default. On systemd 255 the panel checks the
complete unit-file list to handle an absent worker template. It verifies
timer triggers on both sides of the service PID checks.

After graphics setup, managed installation and device creation verify that
`xenoid-qa-resources.timer` is loaded, enabled and active. If the panel reports
`xenoid_qa_resources_timer_not_ready`, check for an interrupted host update
before resuming maintenance. The check leaves the timer state unchanged.

Before the first health inventory, the panel initializes a missing registry
with the upstream empty schema under the registry lock. It refuses to do so
when it finds orphaned instances. It also creates the private runtime image
cache and lock directories before the initial read-only image observation.
A host can recommend more than 100 devices. The controller accepts a smaller
explicit request and limits automatic allocation to 100 on the original release.
The [proxy capacity add-on](../proxy-capacity/README.md) extends automatic
allocation to 124 on its verified source family and requires the prebuilt
creation path for subsequent devices on those hosts.

A cold import selects 26 targets with 35 output files. A warm import checks
the actual objects and input digests before skipping transmission. A host
with allocations, pending registry changes or an existing signing identity
cannot be overwritten by this import. The two microG directory names used by
the profile and image generator are staged using the upstream verifier. No
Google binaries are in this release.

The panel passes `--skip-build` on the first managed creation after a valid
cache receipt. A source change, unsupported compiler or missing artifact must
stop the job. Inspect the reported target and prepare a compatible release
before retrying. Do not delete the registry, force an upgrade or relabel a
build with an unmatched tool digest. Selecting additional devices on an
existing installation retains its original lifecycle and signing policy.

## Scope of reuse

This release covers the complete Android artifact catalog for the pinned
builder. It also supplies the cargo-ndk 4.1.2 executable. Hosts still need
the SDK, Docker, the base image and pinned third-party downloads. Docker
assembles a runtime image for the selected configuration. The upstream
kernel-dependent host components have their own lifecycle outside these
26 targets. A cache receipt does not establish a successful boot.

The tested host image is Ubuntu 24.04.5 ARM64 on the 6.8.0-155-generic
kernel. Tool fingerprints can change with host package updates. Check a
fresh install before expanding to additional servers. If a failure happens
after the first slot was allocated, review its status directly. Running
Install again counts that slot as present, even if Android never booted.

The release contains 29 records and 37 unique objects. Two toolchain
variants are present for each of daemon, keymint and proxySandbox. Only a
matching set is selected. Two earlier daemon APKs had valid v3 signatures
from different certificates. They cannot be exchanged on an existing
installation. For this release the Noble build's manifest, resources,
DEX and signed file list matched the selected original. Both supported
records use the same verified APK. No private signing keys are distributed.

| Check | SHA-256 |
| --- | --- |
| Daemon APK, dev.xenoid.daemon 0.9.3 (903) | `7d7f7f48828a02ec8d93311b1409e61f6d0e2c0742cda8ec6985933ea3adf029` |
| Signing certificate | `2e84ba31e6b6b3ce43680c6444ba9423574fd77c0bd9ede5a2b94b50189ebf46` |
| Unencrypted component archive | `6d9219477df9a15d4ed0560a82a47b3719f9a794ac76b34b6121d4496e78fdf5` |
| Ubuntu 24.04 test manifest | `3f820869b09e8df0dedd3d0fc482c332af6a0793db53beaeaad46c4e9f19fbb6` |

## Controller installation and recovery

Use the current controller integration from the repository's main branch
with the matching component archive and an existing supported controller.
The asset tag identifies the immutable binaries. The main branch includes
subsequent first-boot and capacity fixes. Run the following on the controller as root. The controller's
Python environment must include `cryptography`. The AES-GCM release key
must be restored separately into a private, root-owned file. Keep an
encrypted operator backup of the key. It is never sent to workers.
Generating a replacement key cannot open an existing package.

```bash
set -eu
d=/opt/xenoid-fleet-panel/prebuilt-6d9219477df9
py=/opt/xenoid-fleet-panel/current/venv/bin/python
install -d -o root -g xenoid-fleet-control -m 2750 "$d"
install -o root -g xenoid-fleet-control -m 0640 addons/prebuilt/*.py "$d/"
bundle=$(mktemp -d)
"$py" -IB addons/panel-bootstrap/build.py "$bundle/mesa"
echo "60901ac832637874e909adba8ad7d7d0cea70139e07ba194fc9cb2ca6a68158b  $bundle/mesa/panel.py" | sha256sum --check
install -o root -g xenoid-fleet-control -m 0640 "$bundle/mesa/panel.py" "$d/graphics-yuv.py"
"$py" -IB "$d/release.py" fetch "$d" --key "$d/release/key"
pin=$(sha256sum addons/prebuilt/panel.py | cut -d' ' -f1)
"$py" -IB "$d/deploy.py" check --sha256 "$pin"
"$py" -IB "$d/deploy.py" enable --sha256 "$pin"
```

Keep the previous `graphics.py` for rollback. The new `graphics-yuv.py` is the panel module emitted by
`addons/panel-bootstrap/build.py`. Installation requires an idle controller.
Only the control service is restarted. The exact previous jobs module is
saved privately. To restore it, run the following in the same shell.

```bash
"$py" -IB "$d/deploy.py" restore --sha256 "$pin"
```

To audit an existing host, run the verified worker from the same sudo
environment as Fleet. Set `worker` to the absolute path of the transferred
`seed.py`. The audit checks the existing records without installing files.

```bash
cd /opt/xenoid-fleet/upstream
source ../toolchain/env.sh
export XENOID_PROJECT="$PWD"
/usr/bin/python3 -IB "$worker" audit
```

On an installed server, check the device separately with
`sudo -H xenoid-fleet run 1 -- adb shell getprop sys.boot_completed` and
`sudo -H xenoid-fleet run 1 -- doctor --require-runtime`. A successful
boot reports `1`. Review the runtime checks before increasing the count.
