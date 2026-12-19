"""Choose native APK installation or the existing recovery hook per job."""
from apk_replacement import replace_step
from remote import RemoteError
from __APK_RECOVERY_MODULE__ import install as install_with_recovery

FLEET = "/usr/local/bin/xenoid-fleet"


def install(jobs, ssh, host_id, device_id, identity, previous, old_apk, new_apk,
            parameters, target, log):
    allow_recovery = parameters.get("allow_recovery", True)
    if type(allow_recovery) is not bool:
        raise RemoteError("allow_recovery must be a boolean")
    if allow_recovery:
        return install_with_recovery(jobs, ssh, host_id, device_id, identity,
                                     previous, old_apk, new_apk, parameters, target, log)

    log.write(f"phone-{device_id}: native installer only; APK recovery disabled for this deployment\n",
              force=True)
    proof = replace_step(ssh, device_id, identity, old_apk, new_apk) if old_apk is not None else None
    jobs._fleet(ssh, ["run", str(device_id), "--", "app", "install", target], log,
                launcher=FLEET)
    return proof, False
