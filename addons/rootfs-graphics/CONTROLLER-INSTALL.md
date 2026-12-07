# Controller addon v2

Base release: `v0.1.54`. Addon tag: `rootfs-graphics-addon-v2`.
Release setting: `--latest=false`. Use the exact SHA-pinned check/install command in [README.md](README.md).

Fresh base installation and migration of an existing v1 overlay are different
operations. The recorded fleet migration completed all four original official
owner boundaries with `--restart-controller` at each boundary, ending on
controller a386 and maintenance tail a49. The later ordinary SDK before/queue/after
readback confirms this fleet's post-resume state; universal migration
compatibility is not claimed.

For a fresh base, use the delivered controller installer with its exact
`--controller-root`, `--tail-archive`, `--sdk-archive`, `--check`, `--apply` and
optional `--restart-controller` options. Run its check against the actual
retained archives before apply. Restart only at the separately authorized
controller transition; source-host installation alone does not require it.

An existing v1 overlay requires its owned receipts and four ordered boundaries:

1. Use the retained old SDK overlay installer/receipt to roll back old SDK to
   the maintenance layer (old controller440 to maintenancea24).
2. Use the retained old maintenance installer/receipt to roll back maintenance
   to original basefc2 and remove old tail02fa.
3. Use the new maintenance installer/receipt to apply base to maintenancea24
   with new taila49.
4. Use the new SDK installer/receipt to apply maintenancea24 to controllera386.

These short hashes name the recorded transition boundaries, not CLI
arguments. The completed original transition retains the old/new SDK and
maintenance receipt lineage and each original inverse. The separate ordinary
post-resume controller readback covers 62 selected targets and preserves the
eight excluded inactive targets. It does not claim business-workflow success.
Never pass an old receipt to a mismatched installer or invent a force option. The maintenance and SDK installers expose `--check`,
`--apply`, `--rollback`, `--controller-root`, `--archive` and optional
`--restart-controller`; use the archive owned by that exact phase.

Retain both original inverses, all new receipts, the old controller bytes and
new controller bytes. The manual recovery follows the exact inverse order
under the original owner/lock; no new key, rewritten identity claim or timestamp
is part of this migration. Final SDK62 restoration requires its public API
result and a separate ordinary controller readback.
