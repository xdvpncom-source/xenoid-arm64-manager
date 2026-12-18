# APK install recovery

The panel handles installation once per selected device. This add-on extends the
central controller's APK transfer step. It covers both existing devices and new
devices managed by that controller. The standalone host installer and loop
sources stay unchanged. There is no timer, retry daemon or permanent agent on
the Android hosts.

## Behavior

- Ordinary installations and retirement of an existing different package still
  use the panel's native path.
- If the previous APK was removed, the controller can use a temporary file and
  Android PackageManager for the fresh install. This avoids launching the
  asynchronous helper first. Android rejects unexpected replacement with `-R`.
- On `superseded_apk_regeneration_pending`, the device helper requires a terminal
  worker belonging to the expected container, an inactive service and a stable
  v3 journal in `storage_identity_committed` or `verified`. The native instance
  lock covers checks, staging, installation and readback. A journal less than
  four minutes old is checked again after five seconds. The helper never edits,
  acknowledges or completes a regeneration. An in-place `-r` update on this
  path requires matching package names and the exact previous SHA-256. Android
  still checks the signature and version.
- On a structured `rootd_command_timeout` for the staged file, the controller
  checks the installed base APK first. An exact match completes the job without
  another install. Otherwise it waits for late completion and refuses to write
  while an install session is active. It can issue one fresh install when the
  package is absent. A lost reply triggers readback only.

Recovery requires shared startup off, no unfinished run on the device, a
running single-user Android container, and an unchanged inventory and binding.
The controller checks manifests with `/usr/bin/aapt`. The helper checks file
hashes, uses a unique temporary path and verifies the installed package before
the panel records the new binding. Unknown state, an unrelated prior package
still present, incompatible updates, or changing ownership leave the target
unconfirmed. The job reports the failure and continues with the remaining
devices. No package is uninstalled and no permission is granted by this add-on.

## Deploy or restore

Use a root-owned checkout of a reviewed commit on the central controller.
Check that the panel is idle. The add-on supports the exact `jobs.py` and
`apk_replacement.py` hashes in [deploy.py](deploy.py) and the existing
`xenoid-fleet-control.service` layout. It uses Python 3.11 in the controller
virtual environment and requires `aapt` on the controller. The managed hosts
must already have their native Xenoid environment, systemd and Docker.

```sh
cd addons/apk-recovery
sha256sum --check SHA256SUMS
python=/opt/xenoid-fleet-panel/current/venv/bin/python
sudo "$python" -IB "$PWD/deploy.py" check
sudo "$python" -IB "$PWD/deploy.py" apply
sudo "$python" -IB "$PWD/deploy.py" check
```

A successful apply returns `current: true` and `healthy: true`. Reapplying the
same version leaves the service running. The installer stores the original
source under the controller release's private `.apk-recovery-history` directory,
loads a content-addressed module, and switches only the controller job handler.
A switch stops and starts the control service while idle. An unsuccessful
health check triggers restoration when safe. Keep the staging files for
rollback and restore the baseline before changing underlying controller layers.

```sh
sudo "$python" -IB "$PWD/deploy.py" rollback
```

The check command reports the installed state. It never schedules a deployment.
Older failed jobs retain their historical results. Look at the latest device
bindings and per-device success records when checking a later repair.

## Offline tests

From the repository root run

```sh
python3 -B -m unittest discover -s tests -p 'test_apk_recovery*.py' -v
```

Use a dedicated QA device to test an actual fresh installation. Verify the
selected APK's SHA-256 against its installed base APK, then exercise the
read-only verification path. An identical APK should yield `already_installed`.
