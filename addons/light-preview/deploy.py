"""Apply or restore lower-resolution screenshots on the current controller."""
import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import tempfile
import time


CURRENT = Path("/opt/xenoid-fleet-panel/current")
DATABASE = Path("/var/lib/xenoid-fleet-control/fleet.sqlite3")
STAGE = Path(__file__).resolve().parent
SERVICE = "xenoid-fleet-control.service"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o022 or info.st_nlink != 1):
        raise RuntimeError("Untrusted preview update file")
    return path.read_bytes()


def busy():
    with closing(sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)) as db:
        return bool(db.execute(
            "SELECT EXISTS(SELECT 1 FROM jobs WHERE status IN ('queued','running'))").fetchone()[0])


def service(action):
    subprocess.run(["systemctl", action, SERVICE], check=True, timeout=90)


def health(panel):
    deadline = time.monotonic() + 30
    while True:
        try:
            subprocess.run(
                ["runuser", "-u", "xenoid-fleetctl", "--", str(panel / "venv/bin/python"),
                 "-B", "-c", "from control_wire import request; request('apk.list', {})"],
                cwd=panel, check=True, timeout=8, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            return
        except (OSError, subprocess.SubprocessError):
            if time.monotonic() >= deadline:
                raise RuntimeError("The controller did not become ready after restart") from None
            time.sleep(1)


def replace(path, raw):
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(raw)
        stream.flush()
        os.fchmod(stream.fileno(), mode)
        os.fsync(stream.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def deploy(action):
    manifest_raw = read(STAGE / "manifest.json")
    manifest = json.loads(manifest_raw)
    if (manifest.get("schema") != "xenoid.light-preview/v1"
            or set(manifest) != {"schema", "baseline", "target", "dependencies"}
            or set(manifest["baseline"]) != {"controller.py", "preview_capture.py", "preview_remote.py", "static/index.html"}):
        raise RuntimeError("Invalid preview update manifest")
    targets = manifest["target"]
    if (len(targets) != 6 or not set(manifest["baseline"]) <= set(targets)
            or any(not re.fullmatch(r"[a-f0-9]{64}", digest) for digest in
                   [*targets.values(), *manifest["baseline"].values()])):
        raise RuntimeError("Invalid preview update targets")
    for name in set(targets) - set(manifest["baseline"]):
        match = re.fullmatch(r"static/live-(?:grid|app)-([a-f0-9]{16})\.js", name)
        if not match or match[1] != targets[name][:16]:
            raise RuntimeError("Invalid generated asset name")
    payloads = {name: read(STAGE / name) for name in targets}
    if {name: sha(raw) for name, raw in payloads.items()} != targets:
        raise RuntimeError("Preview payload mismatch")
    for name, raw in payloads.items():
        if name.endswith(".py"):
            compile(raw, name, "exec")
    panel = CURRENT.resolve(strict=True)
    if panel.stat().st_uid != os.geteuid() or panel.stat().st_mode & 0o022:
        raise RuntimeError("Untrusted controller directory")
    dependencies = manifest["dependencies"]
    if (set(dependencies) != {"live_preview.py", "static/live-grid-2bf8528644e9426a.js", "static/live-app-2ba4226b807627b2.js"}
            or any(not re.fullmatch(r"[a-f0-9]{64}", digest) for digest in dependencies.values())):
        raise RuntimeError("Invalid preview dependencies")
    if any(sha(read(panel / name)) != digest for name, digest in dependencies.items()):
        raise RuntimeError("Preview dependencies changed")
    history = panel / (".light-preview-" + sha(manifest_raw)[:16])
    fd = os.open(panel, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        actual = {name: sha(read(panel / name)) for name in manifest["baseline"]}
        if actual == manifest["baseline"]:
            installed = False
        elif actual == {name: targets[name] for name in actual}:
            installed = True
        else:
            raise RuntimeError("The controller changed since this update was reviewed")
        if installed:
            for name in targets:
                if sha(read(panel / name)) != targets[name]:
                    raise RuntimeError("Installed module mismatch")
        if action == "check":
            health(panel)
            return {"ok": True, "installed": installed, "busy": busy(), "source": str(panel)}
        if action == "rollback" and not installed or action == "apply" and installed:
            return {"ok": True, "changed": False, "installed": installed}
        if busy():
            raise RuntimeError("An active controller job must finish before the service update")
        if action == "apply":
            history.mkdir(mode=0o700, exist_ok=True)
            if history.is_symlink() or history.stat().st_mode & 0o077:
                raise RuntimeError("Untrusted backup directory")
            for name, digest in manifest["baseline"].items():
                raw = read(panel / name)
                if sha(raw) != digest:
                    raise RuntimeError("Controller changed before backup")
                backup = history / name
                if backup.exists():
                    if read(backup) != raw:
                        raise RuntimeError("Backup differs from original")
                else:
                    backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    backup.write_bytes(raw)
                    backup.chmod(0o600)
        originals = {name: read(panel / name) for name in manifest["baseline"]}
        restore = {name: read(history / name) for name in manifest["baseline"]}
        if {name: sha(raw) for name, raw in restore.items()} != manifest["baseline"]:
            raise RuntimeError("Invalid preview backup")
        stopped = False
        written = {}
        try:
            service("stop")
            stopped = True
            if CURRENT.resolve(strict=True) != panel or busy():
                raise RuntimeError("Controller changed while stopping")
            if {name: read(panel / name) for name in originals} != originals:
                raise RuntimeError("Controller source changed while stopping")
            if action == "apply":
                for name in set(targets) - set(originals):
                    target = panel / name
                    if target.exists() and read(target) != payloads[name]:
                        raise RuntimeError("Generated module differs")
                    replace(target, payloads[name])
            for name in originals:
                value = payloads[name] if action == "apply" else restore[name]
                replace(panel / name, value)
                written[name] = value
            service("start")
            stopped = False
            health(panel)
        except BaseException:
            if written and not stopped:
                service("stop")
            try:
                # Restore only writes made by this invocation. A source change
                # detected before publication belongs to the concurrent editor.
                for name, value in written.items():
                    if read(panel / name) == value:
                        replace(panel / name, originals[name])
            finally:
                service("start")
            raise
        wanted = targets if action == "apply" else manifest["baseline"]
        if any(sha(read(panel / name)) != digest for name, digest in wanted.items()):
            raise RuntimeError("Controller update readback failed")
        return {"ok": True, "changed": True, "installed": action == "apply",
                "backup": str(history)}
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "apply", "rollback"))
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit("Run this controller update as root")
    print(json.dumps(deploy(args.action)))
