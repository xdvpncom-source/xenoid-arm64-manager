#!/usr/bin/env python3
"""Install or remove the optional host boot-health timer. No instance mutations."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parent
NAME = "xenoid-boot-health"
SERVICE, TIMER = NAME + ".service", NAME + ".timer"
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin"
SERVICE_TEXT = f"""[Unit]
Description=Xenoid boot health reconciliation
After=docker.service network-online.target

[Service]
Type=oneshot
Environment=HOME=/root
Environment=PATH={PATH}
WorkingDirectory=/root
UMask=0077
ExecStart=/usr/bin/python3 -I -B /opt/xenoid-boot-health/boot_health.py --watch
TimeoutStartSec=3600
""".encode()
TIMER_TEXT = b"""[Unit]
Description=Check Xenoid boot health after startup

[Timer]
OnActiveSec=3min
OnUnitInactiveSec=3min
RandomizedDelaySec=20s
Unit=xenoid-boot-health.service

[Install]
WantedBy=timers.target
"""


def require(ok, code):
    if not ok:
        raise RuntimeError(code)


def ctl(*args):
    result = subprocess.run(
        ["/usr/bin/systemctl", "--no-pager", *args], capture_output=True,
        env={"PATH": PATH, "HOME": "/root", "LANG": "C"}, timeout=90,
        stdin=subprocess.DEVNULL, text=True,
    )
    require(result.returncode == 0, "systemctl_" + args[0] + "_failed")
    return result.stdout


def trusted(path, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    require(kind and st.st_uid == os.geteuid() and not st.st_mode & 0o022, "unsafe_path")


def unit(path, installed):
    fields = "LoadState,ActiveState,FragmentPath,DropInPaths,NeedDaemonReload,UnitFileState,Job"
    raw = ctl("show", path.name, "--property=" + fields)
    d = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    require(d.get("LoadState") == ("loaded" if installed else "not-found")
            and d.get("FragmentPath", "") == (str(path) if installed else "")
            and not d.get("DropInPaths") and d.get("NeedDaemonReload") != "yes"
            and d.get("Job", "") in ("", "0"), "unexpected_unit")
    if installed:
        expected = "enabled" if path.name == TIMER else "static"
        require(d.get("UnitFileState") == expected, "foreign_unit_state")
    state = d.get("ActiveState")
    require(state in ("active", "inactive", "failed", "activating", "deactivating"), "unknown_state")
    require(installed or state == "inactive", "orphan_unit")
    return state


def publish(path, data):
    if isinstance(data, Path):
        path.symlink_to(data)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
        temp.write(data)
        temp.flush()
        os.fchmod(temp.fileno(), 0o644)
        os.fsync(temp.fileno())
        os.link(temp.name, path)


def verify(path, data):
    if isinstance(data, Path):
        require(path.is_symlink() and os.readlink(path) == str(data), "foreign_timer_link")
    else:
        trusted(path)
        require(path.read_bytes() == data, "foreign_or_modified_file")


def apply(action, root=Path("/")):
    source, pin = SOURCE / "boot_health.py", SOURCE / "boot_health.sha256"
    require(not source.is_symlink() and not pin.is_symlink(), "source_symlink")
    code = source.read_bytes()
    digest = hashlib.sha256(code).hexdigest()
    require(pin.read_bytes() in (digest.encode(), (digest + "\n").encode()), "source_digest_mismatch")
    compile(code, str(source), "exec")
    opt, units = root / "opt", root / "etc/systemd/system"
    home, wants = opt / NAME, units / "timers.target.wants"
    service, timer = units / SERVICE, units / TIMER
    link = wants / TIMER
    program = home / source.name
    files = {program: code, service: SERVICE_TEXT, timer: TIMER_TEXT, link: timer}
    for path in (opt, units.parent.parent, units.parent, units):
        trusted(path, True)

    def inspect():
        if os.path.lexists(wants):
            trusted(wants, True)
        installed = os.path.lexists(home)
        if installed:
            trusted(home, True)
            require(list(home.iterdir()) == [program], "unexpected_files")
            for path, data in files.items():
                verify(path, data)
        else:
            require(not any(os.path.lexists(p) for p in files), "unmanaged_files")
        status = unit(service, installed)
        clock = unit(timer, installed)
        require(clock in ("active", "inactive", "failed"), "timer_busy")
        return dict(installed=installed, timer=clock, worker=status, sha256=digest)

    sweep = None
    fd = os.open(opt, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = inspect()
        if action in ("check", "status"):
            return before
        adding = action == "install"
        require(adding or action == "rollback", "invalid_action")
        if adding == before["installed"]:
            require(not adding or before["timer"] == "active", "timer_not_running")
            return dict(before, changed=False)
        busy = ("active", "activating", "deactivating")
        require(before["worker"] not in busy, "worker_busy")
        if not adding:
            # Exclude manual repair even before the first timer tick.
            lock = root / "var/lib" / NAME / "sweep.lock"
            require(lock.resolve() == lock, "unsafe_lock")
            trusted(lock.parent.parent, True)
            lock.parent.mkdir(mode=0o700, exist_ok=True)
            trusted(lock.parent, True)
            require(stat.S_IMODE(lock.parent.stat().st_mode) == 0o700, "unsafe_state")
            sweep = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            trusted(lock)
            try:
                fcntl.flock(sweep, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("worker_busy") from None
        undo = []
        starting = False
        try:
            if adding:
                for directory in (home, wants):
                    if not directory.exists():
                        directory.mkdir(mode=0o755)
                        undo.append(directory.rmdir)
                for path, data in files.items():
                    publish(path, data)
                    undo.append(lambda p=path, d=data: (verify(p, d), p.unlink()))
            else:
                if before["timer"] == "active":
                    ctl("stop", TIMER)
                again = inspect()
                require(again["timer"] != "active" and again["worker"] not in busy, "worker_busy")
                for key, name in (("timer", TIMER), ("worker", SERVICE)):
                    if again[key] == "failed":
                        ctl("reset-failed", name)
                idle = inspect()
                require(idle["timer"] == idle["worker"] == "inactive", "worker_busy")
                for path, data in reversed(files.items()):
                    verify(path, data)
                    path.unlink()
                    undo.append(lambda p=path, d=data: publish(p, d))
                home.rmdir()
                undo.append(lambda: home.mkdir(mode=0o755))
            ctl("daemon-reload")
            if adding:
                inspect()
                starting = True
                ctl("start", TIMER)
            after = inspect()
            require(after["installed"] == adding and (not adding or after["timer"] == "active"),
                    "verification_failed")
            return dict(after, changed=True)
        except Exception:
            if starting:
                if unit(timer, True) == "active":
                    ctl("stop", TIMER)
                require(unit(service, True) not in busy, "worker_busy")
            for restore in reversed(undo):
                restore()
            if undo:
                ctl("daemon-reload")
            if not adding and before["timer"] == "active":
                ctl("start", TIMER)
            raise
    finally:
        if sweep is not None:
            os.close(sweep)
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ("check", "install", "rollback", "status"):
        mode.add_argument("--" + name, action="store_const", const=name, dest="action")
    action = parser.parse_args().action
    try:
        require(os.geteuid() == 0 and sys.version_info >= (3, 10), "requires_root_python310")
        result = apply(action)
    except Exception as exc:
        print(json.dumps(dict(ok=False, action=action, error=str(exc) if type(exc) is RuntimeError else type(exc).__name__)))
        return 1
    print(json.dumps(dict(ok=True, action=action, **result)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
