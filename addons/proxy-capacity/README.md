# Concurrent proxy checks for managed ARM64 installations

This add-on extends the [prebuilt panel client](../prebuilt/README.md).
It keeps the Android artifact catalog, SDK worker, Mesa YUV build and device
limits unchanged. On an empty server the panel validates the 26 prebuilt
targets, selects the [engine revision](native/candidate.json) and reads back
the new 128-file source bundle before creating devices. Hosts with allocations
require an explicit upgrade. The standalone shell installer is unchanged.

## How it works

The host previously ran every engine operation through one exclusive lock.
Short agent probes retried out of band and could time out behind repeated
controller checks. A queue now admits both callers through the same gate.
Status and liveness can share a lock only while the matching owner, lease,
generation and runtime are in the applied state. The original owner validation
still runs. Writes, OFF checks, epoch transitions, quarantine and startup
retain exclusive access. An IPC request keeps its original 20-second lock budget.

The controller keeps the previous reader families, adds the exact forward
native and SDK digests, and checks prior receipts before source selection.
The host records the engine and two pointer changes in a separate transaction.
The preflight checks ownership in batches and verifies the entire selected
source family before and after the read-only Mesa status check.

On upgraded hosts automatic capacity uses the CPU and RAM recommendation,
checks swap and permits up to 124 devices. Explicit requests still accept up
to 100 IDs at a time. An automatic recommendation is a resource budget.
Measure actual load, guest boot and route health before relying on that count.
All new devices on the updated family use `--skip-build`. Missing or changed
artifacts fail validation.

## Build and test

Use a complete, trusted Git checkout with the published parent release.
From the repository root, choose a new output directory outside the checkout.

```sh
python3 -IB addons/proxy-capacity/build.py "$OUT"
python3 -B -m unittest discover -s addons/proxy-capacity/concurrency
python3 -B -m unittest discover -s addons/proxy-capacity/status
python3 -IB addons/proxy-capacity/test_panel.py
ENGINE_UPDATE="$OUT/engine_update.py" python3 -IB addons/proxy-capacity/native/test_update.py
```

Record the printed SHA-256 values for this build. Transfer the output to
a private directory owned by root on the controller. Check file ownership
and all digests after transfer. Keep the directory for deployment and recovery.
The controller needs the exact previous prebuilt client and v4 reader. The
deployer recognizes the hashes in [deploy.py](deploy.py) and refuses other
controller edits.

Run these commands in the staged directory as root. Set PANEL_SHA to the
verified panel.py digest. The switch requires an idle controller and
restarts only the control service.

```sh
python3 -IB deploy.py check --sha256 "$PANEL_SHA"
python3 -IB deploy.py install --sha256 "$PANEL_SHA"
python3 -IB deploy.py check --sha256 "$PANEL_SHA"
```

Use the regular panel Install action for new servers. Confirm the prebuilt
receipt and the engine revision on the first new host. The automatic path
uses `--require-empty` under the registry lock. Trial, audit and populated
cache receipts never authorize a source transition.

## Existing installations

For an explicitly selected host, verify the controller's loaded reader
against the release digest. Send the verified engine_update.py to that host
through the authenticated root channel. Use the actual controller reader
digest for READER_SHA. Check the v4 state first. Keep other panel jobs off
the selected host, pause both QA timers, let existing services and script
workers finish and keep the original container bindings. Resume both timers
after the source transaction, including on failure.

```sh
python3 -IB engine_update.py check --reader-sha256 "$READER_SHA"
python3 -IB engine_update.py install --reader-sha256 "$READER_SHA"
python3 -IB engine_update.py check --reader-sha256 "$READER_SHA"
```

An active source receipt alone does not establish that running agents have
loaded it. Upgrade one selected device at a time with the managed command
`xenoid-fleet qa upgrade-proxy ID --timeout 260`. This briefly quarantines
its route while replacing the agent. Verify the unchanged container, desired
proxy and live engine process receipt before continuing. Check boot completion,
input, graphics and the controller inventory after rollout.

If a source write was interrupted, use the same host tool with `recover`
after verifying the recorded transaction. Use `rollback` only for an
intentional return to the parent. Verify the restored source, refresh the
runtime controls and preserve all historical directories. Use the successor
observer for restored history because original inode identities can change.
Roll the controller back with `deploy.py rollback --sha256 "$PANEL_SHA"` only
after every host using this reader has returned to the parent family.

## Interrupted first installation

The optional [resume adapter](resume/resume.py) is scoped to one managed
prebuilt resume. It is separate from the controller build. A fresh journal
can have an absent generation because no guest existed during planning.
After the daemon starts, generation zero can indicate an empty proxy store.
Trying to recover a committed source in that case fails with
`proxy_bootstrap_checkpoint_unverified`.

The adapter checks the native file pins, UUID, lease, image, volume, source,
quarantine records, authenticated daemon status and unchanged journal inside
the native operation lock. Only an unconfigured, disabled generation zero
with a pending enabled intent can take this path. It leaves the journal
unchanged. The native installation still has to import the desired source,
prove routing and pass final acceptance. Nonzero generations use the
original authenticated recovery path.

Use only from a managed first-install job with a retained journal. Check the
verified release and adapter digest, run the ordinary prebuilt dry run with
the same initial proxy arguments while holding the device lock, and require
a resumed plan with all 26 artifact records. In the Fleet invocation replace
only the final launcher path in the toolchain prefix with
`/usr/bin/python3 -IB /path/to/resume.py INSTANCE_UUID`. Keep the original
instance selector, initial proxy arguments and `--skip-build`. Restore the
launcher for subsequent commands and complete the panel's usual post-install
checks. There is no change to the installed native source or to other hosts.

Run the offline checks with `python3 -IB addons/proxy-capacity/resume/test_resume.py`.

### Late Docker shutdown acknowledgement

Stage [seed_wait.py](resume/seed_wait.py) next to the adapter in the same
root-owned private directory. The adapter verifies its digest before use.
For an allocated fresh device it can also run the first prebuilt `up` after
the panel has completed `init`. Require the new UUID, an empty device
without a prior runtime or storage, and the same approved proxy configuration.

A seed shutdown can return an error after sync while Docker is completing
the stop. The helper observes that exact container for up to 25 reads. It
requires a matching pending seed operation, an unchanged start time and
lease, no restart or OOM, and an exited container with PID zero. It then
asks the native owner to confirm the stopped state and quarantine again.
A missing or inconsistent observation preserves the failure. No extra kill
signal is sent. Run both test files with the following command.

```sh
python3 -B -m unittest discover -s addons/proxy-capacity/resume
```

When the guest is interrupted before the control phase, its authenticated
transport can be ready before it has a bootstrap epoch. For that specific
zero-generation state the adapter asks the native transport implementation
to prove the expected live container, repeats the empty-store and listener
observations, and matches the lease, container ID, process ID and start time
on both sides. A later phase still requires a matching nonempty epoch.
