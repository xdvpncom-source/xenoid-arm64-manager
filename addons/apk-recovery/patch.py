"""Generate a private controller patch, only for the reviewed APK transfer method."""
import hashlib
import re

BASELINE = "0f964271462bb74172fdf9fa9d582e798aa537cb363df3fc3aea4a9c472c3825"
IMPORT = b"from apk_replacement import replace_step\n"
CALL = b'''                    proof = replace_step(ssh, device_id, identity, old_apk, new_apk) if superseded else None
                    self._fleet(ssh, ["run", str(device_id), "--", "app", "install", target], log,
                                launcher="/usr/local/bin/xenoid-fleet")
                    if superseded:
'''
HOOK = b'''                    proof, verified = install_apk_with_readback(
                        self, ssh, host_id, device_id, identity, previous, old_apk,
                        new_apk, parameters, target, log)
                    if superseded and not verified:
'''


def patch_jobs(raw, module_name):
    if (hashlib.sha256(raw).hexdigest() != BASELINE or raw.count(IMPORT) != 1
            or raw.count(CALL) != 1 or not re.fullmatch("panel_apk_recovery_[0-9a-f]{64}", module_name)):
        raise RuntimeError("unsupported_apk_job")
    extra = f"from {module_name} import install as install_apk_with_readback\n".encode()
    return raw.replace(IMPORT, IMPORT + extra).replace(CALL, HOOK)
