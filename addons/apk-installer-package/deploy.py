#!/usr/bin/env python3
"""Set the recorded installer after a verified official panel APK installation."""
import argparse
import hashlib
import os
from pathlib import Path
import stat
import tempfile

BEFORE_SHA256 = "51627c0b653074dcf22cb7dce44f42f907f203a29936e881802089c3074c52e7"
ANCHOR = b"    bound()\n    return receipt, True\n"
REPLACEMENT = b'''    bound()
    installer = ssh.root(["docker", "exec", cid, "pm", "set-installer", pkg,
                          "com.android.vending"], timeout=30, capture=4096)
    if installer.code:
        raise RemoteError("Cannot set APK installer package")
    installed = ssh.root(["docker", "exec", cid, "pm", "list", "packages", "-i", pkg],
                         timeout=30, capture=4096)
    records = [line.strip() for line in installed.stdout.decode(errors="replace").splitlines()
               if line.strip().startswith("package:" + pkg + " ")]
    if installed.code or records != ["package:" + pkg + " installer=com.android.vending"]:
        raise RemoteError("APK installer package verification failed")
    bound()
    return receipt, True
'''


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def patched(raw):
    if sha(raw) != BEFORE_SHA256 or raw.count(ANCHOR) != 1:
        raise RuntimeError("Unsupported APK installer module; no file changed")
    result = raw.replace(ANCHOR, REPLACEMENT)
    compile(result, "upstream_panel.py", "exec")
    return result


def deploy(action, root):
    target = root / "upstream_panel.py"
    info = target.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise RuntimeError("Untrusted APK installer module")
    raw = target.read_bytes()
    backup = root / ".apk-installer-package.before.py"
    if REPLACEMENT in raw:
        before = raw.replace(REPLACEMENT, ANCHOR)
        if patched(before) != raw:
            raise RuntimeError("APK installer patch mismatch")
        present = True
    else:
        before = raw
        patched(before)
        present = False
    if action == "check":
        return "applied" if present else "ready"
    if action == "rollback" and not present or action == "apply" and present:
        return "unchanged"
    if backup.exists():
        backup_info = backup.lstat()
        if (not stat.S_ISREG(backup_info.st_mode) or backup_info.st_uid != os.geteuid()
                or backup_info.st_mode & 0o022 or backup.read_bytes() != before):
            raise RuntimeError("APK installer backup mismatch")
    else:
        with backup.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(before)
            stream.flush()
            os.fsync(stream.fileno())
    result = patched(before) if action == "apply" else before
    with tempfile.NamedTemporaryFile(dir=root, prefix=".apk-installer-", delete=False) as stream:
        temporary = Path(stream.name)
        os.fchmod(stream.fileno(), stat.S_IMODE(info.st_mode))
        stream.write(result)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        if target.read_bytes() != raw:
            raise RuntimeError("APK installer module changed during patch")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return "applied" if action == "apply" else "restored"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "apply", "rollback"))
    parser.add_argument("--root", type=Path, default=Path("/opt/xenoid-fleet-panel/current"))
    args = parser.parse_args()
    print(deploy(args.action, args.root))
