"""Install a verified manual Start readiness hook on one idle Fleet controller.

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
CONTROLLER = 'b73cff2ab3ac6b8020a33f4e3035cba7f674bc2fd21b726c6848be321ae354db'
UI = 'ab50279ac8f5f19c22493fbb5f3f822ccefe75d86927ee1eaeb79c7e2deb6e76'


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
    """Create immutable files. Replace only byte-verified controller or UI sources."""
    if expected is not None or not os.path.lexists(path):
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.start-readiness-')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw)
                f.flush()
                os.fchmod(fd, mode)
                os.fsync(fd)
            if expected is None:
                os.link(tmp, path)
            else:
                need(path.name in ('device_scripts.py', 'device-scripts.js')
                     and read(path, mode=mode) == expected, 'controller_changed')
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
    name = 'panel_start_readiness_' + sha(module)
    compile(module, name + '.py', 'exec')
    patch = STAGE / 'patch.py'
    namespace = {'__name__': 'start_readiness_patch', '__file__': str(patch)}
    exec(compile(read(patch), str(patch), 'exec'), namespace)
    controller = namespace['patch_controller'](base[0], name)
    ui = namespace['patch_ui'](base[1])
    need(name.encode() in controller and len(controller) != len(base[0]), 'missing_wrapper')
    compile(controller, 'device_scripts.py', 'exec')
    need(ui != base[1] and ui.decode('utf-8').strip() and b'\x00' not in ui, 'invalid_ui')
    return name, module, (controller, ui)


def busy():
    with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        return bool(db.execute("""
            SELECT EXISTS(SELECT 1 FROM jobs WHERE status IN ('queued', 'running'))
                OR EXISTS(SELECT 1 FROM device_script_runs WHERE phase IS NOT 'done')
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
    for stem in ('device_scripts', name):
        need(not os.path.lexists(panel / (stem + '.pyc'))
             and not any(cache.glob(stem + '.*.pyc')), 'unexpected_cached_code')


def switch(panel, action):
    trusted(panel / 'static', directory=True)
    paths = (panel / 'device_scripts.py', panel / 'static/device-scripts.js')
    history = panel / '.start-readiness-history'
    backups = tuple(history / (p.name + '.before') for p in paths)
    if os.path.lexists(history):
        trusted(history, directory=True, mode=0o700)

    def contents():
        return tuple(read(p, mode=0o644) for p in paths)

    original = contents()
    base = tuple(read(p, pin, 0o600) if os.path.lexists(p) else raw
                 for p, pin, raw in zip(backups, (CONTROLLER, UI), original))
    need(tuple(map(sha, base)) == (CONTROLLER, UI), 'unsupported_panel')
    name, module, updated = render(base)
    path = panel / (name + '.py')
    # The only intermediate state exposed during either switch is the new
    # backend with the old UI. Recover it only with both verified backups.
    partial = (updated[0], base[1])
    need(original in (base, partial, updated), 'unsupported_panel')
    if original != base:
        need(all(p.exists() for p in backups), 'missing_history')
    if original != base or os.path.lexists(path):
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
            for backup, raw in zip(backups, base):
                publish(backup, raw, mode=0o600)
            publish(path, module)
        need(CURRENT.resolve(strict=True) == panel, 'controller_changed')
        need(not busy(), 'controller_busy')

        def replace(i):
            if target[i] != original[i]:
                publish(paths[i], target[i], expected=original[i])

        starting = False
        try:
            control('stop')
            need(not busy(), 'controller_busy')
            need(CURRENT.resolve(strict=True) == panel and contents() == original, 'controller_changed')
            check_cache(panel, name)
            for backup, pin in zip(backups, (CONTROLLER, UI)):
                read(backup, pin, 0o600)
            read(path, sha(module), 0o644)
            if action == 'rollback':
                replace(1)
            replace(0)
            starting = True
            control('start')
            health(panel)
            need(CURRENT.resolve(strict=True) == panel, 'controller_changed')
            read(path, sha(module), 0o644)
            if action == 'apply':
                replace(1)
            need(contents() == target, 'panel_readback')
        except BaseException:
            if starting:
                need(not busy(), 'recovery_busy')
                control('stop')
                if busy():
                    control('start')
                    health(panel)
                    raise RuntimeError('recovery_busy')
            found = contents()
            need(found in (original, partial, target), 'controller_changed')
            for i in ((1, 0) if action == 'apply' else (0, 1)):
                if found[i] != original[i]:
                    publish(paths[i], original[i], expected=found[i])
            control('start')
            health(panel)
            raise
    actual = target if changed else original
    return dict(ok=True, current=actual == updated, partial=actual == partial, changed=changed,
                healthy=True, busy=occupied, module=name, controller=sha(actual[0]), ui=sha(actual[1]),
                nextController=sha(target[0]), nextUi=sha(target[1]))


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
