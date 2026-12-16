#!/usr/bin/env python3
"""Verify the current Xenoid boot and recover an already-running panel instance."""

import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

FLEET = Path("/opt/xenoid-fleet")
PROJECT = FLEET / "upstream"
STATE = Path("/var/lib/xenoid-boot-health")
HOME = Path("/root/.xenoid")
PANEL = Path("/var/lib/xenoid-panel-scripts")
GRAPHICS = Path("/var/lib/xenoid-fleet/qa-graphics")
VULKAN = "vendor/lib64/hw/vulkan.lvp.so"
DRI = "vendor/lib64/libgallium_dri.so"
EGL = "vendor/lib64/egl/libEGL_mesa.so"
DRI_SHA = "0691564be7dc6eba340602873fd26b2f9e3f1c51d33adf69196342d05f090941"
YUV = "0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2"
YUV_DRI_SHA = "d71b5c7d7ec4dac7eafd233fe8b08a76c45b7b4c38495513a7d77d907a96325b"
YUV_EGL_SHA = "6390727db5a8272309c6d55f1df30231ae16d50aec1b0c6b77d0302bf806da97"
CPU_VULKAN = {
    "f2f5633126dd64d6506477bab006997e6cdffeb9c9d83fdbc48cb401718f823c":
        "4c667e629bb012329504405621244b92ec13e9b74deef24535e677a5aca811ec",
    "931d437ff622ccc7bf3a44bc2d1f4c7023202f4dd2c426583e2e5d4b07b2608d":
        "ea7915f5acc2feb7e9f3d2f01b0b13ece93fdb40cf234b2f4d14c34d7e83afe5",
    "e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf":
        "dba72650e7a9b0f6e5b1ae5a1f1f0d8a2094b9a1d56624d3d325297e0456a596",
    YUV: "391e519473e14f2778e147ab3e1a1da0360c83f5663e249b24e939268a9afb97",
}
PINS = {
    FLEET / "xenoid-fleet": "aa60d00c5eb1a076da171bd84abb917afb2e8f7ae44db27b0c7d6b66f321142a",
    PROJECT / "src/xenoid/backend.py": "3f9947a6626a2e84a8f4638776c851c3dce5763fcfa3a629f8234edf1ee53483",
    PROJECT / "src/xenoid/convergence.py": "f816f8f0099f9609a1c86858e9c17b5c3f269424ab79c47c09ef3e9ac6fa693a",
}
PENDING = (
    "convergence-journal.json", "convergence-v1.json", "device-regenerate.json",
    "device-regenerate-v2.json", "device-regenerate-v3.json",
    "graphics-patch/graphics-patch-journal.json", "graphics-patch/graphics-patch-disabled.json",
)


class Refused(Exception):
    """Fixed public diagnostic code. Never include a path or a device identifier."""


def require(condition, code):
    if not condition:
        raise Refused(code)


def parse_slot(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,25}", value):
        raise ValueError("invalid slot")
    return value


def classify(record, cid, started, running):
    if not running:
        return "stopped"
    if (not isinstance(record, dict) or not isinstance(cid, str) or not cid
            or record.get("containerId") != cid or not isinstance(started, str)
            or not started or not isinstance(record.get("startedAt"), str)
            or not record["startedAt"].strip()):
        return "untracked"
    return "current" if record["startedAt"] == started else "stale"


def valid_plan(doc, action, *, preparing=False):
    if (action not in ("restart", "reuse") or not isinstance(doc, dict)
            or doc.get("ok") is not True or doc.get("dryRun") is not True or doc.get("resumed") is not False):
        return False
    p = doc.get("plan")
    if not isinstance(p, dict):
        return False
    return (p.get("runtimeAction") == action and p.get("imageAction") == "reuse-selected"
            and p.get("bootSeedAction") == "none" and p.get("resolution") == "complete"
            and not any(p.get(k) for k in ("deployComponents", "recreateReasons", "blockers", "artifactTargets"))
            and all(value in ("inspect", "reuse", "none", None)
                    or (preparing and action == "restart" and key == "locationAction" and value == "converge")
                    for key, value in p.items() if key.endswith("Action")
                    and key not in ("runtimeAction", "imageAction", "bootSeedAction", "protectionAction"))
            and p.get("protectionAction") in ("reconcile", "reuse", "inspect", None))


def read_safe(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
            and info.st_size <= 8 * 1024**2 and path.resolve() == path, "unexpected-file")
    return path.read_bytes()


def digest(b):
    return hashlib.sha256(b).hexdigest()


def read(path):
    return json.loads(read_safe(path))


def private(path):
    path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    require(path.resolve() == path and st.st_uid == 0 and stat.S_ISDIR(st.st_mode)
            and stat.S_IMODE(st.st_mode) == 0o700, "state-permissions")


def atomic(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


@contextmanager
def lock(path, create=False):
    flags = os.O_RDWR | os.O_NOFOLLOW
    fd = os.open(path, flags | (os.O_CREAT if create else 0), 0o600)
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == 0
                and not st.st_mode & 0o022 and path.resolve() == path, "lock-permissions")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def run(*cmd):
    return subprocess.check_output(cmd, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30).strip()


def slots():
    found = {}
    registry = read(HOME / "registry.json")
    require(not registry.get("pending"), "registry-busy")
    for iid, lease in registry["leases"].items():
        name = lease["instance_name"]
        if not name.startswith("phone-"):
            continue
        slot = parse_slot(name[6:])
        require(slot not in found and (HOME / "instances" / iid).parent == HOME / "instances"
                and iid not in (".", "..") and "/" not in iid, "invalid-allocation")
        found[slot] = (iid, lease)
    return found


def observe(slot, binding):
    iid, lease = binding
    d = HOME / "instances" / iid
    require(read(d / "allocation.json") == lease, "lease-changed")
    ids = run("docker", "ps", "-q", "--no-trunc", "--filter", "label=dev.xenoid.instance_id=" + iid).split()
    if not ids:
        return "stopped", None
    require(len(ids) == 1 and re.fullmatch(rb"[0-9a-f]{64}", ids[0]), "container-selection")
    cid = ids[0].decode()
    info, = json.loads(run("docker", "inspect", cid))
    labels = info["Config"]["Labels"]
    require(labels.get("dev.xenoid.owner") == "xenoid" and labels.get("dev.xenoid.instance_id") == iid
            and info["Id"] == cid, "owner-mismatch")
    state = info["State"]
    cp = d / "control-plane-v1.json"
    rec = read(cp) if cp.exists() else None
    return classify(rec, cid, state["StartedAt"], state["Running"] and state["Status"] == "running"), info


def check_idle(slot, binding):
    d = HOME / "instances" / binding[0]
    require(slots().get(slot) == binding, "lease-changed")
    require(not any(os.path.lexists(d / f) for f in PENDING), "pending-operation")
    require(run("systemctl", "show", "xenoid-panel-script@" + slot + ".service",
                "--property=ActiveState", "--value") == b"inactive", "worker-busy")


def approved_graphics(patch, image):
    """Bind the receipt to one exact published CPU manifest and image."""
    require(isinstance(patch, dict) and isinstance(image, str) and image
            and patch.get("baseImageId") == image, "unqualified-selection")
    key, rows = patch.get("patchId"), patch.get("files")
    require(isinstance(key, str) and key in CPU_VULKAN and isinstance(rows, list)
            and len(rows) == 27 and all(isinstance(r, dict) for r in rows), "unqualified-selection")
    # All approved releases use an empty baseImageIds list. Xenoid's
    # canonical manifest includes a trailing newline and excludes its own id.
    manifest = dict(schema="dev.xenoid.rootfs-graphics-patch/v1", baseImageIds=[], files=rows)
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    require(digest((raw + "\n").encode("ascii")) == key, "unqualified-selection")
    drivers = {VULKAN: CPU_VULKAN[key], DRI: YUV_DRI_SHA if key == YUV else DRI_SHA}
    if key == YUV:
        drivers[EGL] = YUV_EGL_SHA
    require({r["path"]: r["sha256"] for r in rows if r["path"] in drivers} == drivers,
            "unqualified-selection")
    return drivers


def verify_drivers(cid, drivers):
    paths = ["/" + name for name in drivers]
    lines = run("docker", "exec", "--user", "0:0", cid, "sha256sum", *paths).splitlines()
    expected = [[sha.encode(), path.encode()] for sha, path in zip(drivers.values(), paths)]
    require([line.split() for line in lines] == expected, "graphics-readback-failed")


def snapshot(slot, binding, expected):
    check_idle(slot, binding)
    state, info = observe(slot, binding)
    require(state == expected, "boot-changed")
    iid, lease = binding
    root = HOME / "instances" / iid
    storage = read(root / "storage.json")
    receipt = root / "graphics-patch/graphics-patch.json"
    drivers = approved_graphics(read(receipt), info["Image"])
    mount, = [v for v in info["Mounts"] if v["Destination"] == "/data"]
    require(mount["Name"] == storage["volumeName"] == lease["volume_name"], "volume-mismatch")
    data = Path(mount["Source"]) / Path(storage["dataImage"]).name
    st = data.lstat()
    require(stat.S_ISREG(st.st_mode), "storage-type")
    cid = info["Id"]
    require(run("docker", "exec", cid, "getprop", "sys.boot_completed") == b"1", "android-starting")
    verify_drivers(cid, drivers)
    touch = json.loads(run("docker", "exec", "--user", "0:0", cid, "/system/bin/xenoid-input", "status"))
    require(all(touch.get(key) is True for key in ("ok", "driverLayer", "directTouch", "persistentDevice")),
            "input-not-ready")
    fixed = [root / name for name in ("allocation.json", "storage.json", "device-identity.json")]
    fixed += [receipt, PROJECT / ".xenoid/instances" / ("phone-" + slot) / "config.json"]
    unchanged = (cid, info["Image"], info["State"]["StartedAt"], info["State"]["Pid"],
                 mount["Name"], st.st_dev, st.st_ino, *(digest(read_safe(p)) for p in fixed))
    return unchanged, fixed + [root / "control-plane-v1.json"]


def archive_hash(path):
    """Hash a private archive without following links or loading it all into memory."""
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
            and stat.S_IMODE(st.st_mode) == 0o600 and st.st_nlink in (1, 2), "unsafe-archive")
    check = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        require(os.path.samestat(st, os.fstat(src.fileno())), "changed-archive")
        for block in iter(lambda: src.read(1024 * 1024), b""):
            check.update(block)
    return st, check.hexdigest()


def preserve_backup(current):
    """The sweep lock and private state directory exclude other writers."""
    try:
        current.lstat()
    except FileNotFoundError:
        return
    before, fingerprint = archive_hash(current)
    saved = current.with_suffix("." + fingerprint + ".tar")
    # A previous attempt may have linked the archive and stopped before the
    # atomic replacement. Only the matching archive can account for that link.
    if before.st_nlink == 1:
        try:
            os.link(current, saved, follow_symlinks=False)
        except FileExistsError:
            pass
    kept, actual = archive_hash(saved)
    now = current.lstat()
    links = 2 if os.path.samestat(now, kept) else 1
    require(actual == fingerprint and os.path.samestat(before, now)
            and now.st_mtime_ns == before.st_mtime_ns and now.st_size == before.st_size
            and now.st_nlink == kept.st_nlink == links, "backup-history-conflict")
    fd = os.open(current.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def backup(slot, sources):
    require(shutil.disk_usage(STATE).free > 128 * 1024**2, "low-disk-space")
    with tempfile.TemporaryDirectory(dir=STATE) as folder:
        archive = Path(folder) / "before.tar"
        manifest = {str(f).lstrip("/"): digest(read_safe(f)) for f in sources}
        with tarfile.open(archive, "x") as out:
            for path in sources:
                out.add(path, arcname=str(path).lstrip("/"), recursive=False)
        with tarfile.open(archive, "r:") as check:
            require(len(check.getmembers()) == len(manifest) and all(
                m.isfile() and digest(check.extractfile(m).read()) == manifest[m.name] for m in check
            ), "backup-mismatch")
        current = STATE / (parse_slot(slot) + ".before.tar")
        preserve_backup(current)
        atomic(current, archive.read_bytes())


def runtime_manager(slot, binding):
    from xenoid.backend import RuntimeManager
    from xenoid.config import InstanceContext, InstanceLease, load_config
    iid, lease = binding
    name = "phone-" + slot
    context = InstanceContext(name, iid, PROJECT, PROJECT / ".xenoid/instances" / name / "config.json",
                              HOME / "instances" / iid, lease["resource_tag"])
    return RuntimeManager(context, load_config(context), InstanceLease.from_dict(lease))


def check_runtime(slot, binding):
    lease = binding[1]
    result = runtime_manager(slot, binding).staged_boot_status()
    require(result.get("ok") is True and not result.get("changed") and not result.get("missingCount"),
            "boot-check-failed")
    target = "127.0.0.1:" + str(lease["host_adb_port"])
    require(run("adb", "-s", target, "shell", "getprop", "sys.boot_completed") == b"1", "adb-not-ready")


def compatible(observation, preparing=False):
    """Require a complete host observation before resolving a restart in Xenoid."""
    runtime = observation["runtime"]
    parts = observation["components"]
    guard = parts["protection"]
    deploy = parts["deploy"]
    return (not observation["artifactTargets"] and runtime["state"] == "running"
            and all(runtime[k] is True for k in (
                "rootfsGraphicsPatchMatches", "rootfsGraphicsImageCompatible", "ownershipValid",
                "integrationIdentityValid", "storageValid", "createSpecMatches", "networkMatches", "volumeMatches"))
            and runtime["storageMigrationRequired"] is False and runtime["bootSeedRequired"] is False
            and guard["replacementRequired"] is False and guard["maintenanceRequired"] is False
            and guard["state"] in ("matching", "drift")
            and parts["graphics"]["ok"] is True and parts["google"]["bindingReady"] is True
            and all(parts[k]["state"] == "matching" for k in ("daemon", "identity", "google"))
            and (all(parts[k]["state"] == "matching" for k in ("location", "proxy", "keybox", "camera"))
                 or (preparing and parts["location"]["host"]["state"] == "active"
                     and parts["location"]["daemon"]["state"] == "pending"
                     and parts["location"]["state"] == "drift"
                     and parts["proxy"]["state"] == "pending"
                     and parts["keybox"]["state"] == parts["camera"]["state"] == "drift"))
            and {"input", "glesRenderer"} <= set(deploy)
            and all(item["state"] == "matching" for item in deploy.values()))


def check_components(slot, fleet, *, preparing=False):
    # Load the same build tools, Python package and isolated Buildx client as
    # Fleet. Otherwise Xenoid cannot resolve the installed artifact versions.
    script = (
        "import runpy,sys; h=runpy.run_path(sys.argv[1]); s=sys.argv[2]; "
        "m=h['runtime_manager'](s,h['slots']()[s]); "
        "sys.exit(0 if h['compatible'](m.observe_convergence(skip_build=True),sys.argv[3]=='1') else 1)"
    )
    require(fleet.prefix[-1] == str(PROJECT / "xenoid"), "unknown-launcher")
    with tempfile.TemporaryDirectory(prefix="xenoid-boot-health-") as tmp:
        env = dict(fleet.environment, PYTHONPATH=str(PROJECT / "src"), BUILDX_CONFIG=tmp)
        proc = subprocess.run([*fleet.prefix[:-1], "python3", "-B", "-c", script,
                               str(Path(__file__).resolve()), slot, str(int(preparing))], env=env, cwd="/root",
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=240)
    require(proc.returncode == 0, "components-not-ready")


def invoke(fleet, slot, dry_run):
    # Hold the same Fleet lock across the plan, the native CLI and readback.
    args = ["up", "--skip-build"]
    if dry_run:
        args.append("--dry-run")
    proc = fleet.call(args, device_id=slot, capture=True)
    require(proc.returncode == 0, "plan-failed" if dry_run else "up-failed")
    doc = json.loads(proc.stdout)
    require(isinstance(doc, dict) and doc.get("ok") is True and not doc.get("resumed"), "incomplete-up")
    return doc


def ensure_transport(slot, binding, observed):
    # A Docker restart may leave the panel without its local daemon route.
    # Ask the Xenoid lease owner to check this exact running incarnation.
    # The pinned backend refuses conflicts and verifies its own readback.
    manager = runtime_manager(slot, binding)
    transport = manager.forward_daemon_port(expected_runtime=(observed[0], observed[3], observed[2]))
    require(transport.get("ok") is True, "management-link-unavailable")
    return manager


def awaiting_bootstrap(manager):
    state = manager.daemon_client(timeout=5).bootstrap_status(timeout=5)
    if state.get("state") == "ready" and state.get("ok") is True:
        return False
    parts = state.get("components") or {}
    require(state.get("state") == "transport_ready"
            and all((parts.get(k) or {}).get("state") == "pending"
                    for k in ("location", "proxy", "keybox", "camera")), "unexpected-bootstrap-state")
    return True


def finish_bootstrap(manager, fleet, slot):
    require(awaiting_bootstrap(manager), "bootstrap-changed")
    # The supported CLI binds the qualified artifacts and the panel's
    # environment. Never bootstrap against an unconfigured Python process.
    proc = fleet.call(["daemon", "ensure"], device_id=slot, capture=True)
    require(proc.returncode == 0, "bootstrap-failed")
    body = json.loads(proc.stdout)
    result = body.get("bootstrap") or {}
    require(body.get("ok") is True and result.get("ok") is True and result.get("ready") is True
            and result.get("transportReady") is True and result.get("controlReady") is True
            and not awaiting_bootstrap(manager), "bootstrap-incomplete")


def repair(slot, binding, key, fleet):
    with ExitStack() as stack:
        for folder in (PANEL / slot, GRAPHICS, HOME / "fleet-locks"):
            require(folder.resolve() == folder, "lock-directory")
        for path in (PANEL / slot / "operation.lock", GRAPHICS / (slot + ".lock"),
                     HOME / "fleet-locks" / ("phone-" + slot + ".lock")):
            stack.enter_context(lock(path))
        before, sources = snapshot(slot, binding, "stale")
        require(boot_key(before[0], before[2]) == key, "boot-changed")
        manager = ensure_transport(slot, binding, before)
        preparing = awaiting_bootstrap(manager)
        require(valid_plan(invoke(fleet, slot, True), "restart", preparing=preparing), "unexpected-plan")
        check_components(slot, fleet, preparing=preparing)
        backup(slot, sources)
        require(snapshot(slot, binding, "stale")[0] == before, "changed-after-plan")
        # Fail closed on an interrupted operation. One attempt per Docker start.
        tried = STATE / (slot + ".attempt")
        atomic(tried, b"pending:" + key.encode())
        if preparing:
            # The daemon is listening but none of its boot components ran.
            # Let Xenoid initialize them, then require a fresh ordinary plan.
            # Only the strict plan can ever reach the real up operation.
            finish_bootstrap(manager, fleet, slot)
            require(valid_plan(invoke(fleet, slot, True), "restart"), "unexpected-plan")
            check_components(slot, fleet)
            require(snapshot(slot, binding, "stale")[0] == before, "changed-after-bootstrap")
        started = invoke(fleet, slot, False)
        result = started.get("plan") or {}
        require(result.get("runtimeAction") == "restart" and result.get("imageAction") == "reuse-selected"
                and not result.get("recreateReasons") and not result.get("deployComponents"), "up-unexpected")
        require(snapshot(slot, binding, "current")[0] == before, "postcondition-failed")
        check_runtime(slot, binding)
        require(valid_plan(invoke(fleet, slot, True), "reuse"), "reuse-not-confirmed")
        require(snapshot(slot, binding, "current")[0] == before, "boot-changed")
        atomic(tried, key.encode())
        return "recovered"


def boot_key(container, started):
    return digest((container + "\n" + started).encode())


def consider(slot, binding, fleet, mode):
    state, info = observe(slot, binding)
    if state not in ("stale", "current"):
        return state
    tried = STATE / (slot + ".attempt")
    if state == "current" and not tried.exists():
        return state
    key = boot_key(info["Id"], info["State"]["StartedAt"])
    marker = read_safe(tried) if tried.exists() else None
    if marker == b"pending:" + key.encode() or (state == "stale" and marker == key.encode()):
        return "needs-review"
    if state == "current" or mode == "check":
        return state
    if mode == "watch":
        seen = STATE / (slot + ".observed")
        if not seen.exists() or read_safe(seen) != key.encode():
            atomic(seen, key.encode())
            return "waiting"
        if time.time() - seen.stat().st_mtime < 60:
            return "waiting"
    return repair(slot, binding, key, fleet)


def scan(mode, selected=None):
    require(os.geteuid() == 0 and Path.home() == Path("/root") and sys.flags.isolated, "environment")
    require(all(digest(read_safe(path)) == pin for path, pin in PINS.items()), "unsupported-host-version")
    os.environ.pop("XENOID_FLEET_UPSTREAM", None)
    os.environ.pop("XENOID_SECOND_INSTANCE", None)
    sys.path.insert(0, str(PROJECT / "src"))
    fleet = runpy.run_path(str(FLEET / "xenoid-fleet"))["Upstream"]()
    items = slots()
    require(selected is None or selected in items, "unknown-slot")
    results = {}
    attempted = False
    for slot in ([selected] if selected else sorted(items, key=int)):
        last = STATE / (slot + ".attempt")
        try:
            if attempted and mode == "watch":
                break
            before = last.stat().st_mtime_ns if last.exists() else None
            try:
                status = consider(slot, items[slot], fleet, mode)
            finally:
                attempted = last.exists() and last.stat().st_mtime_ns != before
        except BlockingIOError:
            status = "busy"
        except Refused as exc:
            status = str(exc)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            status = "check-failed-" + type(exc).__name__
        results[slot] = status
    accepted = {"current", "recovered", "stopped", "untracked"}
    if mode == "watch":
        accepted.update({"busy", "waiting", "worker-busy", "pending-operation", "android-starting"})
    if mode == "repair":
        accepted = {"current", "recovered"}
    return {"ok": all(s in accepted for s in results.values()), "slots": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="compare saved and observed boot records only")
    group.add_argument("--watch", action="store_true", help="one timer tick for stable, stale records")
    group.add_argument("--repair", type=parse_slot, metavar="SLOT", help="check and recover one live instance")
    args = parser.parse_args()
    try:
        if args.check:
            out = scan("check")
        else:
            require(os.geteuid() == 0, "root-required")
            private(STATE)
            with lock(STATE / "sweep.lock", create=True):
                out = scan("repair" if args.repair else "watch", args.repair)
    except Refused as exc:
        out = {"ok": False, "error": str(exc)}
    except Exception as exc:
        out = {"ok": False, "error": type(exc).__name__}
    print(json.dumps(out, sort_keys=True))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
