#!/usr/bin/python3 -I
"""Manage only the optional Xenoid model RAM report on one Linux host."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile


NAME = "xenoid-model-ram"
SOURCE = Path(__file__).resolve().with_name(NAME)
TARGET = Path("/usr/local/bin") / NAME
FLEET = Path("/opt/xenoid-fleet/xenoid-fleet")
PIN = "976b3a60377f329d770840ec88e8360b9c37eec99c6fef6329ad65e145bc0864"
FLEET_PIN = "aa60d00c5eb1a076da171bd84abb917afb2e8f7ae44db27b0c7d6b66f321142a"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verified(path, digest, owner=None, exact_mode=None):
    require(path.resolve(strict=True) == path, "unexpected link")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unexpected file")
        if owner is not None:
            require(info.st_uid == owner and not info.st_mode & 0o022, "unexpected owner or mode")
        if exact_mode is not None:
            require(stat.S_IMODE(info.st_mode) == exact_mode, "mode changed")
        raw = stream.read(1024 * 1024)
        require(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == digest,
                "digest mismatch")
        require(os.path.samestat(info, path.lstat()), "file changed")
        return raw


def manage(action, source, target, fleet, owner):
    require(action in ("check", "install", "status", "rollback"), "unknown action")
    parent = target.parent
    require(target.name == NAME and parent.resolve(strict=True) == parent, "unexpected destination")
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        folder = os.fstat(fd)
        require(folder.st_uid == owner and not folder.st_mode & 0o022, "unsafe destination")
        require(os.path.samestat(parent.lstat(), folder), "directory changed")
        if action in ("install", "check"):
            verified(fleet, FLEET_PIN, owner)
            raw = verified(source, PIN)
            compile(raw, NAME, "exec")
        exists = os.path.lexists(target)
        changed = False
        if exists:
            verified(target, PIN, owner, 0o755)
        if action == "install" and not exists:
            with tempfile.NamedTemporaryFile(dir=parent, prefix="." + NAME + "-", delete=False) as tmp:
                staged = Path(tmp.name)
                try:
                    tmp.write(raw)
                    tmp.flush()
                    os.fchmod(tmp.fileno(), 0o755)
                    os.fsync(tmp.fileno())
                    verified(staged, PIN, owner, 0o755)
                    os.link(staged, target, follow_symlinks=False)
                finally:
                    staged.unlink()
            os.fsync(fd)
            verified(target, PIN, owner, 0o755)
            exists, changed = True, True
        if action == "rollback" and exists:
            target.unlink()
            os.fsync(fd)
            exists, changed = False, True
        return {"action": action, "installed": exists, "changed": changed,
                "sha256": PIN if exists else None}
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_mutually_exclusive_group(required=True)
    for action in ("check", "install", "status", "rollback"):
        actions.add_argument("--" + action, dest="action", action="store_const", const=action)
    args = parser.parse_args()
    try:
        require(os.geteuid() == 0, "root required")
        result = manage(args.action, SOURCE, TARGET, FLEET, 0)
    except (OSError, ValueError, SyntaxError) as error:
        print(f"Model RAM installer failed ({error})", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(args.action == "status" and not result["installed"])


if __name__ == "__main__":
    raise SystemExit(main())
