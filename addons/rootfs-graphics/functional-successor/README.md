# Source128 host update

This directory contains an optional source patch for the existing installer.
The v3 default, historical source archives, original registry and controller,
Android base, SDK worker, input provider and application data stay unchanged.
A source check alone does not establish a successful boot or Doctor run.

## Build and verification

Run `python3 -B package.py` from this directory to validate the saved delta
against the full frozen source and print the archive digest. Add
`--output /path/to/new-file.tar.gz` to save a separate installer helper.
The output contains the predecessor files needed to reconstruct the patch
without an external Native checkout. Keep the v3 installer backup separately.
The helper has no installation hook and cannot bootstrap an empty host.

For a separate review of a Native checkout use
`python3 -B build.py --source /path/to/native`. This compiles the four Python
runtime sources and their Google Services test contract without executing them.
It checks that the contract's sole change is the exact backend source digest.
It emits a candidate report and does not change
the reviewed installer binding. An extra or missing path, unrecognized
predecessor, changed registry, different SDK worker or unreviewed candidate
is outside the installer contract.

## Integration

Use a fresh private staging directory. Authenticate the complete helper
archive before extracting it. The caller owns service state, the preservation
snapshot, reader qualification and release approval.

* `transition.reviewed()` reconstructs and checks the exact source report.
* `controller.transform(original, prior_reader, candidate)` produces bytes
  for review. The original controller and the earlier canary each have two
  approved formats that differ by one newline. Both paths yield the exact
  same final registry with the canary binding retained.
  This function does not install code, signal a service or prove a loaded reader.
* `transition.Transition(base, upstream).observe()` verifies the original
  source128 receipt family or a successor receipt. The two paths must be
  the existing sibling directories named `panel-scripts` and `upstream`.
* `promote` and `abort` require three keyword callbacks. Both
  `assert_quiescent()` and `assert_preserved()` must raise on failure or
  return false. `assert_reader(sha256)` must return true only after the
  actual reader has been confirmed. No method manages SDK or service state.

The promoter retains all five source preimages and both registration
pointers before the first change. It checks the original operation history,
normal source observer, 128-file plan and SDK worker, and uses the existing
source writer and registry. A failed operation requires explicit `abort`
under the same guards. Recovery validates ownership before each replacement
and rejects unknown content or a foreign same-content inode. It preserves
the historical receipts and adds a restoration receipt for the new inodes.
After recovery, use the successor observer for evidence of the restored
predecessor. The historical observer binds original inodes and cannot attest
to their replacements. An operator must resolve any failed ownership check
before retrying a change. Source rollback does not roll back Android data.

An unmodified source128 parent needs no intermediate canary installation.
The [earlier canary owner](../functional-successor-canary/README.md) is
retained for hosts that actually went through the earlier transition.
Such a host must first complete that owner's authenticated restoration.
The final owner validates the prior commit, closed restoration and
replacement file identities under the installer lock. It then pins the
retained journals, overlays and receipts. After source promotion, reuse
and rollback verify the sealed history without checking the former
source generation against the new live tree.

## Offline tests

Run `python3 -B tests/test_functional_successor.py` from the Manager root.
Fixtures use the real public113 to source128 writer and source128 observer
inside a temporary directory. They supply the original public113 admission,
Git state and process generation. They exercise source promotion, refusal
of unexpected changes, interrupted writers, rollback and reapplication.
The small operation lock fixture preserves upstream commit
`c07e56b4aef8cd7e4d56eed11c84781369d29997` unchanged.

## Normal installer candidate

Run `python3 -B normal/build_release.py --output NEW_DIR` to generate a
separate, reproducible host and controller candidate. The builder defaults to
held descriptors regardless of the currently published entries. Its source-only helper has
the same digest as the independently tested package. The normal tools also
include the original v3 program and release metadata at their pinned bytes.

For an offline check, place the five original archives listed by the
descriptor alongside the generated files. On the supported installer host,
set `XENOID_SUCCESSOR_ASSETS` to that directory and run the generated
`install.sh --check`. The held descriptor permits only a package check.
A successful check does not qualify the runtime or change the selected entry.

After independent runtime acceptance the release owner may select a pair with
`--selected-release HOST --selected-controller-release CONTROLLER`.
Both entries must share a qualification. The controller descriptor also
binds its actual loaded proof digest to the corresponding evidence.
The host and controller tools, source archives and registry remain pinned. Evidence stays
private and only its digests belong in the release. The reader check relies on
the selected controller evidence. The host does not contact the controller.
The builder writes a new directory and never publishes files or flips a
running installation.

On a new host the v3 installer completes with `--install-only` before the
successor source transaction begins. An existing successor is rechecked
without invoking a parent writer or stopping readers. Only a verified
successor can reach the original official create tail. The previous fresh
graphics selection and all existing receipt rules remain in force. A pending
owner requires `--recover-owned`. Explicit `--rollback-successor` invokes only
the successor recovery API and never invokes the create tail. After rollback
the successor observer authenticates the restored files. Keep the recovered
state and the original v3 installer backup available separately.

## Controller installation

The generated `install.sh --controller` and `install-controller.sh` use the
same pinned entry. They run only the controller update. The upstream panel
bootstrap remains a prerequisite. See [the controller owner](normal-controller/README.md)
for supported predecessors, read-only reuse and recovery.

## Inspect the SDK reader

`reader_check.py` is a separate read-only review tool. It verifies the
controller's exact loader source and file list, then runs the same overlay
selection used by the installer under a shared host lock. It compares all
18 predicted helper payloads and modes with the installed files and checks
the registered source state again. It does not import the worker, execute
INSTALL, open the SDK database or interact with devices.

Use `inputs(script_dir)` with the current controller helper directory, then
`controller_binding(source_bytes, files)` with the verified loaded controller
source. Pass those inputs into `observe(transition, files, binding)`.
A repository copy can establish reference compatibility only. A successful
result means the selected source and installed helpers agree. It does not
prove that a running worker completed an iteration.
