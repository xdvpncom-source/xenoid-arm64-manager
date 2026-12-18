# Android readiness on manual Start

Install this controller add-on to prepare the Android runtime when an operator
uses the shared script **Run again** button for all devices or for one target.
Refresh the scripts page after installation. The page labels the new action
and sends `restart_android: true` only for these explicit requests. Automatic
inventory discovery, script saves, recovery jobs, and subsequent iterations
keep their existing scheduling rules.

## What happens on a click

1. The controller queues a replacement behind any active prior run. Consecutive
   clicks during preparation share the same intent. A SQLite record ties each
   preparation to one run. The controller admits up to 12 concurrent tasks
   across hosts and one Android reboot per host.
2. On eligible targets the native runtime restarts Android userspace with the
   existing container and data. A changed system server epoch, boot completion
   and PackageManager availability are required. No host reboot, regeneration,
   permission writes, identity reset or APK installation is performed.
3. For a saved script containing the VPN preflight and ACTIVATE_VPN checks, the
   panel verifies the assigned package and opens its launcher once after boot.
   The controller checks Android authorization **after** launch. The operator
   can use the live view to request a connection in the app and decide whether
   to grant Android consent. The controller polls every 12 seconds without
   tapping, accepting or dismissing prompts. A visible protected system prompt
   pauses preparation. Each device has 30 minutes from initial admission.
4. Only ready devices proceed to the existing script. Stop cancels future
   steps. An operation already sent to Android may finish. An interrupted or
   unconfirmed restart or launch fails without resending that operation.

The assignment detail in the Scripts view displays progress and any required
operator action. An unresolved native maintenance journal, changed binding or
APK, unsupported runtime, or failed boot keeps that target out of the script.
A reboot does not grant Android VPN consent. Resolve any system prompts on the
device. Do not start production ad traffic as part of a QA run.

## Installation

Use a reviewed, root-owned checkout on the supported central controller with
the existing Python 3.11 environment, `aapt`, and the Android fleet helpers.
The installer checks the exact controller and UI digests. It needs no queued
or running jobs and no unfinished script runs to switch versions.

```sh
cd addons/start-readiness
sha256sum --check SHA256SUMS
python=/opt/xenoid-fleet-panel/current/venv/bin/python
sudo "$python" -IB "$PWD/deploy.py" check
sudo "$python" -IB "$PWD/deploy.py" apply
sudo "$python" -IB "$PWD/deploy.py" check
```

A successful apply returns `current: true` and `healthy: true`. The control
service restarts once on change. Original panel files are saved in the private
`.start-readiness-history` directory. Restore them before an underlying panel
upgrade with `sudo "$python" -IB "$PWD/deploy.py" rollback` from the same
directory. Rollback preserves historical readiness records.

## Offline verification

From the repository root run

```sh
python3 -B -m unittest discover -s tests -p 'test_start_readiness*.py' -v
```

Tests use synthetic services, simulated Android responses and disposable
SQLite databases. They never reboot an Android runtime.
