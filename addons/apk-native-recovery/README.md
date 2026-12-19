# Native APK recovery

This add-on replaces the APK recovery installation path with the project's
existing native installer. It runs after the
[installation mode add-on](../apk-install-mode/README.md). The panel checkbox
**فقط نصب اصلی، بدون بازیابی** keeps its existing behavior. Leave it unchecked
to enable the recovery described here.

Each deployment verifies the uploaded manifest and hash, then removes the
installed app with the same incoming Android package ID through the native
uninstaller. This deletes that app's data and permissions. It confirms absence
before submitting a fresh native installation. Applications with a matching
display name and a different package ID are unaffected. This behavior applies
with either recovery checkbox setting.

All installation writes go through the same `xenoid-fleet ... app install`
operation used by normal deployment. The add-on does not change its installer
flags, APK contents or device loops. It does not create Google Play entitlements.
There is no direct PackageManager installation fallback. The probe refuses to
remove system packages or proceed with an active or unknown installation session.

When preparation reports pending native retirement, recovery rechecks that
operation after bounded waits. Unfinished Android maintenance remains deferred.
It never edits or acknowledges a maintenance journal.

A native installer timeout may arrive while Android is still committing the
installation. Recovery checks the artifact manifest and captures a read-only
baseline before calling the native installer. After removal it confirms absence.
It then polls for the new APK and checks its SHA-256 on the same runtime. A copy
that existed before the request cannot confirm the new installation. Native
operations use a 180-second SSH deadline. With recovery enabled, structured
native timeouts and that exact transport deadline receive bounded readback.

An uncertain native timeout is never replayed automatically. A changed device,
unknown state, unreadable initial baseline or unconfirmed result remains an error
for that device. A successful native exit is followed by installed-file checks.

## Deploy

The installer supports the reviewed central controller release with the APK
installation mode add-on already applied. It verifies the current jobs source,
native replacement helper and previous routing modules. It saves the original
jobs source and publishes content-addressed modules before switching it. This
version supports upgrading the pinned first native-recovery deployment. It keeps
the original manifest and saves each new manifest under its SHA-256.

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
