# Explicit CPU Full52 QA profile

This document defines full52-cpu-dual1800-v1. Its public policy SHA is
5384183e1580c6f4f9e06e5049b7ef378038e527f5ee597c5ffd274b9b23c863.
Only the dual-instance-runtime GateSpec timeout changes from1200 to1800 seconds.
All61 catalog specs are checked against the fixed original source; the same52
Full gates remain fresh, with unchanged commands, inputs, dependencies, tools,
cacheability and pass predicates. The overall Full deadline remains5400 seconds.
The original default1200 attempt failed and is not relabeled as a pass.

Files:
- qa-tools/full52-cpu/policy.json is the portable normative policy.
- qa-tools/full52-cpu/runner-v2.py preserves the source used by the two actual
  CPU Full52 runs (SHA b1a2a9694c6b0e1472c90d14c8218bd31254a7f3860ddcbe87b24b5f294ea0ef).
- qa-tools/full52-cpu/runner.py is the compile-flags-only successor
  (SHA b46111465a9d74289a244b8b253a90fb677ec961d65d59af81835bd2ba5d7976).
  It preserves the original future-annotations compiler flag.
  Shipping this source never retroactively changes an earlier runner hash.

Run the helper only through the existing root-owned durable QA operation.
It requires the original creation record and policy/runner hashes in that
operation's scope; do not fabricate operation.json or a success sidecar.
Within that workflow use these exact CLI arguments:

python3 -B "$RUNNER" --project-root "$PROJECT" --policy "$POLICY"
  --operation-directory "$OPERATION_DIRECTORY"
  --scope-directory "$OPERATION_DIRECTORY/cpu-full-policy"
  --expected-operation-id "$OPERATION_ID"
  --expected-program-sha256 "$PROGRAM_SHA256"
  --expected-scope-sha256 "$SCOPE_SHA256"
  -- full --fresh --deadline-seconds 5400

The displayed arguments form one command; paths and binding values come from the
real existing workflow. The helper creates an exclusive durable intent before
execution. It uses the original GateRunner supported specs argument and original
main, progress, signal handling, publisher, report serialization and exit codes.
A separate result sidecar binds the original Full document and publisher artifact;
neither original is rewritten. Missing or failed result metadata cannot qualify.

The unchanged publisher records six required runtime gates with a current live
identity observation. The unchanged ordinary Doctor checks that artifact's
current identity, input hashes and900-second freshness. Input hashing omits
GateSpec timeout, so that artifact and Doctor alone do not identify the CPU
policy. Every private/public CPU result must therefore carry its actual policy
and runner SHA. The separate original Doctor has its own observation epoch and
900-second budget; this helper does not claim Doctor success.

The runtime validation documents record the two actual CPU Full52 runs, each
separate immediate own Doctor and the later graphics measurements after both
pairs. The 70-device fleet and SDK62 ordinary readback have their separately
admitted scope there; the two canary Full/Doctor results do not extend to all 70.
This document supplies the reproducible tool contract and does not authorize
rollout. CPU/software execution and the original failed default attempt
remain disclosed.
