#!/usr/bin/env python3
"""Restore one instance's original graphics rootfs and resume normal Xenoid up.

Run --checkpoint before applying the patch to enable recovery of a failed up.
Without a checkpoint, rollback requires an idle native convergence journal.
The helper never removes a volume or regenerates an instance.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from dataclasses import asdict
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys

SCHEMA = "dev.xenoid.graphics-rollback-operation/v1"
RECORD = "rollback-operation.json"
PHASES = {"checkpoint", "stopping", "restored", "resuming", "complete"}


class RollbackError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(ok, code):
    if not ok:
        raise RollbackError("graphics_rollback_" + code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def capture_normal_up(command):
    """Keep normal stderr progress but emit only the rollback result on stdout."""
    output = io.StringIO()
    with redirect_stdout(output):
        code = command()
    try:
        result = json.loads(output.getvalue())
    except (ValueError, TypeError):
        raise RollbackError("graphics_rollback_up_output_invalid") from None
    require(isinstance(result, dict) and type(result.get("ok")) is bool, "up_output_invalid")
    return 0 if code == 0 and result["ok"] is True else 1


class Rollback:
    def __init__(self, manager, api, up):
        self.manager, self.api, self.up = manager, api, up
        self.graphics = api.graphics_patch
        self.state = manager.context.state_root / "graphics-patch"
        self.journal = api.ConvergenceJournal.for_manager(manager)
        self.retained_image = None

    def local_engine(self):
        require(os.geteuid() == 0 and sys.platform == "linux", "local_root_required")
        manager = self.manager
        result = self.api.backend.run(
            [*manager.docker_base_cmd(), "context", "inspect", manager.effective_docker_context(),
             "--format", "{{.Endpoints.docker.Host}}"], timeout=15, env=manager.docker_env(),
        )
        require(result.returncode == 0 and result.stdout.strip() == "unix:///var/run/docker.sock",
                "local_engine_required")
        require(manager.engine_reachable(), "engine_unavailable")

    def owned(self):
        container, error = self.manager._owned_container_record()
        require(container is not None or error == "instance container does not exist", "ownership_conflict")
        return container

    def identity(self):
        manager = self.manager
        manager.ensure_instance_lease()
        stored = self.api.StorageStateStore(manager.context, manager.lease).load()
        require(isinstance(stored, dict) and stored.get("state") == "committed", "storage_unavailable")
        volume, _ = manager._inspect_docker_object("volume", manager.lease.volume_name)
        require(isinstance(volume, dict) and manager._volume_matches_lease(volume), "volume_conflict")
        directory = Path(volume.get("Mountpoint", ""))
        require(directory.is_absolute(), "volume_path_invalid")
        self.graphics._parents(directory / "unused")
        selection = manager.rootfs_graphics_image_selection(self.retained_image)
        image, desired = selection["selected"], selection["desired"]
        image_fields = {"schema", "inputSha256", "bootInputSha256", "imageId", "imageRef", "derivedTag",
                        "architecture", "baseImageId", "artifactManifestSha256", "daemonSeedContractSha256"}
        rootfs = directory / "xenoid-rootfs.img"
        marker = self.graphics._read(directory / "xenoid-rootfs.img.sha256", 256).decode().strip()
        require(marker == image["imageId"], "image_changed")
        data = manager._inspect_volume_image(volume)
        require(data.get("ok") is True and data.get("filesystemUuid") == stored["filesystemUuid"],
                "data_changed")
        if rootfs.exists():
            require(self.graphics._uuid(rootfs) == stored["rootfsFilesystemUuid"], "rootfs_changed")
        current = self.owned()
        require(current is None or current.get("Image") == image["imageId"], "image_changed")
        return {
            "instanceId": manager.context.instance_id, "resourceTag": manager.context.resource_tag,
            "volumeName": manager.lease.volume_name, "rootfsPath": str(rootfs),
            "dataUuid": stored["filesystemUuid"], "rootfsUuid": stored["rootfsFilesystemUuid"],
            "baseImageId": image["imageId"], "imageInputSha256": image["inputSha256"],
            "imageBootInputSha256": image["bootInputSha256"],
            "desiredImageInputSha256": desired["inputSha256"],
            "desiredImageBootInputSha256": desired["bootInputSha256"],
            "selectedImageRecord": {key: value for key, value in image.items() if key in image_fields},
            "leaseSha256": sha(self.graphics.canonical(asdict(manager.lease))),
            "configSha256": sha(self.graphics._read(manager.context.config_path, 1024 * 1024)),
            "dataFileIdentity": self.graphics._identity(self.graphics._regular(directory / "xenoid-data.img")),
            "patchId": self.graphics.manifest(manager.context.project_root)["id"],
        }

    def load(self):
        path = self.state / RECORD
        if not os.path.lexists(path):
            return None
        require(stat.S_IMODE(self.graphics._regular(path).st_mode) == 0o600, "state_permissions")
        value = self.graphics._decode(self.graphics._read(path, 65536))
        require(set(value) == {"schema", "identity", "phase", "originalSha256", "checkpointContainerId",
                               "failedJournalSha256", "failedJournalArchive"}
                and value["schema"] == SCHEMA and value["phase"] in PHASES
                and isinstance(value["identity"], dict)
                and re.fullmatch(r"[0-9a-f]{64}", value["originalSha256"]) is not None
                and re.fullmatch(r"[0-9a-f]{64}", value["checkpointContainerId"]) is not None,
                "state_invalid")
        for key in ("failedJournalSha256", "failedJournalArchive"):
            require(value[key] is None or isinstance(value[key], str), "state_invalid")
        digest = value["failedJournalSha256"]
        require((digest is None and value["failedJournalArchive"] is None)
                or isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
                and value["failedJournalArchive"] == "failed-convergence-" + digest + ".json", "state_invalid")
        return value

    def save(self, value, phase=None):
        if phase is not None:
            value["phase"] = phase
        self.graphics._directory(self.state, create=True)
        self.graphics._write(self.state / RECORD, value)

    def receipt(self, identity):
        for name in (self.graphics.RECEIPT, self.graphics.JOURNAL):
            if os.path.lexists(self.state / name):
                value = self.graphics._load(self.state / name)
                self.graphics._receipt_matches(value, Path(identity["rootfsPath"]), identity["baseImageId"],
                                               identity["rootfsUuid"], identity["patchId"])
                return value
        return None

    def checkpoint(self):
        require(self.journal.load() is None, "convergence_pending")
        require(not self.api.RegenerationJournal(self.manager.context).pending(), "regeneration_pending")
        identity = self.identity()
        current = self.owned()
        require(current is not None, "checkpoint_runtime_missing")
        prior = self.load()
        if prior is not None and prior["phase"] not in {"checkpoint", "complete"}:
            raise RollbackError("graphics_rollback_operation_pending")
        if prior is not None and prior["phase"] == "checkpoint":
            require(prior["identity"] == identity, "checkpoint_changed")
            if prior["checkpointContainerId"] == current["Id"]:
                return {"ok": True, "checkpoint": True, "changed": False}
        receipt = self.receipt(identity)
        rootfs = Path(identity["rootfsPath"])
        value = {"schema": SCHEMA, "identity": identity, "phase": "checkpoint",
                 "originalSha256": receipt["originalSha256"] if receipt else self.graphics._sha(rootfs),
                 "checkpointContainerId": current["Id"], "failedJournalSha256": None,
                 "failedJournalArchive": None}
        self.save(value)
        return {"ok": True, "checkpoint": True, "changed": True}

    def validate_failed_journal(self, value, pending, current):
        identity = value["identity"]
        plan = self.api.ConvergencePlan.from_dict(pending["plan"])
        selected = plan.selected_image_record or {}
        require(pending.get("regenerationTransactionId") is None and "proxyBootstrap" not in pending,
                "unrelated_convergence")
        require(plan.rootfs_graphics_patch_id == identity["patchId"]
                and plan.image_action == "reuse-selected"
                and plan.runtime_action in {"recreate", "restart", "start", "reuse"}
                and selected.get("imageId") == identity["baseImageId"]
                and selected.get("inputSha256") == identity["imageInputSha256"]
                and selected.get("bootInputSha256") == identity["imageBootInputSha256"]
                and plan.desired_image_input_sha256 == identity["desiredImageInputSha256"]
                and plan.desired_image_boot_input_sha256 == identity["desiredImageBootInputSha256"]
                and pending.get("selectedImageInputSha256") == identity["imageInputSha256"]
                and pending.get("selectedImageBootInputSha256") == identity["imageBootInputSha256"]
                and pending.get("observedDataUuid") == identity["dataUuid"]
                and pending.get("observedRootfsUuid") == identity["rootfsUuid"], "unrelated_convergence")
        require(set(plan.recreate_reasons) <= {"rootfs_graphics_patch_required", "runtime_create_spec_mismatch"},
                "unrelated_convergence")
        require(pending.get("oldContainerId") == value["checkpointContainerId"], "checkpoint_runtime_changed")
        allowed_ids = {pending.get("oldContainerId"), pending.get("newContainerId"), pending.get("seedContainerId")}
        require(current is None or current["Id"] in allowed_ids, "runtime_changed")
        seed = pending.get("bootSeedTarget")
        require(seed is None or seed.get("dataUuid") == identity["dataUuid"]
                and seed.get("rootfsUuid") == identity["rootfsUuid"], "boot_seed_changed")

    def archive_failed(self, value):
        path = self.journal.path
        expected = value["failedJournalSha256"]
        if expected is None:
            require(self.journal.load() is None, "convergence_changed")
            return
        archive = self.state / value["failedJournalArchive"]
        require(archive.name == "failed-convergence-" + expected + ".json", "archive_path_invalid")
        if not os.path.lexists(path):
            require(sha(self.graphics._read(archive, 256 * 1024)) == expected, "archive_missing")
            return
        self.journal.load()
        require(sha(self.graphics._read(path, 256 * 1024)) == expected, "convergence_changed")
        if os.path.lexists(archive):
            require(sha(self.graphics._read(archive, 256 * 1024)) == expected, "archive_changed")
            path.unlink()
        else:
            path.rename(archive)
        self.graphics._sync_directory(self.state)
        self.graphics._sync_directory(path.parent)

    def rollback(self):
        require(not self.api.RegenerationJournal(self.manager.context).pending(), "regeneration_pending")
        value = self.load()
        pending = self.journal.load()
        if value is None:
            require(pending is None, "checkpoint_required_for_pending_convergence")
            self.checkpoint()
            value = self.load()
        self.retained_image = value["identity"]["selectedImageRecord"]
        identity = self.identity()
        require(identity == value["identity"], "identity_changed")
        rootfs = Path(identity["rootfsPath"])
        if value["phase"] in {"checkpoint", "stopping"}:
            receipt = self.receipt(identity)
            require(receipt is None or receipt["originalSha256"] == value["originalSha256"], "baseline_changed")
            require(receipt is not None or not self.graphics.enabled(self.manager.context.project_root, self.state)
                    or self.graphics._sha(rootfs) == value["originalSha256"],
                    "patch_not_applied")
            current = self.owned()
            if pending is not None:
                self.validate_failed_journal(value, pending, current)
                digest = sha(self.graphics._read(self.journal.path, 256 * 1024))
                require(value["failedJournalSha256"] in {None, digest}, "convergence_changed")
                value["failedJournalSha256"] = digest
                value["failedJournalArchive"] = "failed-convergence-" + digest + ".json"
            self.save(value, "stopping")
            if current is not None:
                stopped = self.manager.stop()
                require(stopped.get("ok") is True, "stop_failed")
                current_after = self.owned()
                require(current_after is not None and current_after["Id"] == current["Id"]
                        and (current_after.get("State") or {}).get("Running") is not True, "stop_unverified")
                removed = self.manager.remove_owned_container_for_recreate(expected_container_id=current["Id"])
                require(removed.get("ok") is True and self.owned() is None, "detach_failed")
            require(self.identity() == identity, "identity_changed")
            if self.receipt(identity) is not None:
                result = self.graphics.rollback(self.manager.context.project_root, rootfs, identity["baseImageId"],
                                                identity["rootfsUuid"], self.state)
                require(result.get("ok") is True, "restore_failed")
            elif self.graphics.enabled(self.manager.context.project_root, self.state):
                # A failed up may never have reached patch.apply. Disable only
                # after proving the detached rootfs is still the checkpoint.
                with self.graphics._lock(self.state, write=True):
                    self.graphics._not_attached(rootfs)
                    require(self.receipt(identity) is None and self.graphics._sha(rootfs) == value["originalSha256"],
                            "restore_unverified")
                    self.graphics._write(self.state / self.graphics.DISABLED,
                                         {"schema": self.graphics.DISABLED_SCHEMA, "enabled": False,
                                          "patchId": identity["patchId"]})
            require(not self.graphics.enabled(self.manager.context.project_root, self.state)
                    and self.graphics._sha(rootfs) == value["originalSha256"], "restore_unverified")
            self.archive_failed(value)
            self.save(value, "restored")
        require(self.identity() == identity and not self.graphics.enabled(self.manager.context.project_root, self.state)
                and self.graphics._sha(rootfs) == value["originalSha256"], "restore_unverified")
        if self.owned() is None:
            self.manager._select_convergence_image(self.retained_image)
            created = self.manager.create_owned_container(
                self.retained_image, expected_data_uuid=identity["dataUuid"],
                expected_rootfs_uuid=identity["rootfsUuid"],
            )
            require(created.get("ok") is True, "recreate_original_failed")
            current = self.owned()
            require(current is not None and current.get("Image") == identity["baseImageId"]
                    and (current.get("State") or {}).get("Running") is not True, "recreate_original_unverified")
        self.save(value, "resuming")
        code = self.up()
        if code != 0:
            return {"ok": False, "state": "original", "recoverable": True,
                    "error": "graphics_rollback_up_failed", "retry": "run the same rollback command"}
        require(self.identity() == identity and not self.graphics.enabled(self.manager.context.project_root, self.state)
                and self.graphics._sha(rootfs) == value["originalSha256"], "post_up_identity_changed")
        current = self.owned()
        require(current is not None and (current.get("State") or {}).get("Running") is True,
                "post_up_runtime_missing")
        require(self.journal.load() is None, "post_up_convergence_pending")
        self.save(value, "complete")
        return {"ok": True, "state": "original", "instance": self.manager.context.instance_name,
                "baseImageId": identity["baseImageId"], "dataUuid": identity["dataUuid"],
                "rootfsUuid": identity["rootfsUuid"], "sameDataFile": True,
                "containerId": current["Id"], "normalUpPassed": True, "rollbackDisabledPatch": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--checkpoint", action="store_true")
    args = parser.parse_args()
    upstream = args.upstream.absolute()
    require(upstream.is_dir() and not upstream.is_symlink(), "upstream_invalid")
    sys.path.insert(0, str(upstream / "src"))
    from types import SimpleNamespace
    from xenoid import backend, cli, graphics_patch
    from xenoid.config import resolve_instance
    from xenoid.convergence import ConvergenceJournal, ConvergencePlan
    from xenoid.device_identity import RegenerationJournal
    from xenoid.storage import StorageStateStore

    context, config, lease = resolve_instance(args.instance, project_root=upstream, migrate_legacy=False)
    manager = backend.RuntimeManager(context, config, lease)
    api = SimpleNamespace(backend=backend, graphics_patch=graphics_patch, ConvergenceJournal=ConvergenceJournal,
                          ConvergencePlan=ConvergencePlan, RegenerationJournal=RegenerationJournal,
                          StorageStateStore=StorageStateStore)
    up_args = cli.build_parser().parse_args(["--instance", args.instance, "up", "--skip-build"])
    up_args.context, up_args.config, up_args.lease = context, config, lease
    up_args.project_root, up_args.instance_name, up_args._operation_lock_held = upstream, args.instance, True
    helper = Rollback(manager, api, lambda: capture_normal_up(lambda: cli.cmd_up(up_args)))
    helper.local_engine()
    with manager.instance_operation_lock():
        result = helper.checkpoint() if args.checkpoint else helper.rollback()
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        code = getattr(error, "code", "graphics_rollback_failed")
        if not isinstance(code, str) or re.fullmatch(r"[a-z][a-z0-9_]{0,95}", code) is None:
            code = "graphics_rollback_failed"
        print(json.dumps({"ok": False, "error": code, "retrySafe": True}, sort_keys=True))
        raise SystemExit(1)
