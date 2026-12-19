# Native pre-owner handoff

This update supports one interrupted native identity operation whose original
worker stopped after creating its operation directory, before writing
`owner.json`. The directory must still be empty. It does not discard an
operation, synthesize an owner, acknowledge a reservation, or edit the loop/APK.

The host emits `dev.xenoid.native-identity-pre-owner-handoff/v1`. Its top-level
fields match the existing terminal handoff, with an additional `pre_owner`
object containing exactly:

* `context_sha256`, `before_digest`, `empty_directory_sha256`
* `active_operation_key`, `active_iteration`, `active_receipt_sha256`

The native helper checks the directory, receipt, prior committed request and
closed worker twice while holding the existing native lock. The new proof has
no owner or transaction field, and `native_journal_sha256` must be null. The
controller independently requires the preceding finalize to remain the fully
committed ledger head, including all 13 identities and no reserved generation.
It also verifies the stopped predecessor, queued successor, original scenario
and exact runtime inventory. Only the normal successor worker may then resume
the retained native operation. Other terminal handoff schemas retain their
existing rules.

`patch.py` accepts only controller `93546bba…` and replaces exactly one method.
Its inverse and AST checks preserve every other controller byte, including the
SDK registry, resource transport calls and Start readiness integration. The
generated controller is `3ed606de…`; the ordinary identity payload is
`dbb53493…`. The central source worker remains `e6e3980c…`, so existing registered
hosts continue selecting their `73a1446e…` SDK worker overlay. No SDK registration
or native engine source changes are required.

Stage this directory together with the unchanged
`addons/apk-native-recovery/deploy.py` and reviewed
`qa/identity_reservations.py`, retaining their repository-relative paths. Verify
the package before invoking its installer with the controller's Python:

```sh
cd addons/native-owner-handoff
sha256sum --check SHA256SUMS
/opt/xenoid-fleet-panel/current/venv/bin/python -IB deploy.py check
/opt/xenoid-fleet-panel/current/venv/bin/python -IB deploy.py apply
```

The installer owns exactly central `device_scripts.py` and
`identity_reservations.py`. It locks the resolved release, keeps private original
backups and deployment state, and pauses only `xenoid-fleet-control.service`
across the two exact-preimage atomic renames. It preserves source modes, the
Start module, resource transport, SDK worker and UI reader. Active APK jobs block
publication; running external loop workers do not. Unknown sources, partial
deployment histories and changed dependencies block writes. `rollback` restores
the original two sources through the same service boundary. A failed publication
or health check restores known original bytes; an ambiguous state is left for
explicit review.

Before activation, register the new controller/helper pins in the recovery
companion while its timer is paused and its oneshot check has finished. Retain
the previous API and helper admissions for rollback. The central `_prepare`
path delivers the new ordinary identity helper on fresh host connections; do
not replace the SDK worker or use the full QA installer for this update.

The deployer requires the reviewed recovery compatibility and host modules
(`f4fd0f42…` and `fbd06104…`) and refuses publication while the recovery timer or
oneshot is active. It validates the installed controller against that companion
again before activation. `check` reports `recovery_compatible` separately; an
eligible source patch alone does not mean recovery is registered. The deployer
does not stop or restore the companion timer. Its coordinator must restore the
timer's original state after all sources and pins pass verification.

Controller activation can unblock every already-queued device on a host. A
single-device read-only proof is a diagnostic canary, not a claim that only that
device will execute once the host's dispatcher is resumed.
