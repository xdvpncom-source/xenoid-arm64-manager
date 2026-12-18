"""Install a verified APK job wrapper on one idle Fleet controller.

Run the staged deploy.py with the controller's Python -IB and check, apply or
rollback. Verify the staging directory's SHA256SUMS before invoking this tool.
"""
import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile
import time


STAGE = Path(__file__).resolve().parent
CURRENT = Path('/opt/xenoid-fleet-panel/current')
DATABASE = Path('/var/lib/xenoid-fleet-control/fleet.sqlite3')
SERVICE = 'xenoid-fleet-control.service'
JOBS = '0f964271462bb74172fdf9fa9d582e798aa537cb363df3fc3aea4a9c472c3825'
REPLACEMENT = 'fb94052e9fa8c91db761e44b30de6f9152a5ddf4c88fd241fa4d9ee1eb70d7bd'


def need(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def trusted(path, directory=False, mode=None):
    st = path.lstat()
    kind = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    need(kind and st.st_uid == os.geteuid() and not st.st_mode & 0o022
         and path.resolve(strict=True) == path, 'untrusted_path')
    need(mode is None or stat.S_IMODE(st.st_mode) == mode, 'unexpected_permissions')
    return st


def read(path, pin=None, mode=None):
    before = trusted(path, mode=mode)
    need(before.st_size <= 8 * 1024**2, 'oversize_source')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
        need(os.path.samestat(before, os.fstat(f.fileno())), 'file_changed')
        raw = f.read(before.st_size + 1)
    after = trusted(path, mode=mode)
    need(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns
         and len(raw) == before.st_size, 'file_changed')
    need(pin is None or sha(raw) == pin, 'digest_mismatch')
    return raw


def publish(path, raw, expected=None, mode=0o644):
    """Create immutable files. Only jobs.py may be replaced."""
    if expected is not None or not os.path.lexists(path):
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.apk-recovery-')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw)
                f.flush()
                os.fchmod(fd, mode)
                os.fsync(fd)
            if expected is None:
                os.link(tmp, path)
            else:
                need(path.name == 'jobs.py' and read(path, mode=mode) == expected, 'controller_changed')
                os.replace(tmp, path)
                tmp = None
        finally:
            if tmp is not None:
                os.unlink(tmp)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    need(read(path, mode=mode) == raw, 'stored_content_mismatch')


def render(base):
    trusted(STAGE, directory=True)
    controller = read(STAGE / 'controller.py')
    device = read(STAGE / 'device.py').decode('utf-8')
    compile(device, 'device.py', 'exec')
    module = controller + b'\nDEVICE_SOURCE = ' + repr(device).encode() + b'\n'
    name = 'panel_apk_recovery_' + sha(module)
    compile(module, name + '.py', 'exec')
    patch = STAGE / 'patch.py'
    namespace = {'__name__': 'apk_recovery_patch', '__file__': str(patch)}
    exec(compile(read(patch), str(patch), 'exec'), namespace)
    updated = namespace['patch_jobs'](base, name)
    need(len(updated) != len(base) and name.encode() in updated, 'missing_wrapper')
    compile(updated, 'jobs.py', 'exec')
    return name, module, updated


def busy():
    with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        return bool(db.execute("""
            SELECT EXISTS(SELECT 1 FROM jobs WHERE status IN ('queued', 'running'))
                OR EXISTS(SELECT 1 FROM device_script_runs WHERE phase IS NOT 'done')
                OR EXISTS(SELECT 1 FROM device_script_shared WHERE enabled IS NOT 0)
        """).fetchone()[0])


def control(action):
    subprocess.run(['/usr/bin/systemctl', action, SERVICE], timeout=120, check=True)


def health(panel):
    deadline = time.monotonic() + 30
    while True:
        try:
            subprocess.run(['/usr/sbin/runuser', '-u', 'xenoid-fleetctl', '--',
                            str(panel / 'venv/bin/python'), '-B', '-c',
                            'from control_wire import request; request("apk.list", {})'],
                           cwd=panel, check=True, timeout=8, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            return
        except subprocess.SubprocessError:
            need(time.monotonic() < deadline, 'controller_not_healthy')
            time.sleep(1)


def check_cache(panel, name):
    cache = panel / '__pycache__'
    if os.path.lexists(cache):
        trusted(cache, directory=True)
    for stem in ('jobs', name):
        need(not os.path.lexists(panel / (stem + '.pyc'))
             and not any(cache.glob(stem + '.*.pyc')), 'unexpected_cached_code')


def switch(panel, action):
    jobs = panel / 'jobs.py'
    history = panel / '.apk-recovery-history'
    backup = history / (JOBS + '.before.py')
    if os.path.lexists(history):
        trusted(history, directory=True, mode=0o700)
    read(panel / 'apk_replacement.py', REPLACEMENT)
    original = read(jobs, mode=0o644)
    base = read(backup, JOBS, 0o600) if os.path.lexists(backup) else original
    need(sha(base) == JOBS, 'unsupported_jobs')
    name, module, updated = render(base)
    path = panel / (name + '.py')
    need(original in (base, updated), 'unsupported_jobs')
    if original == updated or os.path.lexists(path):
        read(path, sha(module), 0o644)
    check_cache(panel, name)
    health(panel)
    occupied = busy()
    target = base if action == 'rollback' else updated
    changed = action != 'check' and target != original
    if changed:
        need(not occupied, 'controller_busy')
        if action == 'apply':
            history.mkdir(mode=0o700, exist_ok=True)
            trusted(history, directory=True, mode=0o700)
            publish(backup, base, mode=0o600)
            publish(path, module)
        need(CURRENT.resolve(strict=True) == panel, 'controller_changed')
        need(not busy(), 'controller_busy')
        starting = False
        try:
            # Close admission before checking the final SQLite snapshot.
            control('stop')
            need(not busy(), 'controller_busy')
            need(CURRENT.resolve(strict=True) == panel, 'controller_changed')
            check_cache(panel, name)
            read(panel / 'apk_replacement.py', REPLACEMENT)
            read(backup, JOBS, 0o600)
            read(path, sha(module), 0o644)
            publish(jobs, target, expected=original)
            starting = True
            control('start')
            health(panel)
            need(CURRENT.resolve(strict=True) == panel, 'controller_changed')
            need(read(jobs, mode=0o644) == target, 'jobs_readback')
            read(panel / 'apk_replacement.py', REPLACEMENT)
            read(path, sha(module), 0o644)
        except BaseException:
            if starting:
                need(not busy(), 'recovery_busy')
                control('stop')
            found = read(jobs, mode=0o644)
            need(found in (target, original), 'controller_changed')
            if found == target:
                publish(jobs, original, expected=target)
            control('start')
            health(panel)
            raise
    actual = target if changed else original
    return dict(ok=True, current=actual == updated, changed=changed, healthy=True,
                busy=occupied, jobs=sha(actual), nextJobs=sha(target), module=name)


def deploy(action):
    need(action in ('check', 'apply', 'rollback'), 'bad_action')
    panel = CURRENT.resolve(strict=True)
    before = trusted(panel, directory=True)
    fd = os.open(panel, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        need(os.path.samestat(before, os.fstat(fd)), 'controller_changed')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return switch(panel, action)
    finally:
        os.close(fd)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=['check', 'apply', 'rollback'])
    need(os.geteuid() == 0, 'root_required')
    print(json.dumps(deploy(parser.parse_args().action)))
