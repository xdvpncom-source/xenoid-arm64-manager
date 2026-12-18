"""APK transfer hook. The installer appends the immutable device helper as DEVICE_SOURCE."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

from apk_replacement import replace_step
from apks import ApkLibrary
from remote import Cancelled, RemoteError

PENDING = "Superseded APK cleanup is pending: superseded_apk_regeneration_pending"
FLEET = "/usr/local/bin/xenoid-fleet"


def manifest_name(path, digest):
    """Match the exact artifact that the operator selected, never its filename."""
    try:
        with Path(path).open("rb") as stream:
            checksum = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
        if checksum.hexdigest() != digest:
            raise RemoteError("APK content changed")
        result = subprocess.run(["/usr/bin/aapt", "dump", "badging", str(path)],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=15, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RemoteError("Could not check the APK manifest") from exc
    package = re.match(rb"package: name='([a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)+)' ",
                       result.stdout)
    if not package:
        raise RemoteError("Invalid APK package name")
    return package[1].decode("ascii")


class InstallAttempt:
    """Observe the one CLI result without replaying it or inspecting shared log text."""
    def __init__(self, ssh, target):
        self.ssh = ssh
        self.target = target
        self.timed_out = False

    def root(self, *args, **kwargs):
        result = self.ssh.root(*args, **kwargs)
        if result.code == 1:
            try:
                payload = json.loads(result.stdout)
            except ValueError:
                return result
            self.timed_out = (isinstance(payload, dict) and payload.get("ok") is False
                              and payload.get("source") == self.target
                              and payload.get("errorCode") == "rootd_command_timeout"
                              and payload.get("error") == "rootd_command_timeout")
        return result


def idle(storage, host_id, device_id):
    with storage.connection() as db:
        return not db.execute("""
            SELECT EXISTS(SELECT 1 FROM device_script_shared WHERE enabled IS NOT 0)
                OR EXISTS(SELECT 1 FROM device_script_runs
                          WHERE host_id=? AND device_id=? AND phase IS NOT 'done')
        """, (host_id, device_id)).fetchone()[0]


def check_slot(storage, host_id, device_id, previous, log):
    log.check()
    if not idle(storage, host_id, device_id):
        raise RemoteError("APK recovery requires an idle device and disabled shared startup")
    if storage.installed_apk_binding(host_id, device_id) != previous:
        raise RemoteError("APK binding changed during recovery")


def verify_or_install(ssh, request):
    result = ssh.root(["python3", "-B", "-c", DEVICE_SOURCE],
                      stdin=json.dumps(request).encode(), timeout=480, capture=16384)
    try:
        response = json.loads(result.stdout)
    except ValueError as exc:
        raise RemoteError("Invalid APK recovery response") from exc
    if not isinstance(response, dict) or result.code or response.get("ok") is not True:
        reason = response.get("error") if isinstance(response, dict) else None
        if not isinstance(reason, str) or not re.fullmatch("[a-zA-Z0-9_]{1,70}", reason):
            reason = "unverified"
        raise RemoteError("APK recovery deferred: " + reason)
    if (response.get("result") not in ("already_installed", "installed")
            or any(response.get(key) != request[key] for key in
                   ("device_id", "binding", "package", "sha256"))):
        raise RemoteError("APK recovery verification failed")
    return response["result"]


def install(jobs, ssh, host_id, device_id, identity, previous, old_apk, new_apk, parameters, target, log):
    """Return normal retirement evidence, or a full, verified fresh-install receipt."""
    storage = jobs.storage
    proof, mode = None, None
    if old_apk is not None:
        try:
            proof = replace_step(ssh, device_id, identity, old_apk, new_apk)
        except Cancelled:
            raise
        except RemoteError as exc:
            if str(exc) != PENDING:
                raise
            mode = "pending"
        else:
            if (proof.get("ok") is True and "previous_package" in proof
                    and proof["previous_package"] is None and proof.get("user") == 0
                    and idle(storage, host_id, device_id)):
                # For a removed build, avoid starting a second asynchronous installer.
                mode = "fresh"

    if mode is None:
        attempt = InstallAttempt(ssh, target)
        try:
            jobs._fleet(attempt, ["run", str(device_id), "--", "app", "install", target], log,
                        launcher=FLEET)
            return proof, False
        except Cancelled:
            raise
        except RemoteError:
            if not attempt.timed_out:
                raise
            mode = "timeout"

    check_slot(storage, host_id, device_id, previous, log)
    package = manifest_name(parameters["source"], new_apk["sha256"])
    old_package = None
    if old_apk is not None:
        prior = storage.get_apk(previous["apk_id"], private=True)
        if not prior or prior["sha256"] != old_apk["sha256"]:
            raise RemoteError("Prior APK metadata changed")
        old_package = manifest_name(ApkLibrary(storage).path(prior["blob"]), old_apk["sha256"])
    request = {
        "mode": mode, "device_id": device_id, "target": target,
        "package": package, "old_package": old_package,
        "old_sha256": old_apk["sha256"] if old_apk else None,
        "sha256": new_apk["sha256"], "size": new_apk["size"],
        "binding": {key: identity[key] for key in ("instance_id", "resource_tag", "container_id")},
    }
    check_slot(storage, host_id, device_id, previous, log)
    log.write(f"phone-{device_id}: checking APK ({mode})\n", force=True)
    result = verify_or_install(ssh, request)
    check_slot(storage, host_id, device_id, previous, log)
    log.write(f"phone-{device_id}: APK {result}, SHA-256 verified\n", force=True)
    return proof, True
