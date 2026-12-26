# Consistent APK installer attribution

This update keeps installation and recovery on the native `app install` path with `com.android.vending` as the installer. Both normal completion and late completion require the selected package, exact APK bytes, size and installer to match.

The official controller resolves the package from the uploaded APK before submission. It submits through the original native command. If the command loses its response, it observes Android for a bounded interval. Recovery succeeds only after two matching, idle observations prove a new installation identity. An unchanged copy from before the command cannot prove completion. It does not repair metadata with `pm set-installer`. A second native attempt is permitted only after the previous session has been identified and released.

The older direct PackageManager recovery also supplies `-i com.android.vending` during installation. Its successful readback, including an already-installed result, checks the same package's installer. The native recovery probe checks installer attribution on every installation confirmation.

## Stalled sessions

The controller distinguishes live sessions from history. It can recover one session only when its original installer is `com.android.vending`, its user and installer UID are zero, it is a single non-staged install, and the regular APK in its exact staging directory matches the selected SHA-256 and size. The session must be at least five minutes old, and its identity and staged file must remain stable across two observations.

It asks Android to abandon that specific session once. If Android still holds the abandoned staging directory, the controller can restart only that device once through the official `stop`/`up` lifecycle. This is permitted only when that device has no unfinished script. Instance and resource identities are checked after restart. Readiness also requires a changed container or Android init-process start time, completed boot and released installation sessions. Lost or incomplete lifecycle command replies are resolved using this live state. App data is retained. The next install uses the same native command and installer package.

There are at most two native installation attempts and one device restart in an operation, with a fifteen-minute overall recovery deadline. Recent sessions are allowed to finish. Unrelated or ambiguous sessions are preserved. Bad APKs, signature incompatibility, exhausted storage and unavailable hosts remain explicit failures, so no implementation can promise success under every condition.

## Build and deploy

The builder accepts source snapshots from the reviewed official controller release and the v1 or v2 installer-consistency predecessors. Put that snapshot's `jobs.py` and `upstream_panel.py` in a directory. The builder verifies their SHA-256 values before producing the bundle. To check, reapply or roll back an already-updated controller, reuse its existing generated bundle instead of rebuilding from its patched source.

```sh
python3 -B addons/apk-installer-consistency/build.py /path/to/controller-source /path/to/bundle
```

Copy the complete generated bundle to a private directory on the controller. Run its deployment tool as root after active controller jobs finish.

```sh
python3 -IB /path/to/bundle/deploy.py check
python3 -IB /path/to/bundle/deploy.py apply
python3 -IB /path/to/bundle/deploy.py check
```

The deployment saves the previous controller files, updates only the two routing files and new versioned Python modules, and restarts the controller service. Android containers and installed app data are preserved. Future updates to the controller can replace this add-on and should be checked before applying it again.

Restore the saved controller code with the same bundle.

```sh
python3 -IB /path/to/bundle/deploy.py rollback
```

## Verification

```sh
python3 -B -m unittest discover -s tests -p 'test_apk*.py'
python3 -B -m unittest discover -s tests -p 'test_native_app_installer.py'
```

The tests cover exact installer matching, native command selection, late completion, changed runtimes, malformed receipts, unchanged old APKs and preservation of the one-command behavior after timeouts.
