# Restoring saved boot properties

After a cold boot, Android can start without the serial number or hostname
saved for that instance. Xenoid checks for missing properties during its
normal `up` operation, including when it reuses a running container. It
validates the saved profile and running instance, restores only absent
values under the instance lock and reads them back. A conflicting value
or a pending profile change blocks restoration. Matching values stay intact.

## Installation

The v4 host and [controller](normal-controller/README.md) entries share a
release. On a managed installation, verify or update the controller first.
The host installer checks the selected release metadata locally. It does
not contact the controller.

A new host runs the pinned v3 bootstrap with `--install-only` before the
source update. An existing supported host can upgrade directly. A verified
v4 installation reuses the current source. The installer verifies the
registered source before the usual capacity check and device creation.
Use `--install-only` to skip creation.

The five original v3 archives stay pinned. The update retains the Android
image, persistent data, official Xenoid touch input and SDK worker. The
existing `fresh27` graphics default applies to future instances. Existing
receipts, journals and disable markers keep their prior selection.

## Changes in the 128-file source package

Four Python runtime files change. `device_identity.py` validates and restores
saved values. `backend.py` invokes restoration during startup.
`live_observe.py` reports missing values and `convergence.py` requests a
fresh check when reusing an instance.

The fifth file, `scripts/google_services_smoke_contract.py`, updates only
the expected SHA-256 of `backend.py`. Google Services code is unchanged.

## Before updating or rolling back

Allow active SDK work to reach a verified safe point. If work stays busy,
the source is unsupported or an operation is pending, stop and resolve
the reported condition. Preserve the service settings and installation
receipts. The source change leaves originally inactive SDK units inactive.

Before writing, the installer saves the five previous files and both
registration pointers. Keep these records and the original v3
backup with the installation. Use
`--recover-owned` for a known interrupted operation after the previous
owner has exited. Use `--rollback-successor` to restore the previous host
source and registration from this installer's verified backups. Neither
option creates devices. Source rollback leaves Android data and the
future graphics selection intact.

An earlier [canary installation](../functional-successor-canary/README.md)
must complete its own restoration first. The installer verifies those
receipts before accepting the restored source. Unknown changes require
review before retrying.

## Verification and release

From the Manager root, run `python3 -B tests/test_functional_successor.py`
for local source, rollback and recovery tests. The installer option
`--check` verifies packages without applying them. Runtime checks require
a running instance.

From this directory, `python3 -B package.py` checks the saved changes
against the pinned source. `python3 -B build.py --source NATIVE_CHECKOUT`
checks a separate checkout. The helper is an update for an existing host.

Run `python3 -B normal/build_release.py --output NEW_DIR` to build a held
host and controller pair. To reproduce a selected pair, also supply
`--selected-release HOST --selected-controller-release CONTROLLER`.
Both descriptors must agree on the source, reader and qualification.
Release evidence is recorded as SHA-256 digests of complete files.
Keep the underlying reports private.

For offline checks, place the five v3 archives listed in the descriptor
alongside the v4 assets and set `XENOID_SUCCESSOR_ASSETS` to that directory.
The [v3 installer documentation](../functional-default/README.md) retains
the original build, source and license references.

## Using the source helper directly

Authenticate the whole helper archive before extraction. Use
`transition.reviewed()` to verify its source report and
`transition.Transition(base, upstream).observe()` to verify the installed
source. The two paths must be existing siblings named `panel-scripts` and
`upstream`. After rollback, use this same observer to verify restored files
against the replacement receipts.

For both `promote` and `abort`, the caller controls services and supplies
`assert_quiescent()`, `assert_preserved()` and `assert_reader(sha256)`.
Fail the operation if any check fails. Confirm the loaded reader before
allowing `assert_reader` to return true.

## Inspect the SDK reader

`reader_check.py` compares the controller's expected helper files with
the installed files under a shared host lock. It checks the source
registration again before returning. It never executes a worker or
starts an SDK loop. A successful comparison establishes file compatibility
only.

Use `inputs(script_dir)` with the current controller helper directory, then
`controller_binding(source_bytes, files)` with the verified loaded controller
source. Pass those inputs into `observe(transition, files, binding)`.
