"""Install a scoped hook on a recognized panel. Keep every jobs.py version for rollback."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
PANEL = Path('/opt/xenoid-fleet-panel/current')
ORIGINAL = '83156325267e01b9948ecf8c45d47234fde1ecbb17b9efe1f27889112e96efb4'
PINS = {
    'graphics_host_bootstrap_v2.py': '459cd625d954a20840892a288fd98a0fd63979ee11b1d6e6f12b2c85f9b10ad7',
    'graphics-bootstrap-release.json': 'c4c40ddf340b310bf3937296e1a3639cc5594dfcc16ee42545275351a5c8c4f4',
    'device_scripts.py': '292da4fb07bad3736b3f9df6509c7f3338350ac186515c0e5e3e0b63bd21ac9b',
    'panel_device_create.py': '4b6636148f20b63104c7e7975b3b72911de2f5e42c57f49e415fe978041739b6',
}
SERVICE = 'xenoid-fleet-control.service'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def verify(path, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    need(kind and st.st_uid == 0 and not st.st_mode & 0o022 and path.resolve() == path, 'untrusted_path')


def read(path):
    verify(path)
    return path.read_bytes()


def sync(folder):
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, raw, switch=False):
    if switch or not os.path.lexists(path):
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=not switch) as out:
            out.write(raw)
            out.flush()
            os.fchmod(out.fileno(), 0o644)
            os.fsync(out.fileno())
            if not switch:
                os.link(out.name, path)
        if switch:
            os.replace(out.name, path)
        sync(path.parent)
    need(read(path) == raw, 'stored_content_mismatch')


def build(original, package, scope):
    need(sha(original) == ORIGINAL, 'unsupported_panel_jobs')
    need(scope is None or type(scope) is int and scope > 0, 'bad_host_selection')
    module = package + f'CANARY = {scope!r}\n'.encode()
    name = 'panel_ds_' + sha(module)
    old = b'from graphics_host_bootstrap_v2 import ensure_graphics_host'
    call = b'ensure_graphics_host(ssh, log, descriptor_sha256='
    need(original.count(old) == 1 and original.count(call) == 2, 'unsupported_call_sites')
    new = original.replace(old, f'from {name} import ensure_graphics_host'.encode())
    new = new.replace(call, b'ensure_graphics_host(host["id"], ssh, log, descriptor_sha256=')
    compile(module, name, 'exec')
    compile(new, 'jobs.py', 'exec')
    return name + '.py', module, new


def status():
    return json.loads(subprocess.check_output(
        ['/usr/local/bin/fleet-control', '--json', 'status'], timeout=20))


def restart():
    subprocess.run(['/usr/bin/systemctl', 'restart', SERVICE], check=True, timeout=120)
    for _ in range(20):
        try:
            if status().get('controller') == 'running':
                return
        except (ValueError, subprocess.SubprocessError):
            pass
        time.sleep(1)
    raise RuntimeError('controller_not_ready')


def apply(panel, action, scope, digest, previous=None):
    target = panel / 'jobs.py'
    for name, pin in PINS.items():
        need(sha(read(panel / name)) == pin, 'unsupported_panel_asset')
    package = read(HERE / 'panel.py')
    need(sha(package) == digest, 'panel_package_changed')
    history = panel / '.panel-ds-history'
    current = read(target)
    original = current if sha(current) == ORIGINAL else read(history / (ORIGINAL + '.py'))
    canary = build(original, package, scope)
    full = build(original, package, None)
    supported = {original, canary[2], full[2]}
    previous_module = None
    if previous:
        need(action == 'canary' and len(previous) == 64 and
             all(c in '0123456789abcdef' for c in previous), 'invalid_previous_package')
        name = 'panel_ds_' + previous + '.py'
        old = read(panel / name)
        end = f'CANARY = {scope!r}\n'.encode()
        need(sha(old) == previous and old.endswith(end), 'previous_scope')
        previous_module = build(original, old[:-len(end)], scope)
        need(current == previous_module[2], 'previous_canary_required')
        supported.add(previous_module[2])
    need(current in supported, 'unexpected_panel_update')
    if current != original and previous_module is None:
        current_module = canary if current == canary[2] else full
        need(read(panel / current_module[0]) == current_module[1], 'installed_module_changed')
    need(status().get('controller') == 'running', 'controller_not_ready')
    if action == 'check':
        return 'original' if current == original else ('canary' if current == canary[2] else 'all')
    next_version = {'canary': canary[2], 'all': full[2], 'restore': original}[action]
    if next_version == current:
        return 'unchanged'
    need(action == 'restore' or (action == 'canary' and (current == original or previous_module))
         or (action == 'all' and current == canary[2]), 'invalid_transition')
    need(not list((panel / '__pycache__').glob('jobs.*.pyc')), 'unexpected_cached_jobs')
    need(status()['active_jobs'] == 0, 'controller_busy')
    history.mkdir(exist_ok=True, mode=0o700)
    verify(history, True)
    for version in (current, next_version):
        publish(history / (sha(version) + '.py'), version)
    sync(panel)
    if action != 'restore':
        name, raw, _ = canary if action == 'canary' else full
        publish(panel / name, raw)
    need(status()['active_jobs'] == 0 and read(target) == current, 'controller_changed')
    try:
        publish(target, next_version, switch=True)
        restart()
        need(read(target) == next_version, 'jobs_readback')
    except BaseException:
        if read(target) == next_version:
            publish(target, current, switch=True)
            restart()
        raise
    return action


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=['check', 'canary', 'all', 'restore'])
    parser.add_argument('--host', type=int, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--previous-canary', help='SHA-256 of an earlier scoped module on this panel')
    args = parser.parse_args()
    need(os.geteuid() == 0, 'root_required')
    root = PANEL.resolve(strict=True)
    verify(root, True)
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = apply(root, args.action, args.host, args.sha256, args.previous_canary)
        print(json.dumps(dict(ok=True, result=result, jobs=sha(read(root / 'jobs.py')))))
    finally:
        os.close(fd)
