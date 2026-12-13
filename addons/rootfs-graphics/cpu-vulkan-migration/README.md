# Existing Xenoid devices with the CPU Vulkan driver

This Python library updates a **stopped** instance whose 27-file graphics selection is the [CPU pair v1](../cpu-pair/README.md). It replaces only `vendor/lib64/hw/vulkan.lvp.so` in the detached root filesystem. Vulkan still runs on the CPU. The Android base, user data and official Xenoid input files stay in place. The [v2 host installer](../cpu-vulkan-v2/README.md) handles package staging and the future default separately.

## Host contract

Use a privileged host maintenance worker. There is no direct device command. The worker must handle authorization, scheduling, ordinary shutdown and startup, independent backups and live tests. The library never starts, stops or creates an instance.

* Authenticate the release and the installed Xenoid `graphics_patch` module, passed as `g`. The expected reader has SHA-256 `a5db8c731374934e0a651bc5e43d644825505c37c3bf2f87cd326a7637b633e6`. Stage both verified imports and their versioned manifests first. Keep the v1 source, manifest, original 25-file descriptor, prior transactions, backups and any earlier input ownership archives intact.
* Use a persistent maintenance hold that survives worker failure and blocks panel, timer and SDK starts. Acquire the host's normal exclusive maintenance, instance, QA and SDK locks in the established order. Exclude concurrent host graphics changes. Keep the instance stopped and rootfs detached throughout each cold call. The module takes its own graphics locks on both directory generations. Calling it while already holding those locks can deadlock. A directory swap does not protect against a process waiting on a different generation's lock file.
* Run cold writes in a private Linux mount namespace with private propagation. The host needs ext4 loop mounts, `debugfs`, `blkid`, `sync` and atomic directory exchange via `renameat2`. Reserve space for the prior library and metadata on the host and a temporary replacement inside the image. Allow for host blocks consumed by writes to sparse images. Verify the detached image is healthy and the independent backup is usable before proceeding.
* Supply canonical absolute paths. `root` is the installed Xenoid root. `state` is the existing instance's `graphics-patch` directory. `op` is a fresh, **absent** path in a durable, root-owned mode-0700 directory on the same filesystem as `state` and any legacy input owner. Keep it outside those trees. Pin `expected_hash` to the SHA-256 of the original receipt's **raw bytes** in the verified backup. Save this digest, the paths, the approved instance and prior run state in the worker's durable record.
* Readers accept the original v1 selection through either native upgraded or versioned receipts. Missing evidence, an active graphics journal, disabled patch, unexpected owner, unrelated target changes or a different receipt block the operation. For legacy instances the existing graphics-owned input handoff must still verify.

## Ordered integration

The following example describes a maintenance worker's control flow. Only calls prefixed with `migration.` are part of this library. Run a canary including a cold return before any wider rollout.

```text
persist maintenance hold, instance binding, prior run state and new operation path
under the host's maintenance and instance locks:
    confirm instance binding and outstanding operation status
    stop through Fleet, wait for detachment and verify the backup
    under private mount namespace:
        result = migration.install(g, root, state, op, expected_hash)
        require result.ok and result.phase == "active"    # dictionary fields
        require migration.verify_active(g, root, state, op)
allow controlled Fleet boot only after successful cold verification
check normal startup, graphics behavior, data and Xenoid input
on success record acceptance, restore prior run policy and release hold
on failure keep the hold and use the cold return sequence
```

```text
under the same maintenance hold and locks:
    revalidate instance binding, operation path and backup
    stop through Fleet, wait for detachment
    under private mount namespace:
        result = migration.restore(g, root, state, op)
        require result.ok and result.phase == "restored"
    verify original receipt digest, v1 native selection and ownership
allow controlled Fleet boot and verify the prior application state and input
only after successful checks restore prior run policy and release hold
```

The two write calls return dictionaries with `ok`, `phase`, `changed`, `legacy`, `paths` and `originalInodePreserved`. The inode guarantee applies to the host rootfs file. Its UUID and the input inodes are checked as well. The library inside ext4 receives a new inode on replacement. Return restores v1 behavior and original ownership records. Filesystem timestamps, free space and journal bytes may differ from a disk snapshot.

## Recovery

Never boot through an interrupted change. Wait until the old worker has exited, reestablish the same hold and locks and use the original operation path. A raised exception requires recovery or investigation. No library change occurs before publication of a new `op/transaction.json`. If an existing operation loses its journal, preserve the evidence and use the independent backup procedure.

| Journal phase | Safe next call while stopped |
| --- | --- |
| `prepared`, `writing`, `staging`, `publishing` | Resume `install` with the original digest or use `restore`. |
| `active` | Confirm with `verify_active`, repeat `install` for idempotent verification, or use `restore`. |
| `restoring` | Repeat `restore` until it completes. |
| `restored` | Repeat `restore` for verification. A fresh upgrade needs a new path and backup. |

Keep the entire operation directory, including `before/`, receipts, journal and `swap-graphics`, plus `swap-owner` for legacy devices. The directory exchanges retain the original child inodes and timestamps for earlier rollback tools. Use this layer's return before any older rollback. If validation fails, keep the instance isolated and investigate the recorded generations. Do not repair state by deleting markers, rewriting receipts or copying over an archived tree.

## Test coverage

From the manager root, run `python3 -B tests/test_vulkan_migration.py` and repeat with `-O`. The tests use the published selection readers and simulate the mounted filesystem, device and host command boundaries. Live device validation remains a separate release requirement.
