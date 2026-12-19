# Native APK recovery

This add-on replaces the APK recovery installation path with the project's
existing native installer. It runs after the
[installation mode add-on](../apk-install-mode/README.md). The panel checkbox
**فقط نصب اصلی، بدون بازیابی** keeps its existing behavior. Leave it unchecked
to enable the recovery described here.

All installation writes go through the same `xenoid-fleet ... app install`
operation used by normal deployment. The add-on does not change its arguments,
installer metadata, APK contents or device loops. It does not create Google Play
entitlements. There is no direct PackageManager installation fallback.

When preparation reports pending native retirement, recovery rechecks that
operation after bounded waits. Unfinished Android maintenance remains deferred.
It never edits or acknowledges a maintenance journal.

A native installer timeout may arrive while Android is still committing the
installation. Recovery checks the artifact manifest and captures a read-only
baseline before calling the native installer. On a structured timeout, it polls
the installed APK. An exact SHA-256 plus a new APK path or an absent-to-present
transition on the same runtime confirms a late completion. An unchanged copy
already present before the request cannot confirm the new installation.

An uncertain native timeout is never replayed automatically. A changed device,
unknown state or unconfirmed result remains an error for that device. A normal
native success does not depend on the optional baseline being readable.

## Deploy

The installer supports the reviewed central controller release with the APK
installation mode add-on already applied. It verifies the current jobs source,
native replacement helper and previous routing modules. It saves the original
jobs source and publishes content-addressed modules before switching it.

Use a root-owned staged checkout containing both add-ons. Wait for active
controller jobs to finish. Deployment restarts only the central control service.
Android loop workers continue running and tracking resumes on startup.

```sh
cd addons/apk-native-recovery
sha256sum --check SHA256SUMS
python=/opt/xenoid-fleet-panel/current/venv/bin/python
sudo "$python" -IB "$PWD/deploy.py" check
sudo "$python" -IB "$PWD/deploy.py" apply
sudo "$python" -IB "$PWD/deploy.py" check
```

Check is read-only. Reapplying is idempotent. Restore the earlier behavior with
the rollback action before changing the underlying controller release.

```sh
sudo "$python" -IB "$PWD/deploy.py" rollback
```

## Tests

Tests use local fixtures and mocked native operations without Android or SSH.

```sh
python3 -B -m unittest discover -s tests -p 'test_apk_native_recovery*.py' -v
```
