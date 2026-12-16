"""Check, enable or restore a staged cache hook on the local Fleet controller.

Run the staged copy with the controller's Python -IB and --sha256 PANEL_SHA256.
Each enable keeps the exact previous jobs.py, including the previous cache
hook if present. Restore uses the private history even if the package is gone.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
import types


STAGE = Path(__file__).resolve().parent
PANEL = Path('/opt/xenoid-fleet-panel/current')
SERVICE = 'xenoid-fleet-control.service'
PATCH_SHA = 'dfa2488e015fa68c9fd3bee4efb6fbb08aa4c41a062dd8883617659dc1c62b09'
DS = '80517ca8a27fe69e18d9e504b5209c713d4522d12037512a8547ce2fcccf5050'
PINS = {
    'panel_ds_' + DS + '.py': DS,
    'graphics_host_bootstrap_v2.py': '459cd625d954a20840892a288fd98a0fd63979ee11b1d6e6f12b2c85f9b10ad7',
    'graphics-bootstrap-release.json': 'c4c40ddf340b310bf3937296e1a3639cc5594dfcc16ee42545275351a5c8c4f4',
    'device_scripts.py': '292da4fb07bad3736b3f9df6509c7f3338350ac186515c0e5e3e0b63bd21ac9b',
    'panel_device_create.py': '4b6636148f20b63104c7e7975b3b72911de2f5e42c57f49e415fe978041739b6',
}


def need(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def trusted(path, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    need(kind and st.st_uid == os.geteuid() and not st.st_mode & 0o022 and
         path.resolve(strict=True) == path, 'untrusted_path')
    return st


def read(path, pin=None):
    before = trusted(path)
    need(before.st_size <= 8 * 1024**2, 'oversize_source')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
        need(os.path.samestat(before, os.fstat(f.fileno())), 'file_changed')
        data = f.read(before.st_size + 1)
    after = trusted(path)
    need(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns
         and len(data) == before.st_size, 'file_changed')
    need(pin is None or sha(data) == pin, 'digest_mismatch')
    return data


def load(name, pin):
    path = STAGE / name
    raw = read(path, pin)
    module = types.ModuleType(path.stem)
    module.__file__ = str(path)
    exec(compile(raw, str(path), 'exec'), vars(module))
    return module, raw


def sync(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, raw, *, expected=None, private=False):
    """Create immutable files. Replace only a byte-verified jobs.py."""
    if expected is not None or not os.path.lexists(path):
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.prebuilt-')
        try:
            with os.fdopen(fd, 'wb') as out:
                out.write(raw)
                out.flush()
                os.fchmod(fd, 0o600 if private else 0o644)
                os.fsync(fd)
            if expected is None:
                os.link(tmp, path)
            else:
                need(path.name == 'jobs.py' and read(path) == expected, 'controller_changed')
                os.replace(tmp, path)
                tmp = None
        finally:
            if tmp is not None:
                os.unlink(tmp)
        sync(path.parent)
    need(read(path) == raw, 'stored_content_mismatch')


def status():
    state = json.loads(subprocess.check_output(
        ['/usr/local/bin/fleet-control', '--json', 'status'], timeout=20))
    need(state.get('controller') == 'running' and type(state.get('active_jobs')) is int
         and state['active_jobs'] >= 0, 'controller_not_ready')
    return state['active_jobs']


def restart():
    subprocess.run(['/usr/bin/systemctl', 'restart', SERVICE], check=True, timeout=120)
    for _ in range(20):
        try:
            status()
            return
        except (RuntimeError, ValueError, subprocess.SubprocessError):
            time.sleep(1)
    raise RuntimeError('controller_not_ready')


def identify(panel, history, patch, jobs):
    """Recognize only pinned bases or exact renderings of the pinned DS source."""
    if sha(jobs) in patch.HAL_VERSIONS:
        for digest in re.findall(rb'from panel_hal_([0-9a-f]{64}) import', jobs):
            read(panel / ('panel_hal_' + digest.decode() + '.py'), digest.decode())
        jobs = patch.HAL_BLOCK.sub(b'', jobs, count=1)
    if sha(jobs) == patch.DS_ONLY:
        return jobs, None
    pins = set(re.findall(rb'from panel_prebuilt_([0-9a-f]{64}) import', jobs))
    need(len(pins) == 1, 'unsupported_panel_jobs')
    active = pins.pop().decode('ascii')
    base = read(history / 'ds.py', patch.DS_ONLY)
    client = read(panel / ('panel_prebuilt_' + active + '.py'), active)
    need(patch.render(base, client)[1] == jobs or patch.render(base, client, pre_capacity=True)[1] == jobs
         or patch.render(base, client, legacy=True)[1] == jobs, 'unexpected_panel_update')
    return base, active


def switch(panel, action, digest):
    trusted(STAGE, True)
    patch, _ = load('patch_panel.py', PATCH_SHA)
    for name, pin in PINS.items():
        read(panel / name, pin)
    history = panel / '.prebuilt-history'
    if os.path.lexists(history):
        need(stat.S_IMODE(trusted(history, True).st_mode) == 0o700, 'history_permissions')
    target = panel / 'jobs.py'
    current = read(target)
    base, active = identify(panel, history, patch, current)
    previous = history / (digest + '.before.py')
    adapter_backup = history / (digest + '.adapter.before.py')
    if os.path.lexists(adapter_backup):
        previous = adapter_backup
    state = 'enabled' if active == digest else ('previous' if active else 'original')
    if action == 'restore':
        next_jobs = current
        if active:
            saved = read(previous)
            if active == digest:
                identify(panel, history, patch, saved)
                next_jobs = saved
            else:
                need(saved == current, 'different_client_enabled')
    else:
        client, raw = load('panel.py', digest)
        name, next_jobs = patch.render(base, raw)
        client.verify_assets()
        if active == digest:
            identify(panel, history, patch, read(previous))
            if current != next_jobs:
                # The earlier hook may already use the same client. Preserve
                # its original backup and restore its exact job implementation.
                previous = adapter_backup
                state = 'previous'
    busy = status()
    if action == 'check' or next_jobs == current:
        return dict(state=state, changed=False, active_jobs=busy, jobs=sha(current), expected=sha(next_jobs))
    need(busy == 0, 'controller_busy')
    need(not list((panel / '__pycache__').glob('jobs.*.pyc')), 'unexpected_cached_jobs')
    if action == 'enable':
        history.mkdir(mode=0o700, exist_ok=True)
        trusted(history, True)
        publish(history / 'ds.py', base, private=True)
        publish(previous, current, private=True)
        publish(panel / name, raw)
        sync(panel)
    need(status() == 0, 'controller_busy')
    attempted = False
    try:
        publish(target, next_jobs, expected=current)
        need(status() == 0, 'controller_busy')
        attempted = True
        restart()
        need(read(target) == next_jobs, 'jobs_readback')
        identify(panel, history, patch, next_jobs)
        if action == 'enable':
            client.verify_assets()
    except BaseException:
        if read(target) == next_jobs:
            publish(target, current, expected=next_jobs)
            if attempted:
                restart()
        raise
    return dict(state='enabled' if action == 'enable' else 'restored', changed=True,
                previous=sha(current), jobs=sha(next_jobs))


def apply(panel, action, digest):
    need(action in ('check', 'enable', 'restore') and re.fullmatch('[a-f0-9]{64}', digest),
         'bad_arguments')
    before = trusted(panel, True)
    fd = os.open(panel, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        need(os.path.samestat(before, os.fstat(fd)), 'controller_changed')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return switch(panel, action, digest)
    finally:
        os.close(fd)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=['check', 'enable', 'restore'])
    parser.add_argument('--sha256', required=True)
    args = parser.parse_args()
    need(os.geteuid() == 0, 'root_required')
    print(json.dumps(dict(ok=True, **apply(PANEL.resolve(strict=True), args.action, args.sha256))))
