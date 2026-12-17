"""Upgrade the exact prebuilt controller, with a reversible, idle-only switch."""
import argparse
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import runpy
import stat
import tempfile

ROOT = Path(__file__).resolve().parent
PANEL = Path('/opt/xenoid-fleet-panel/current')
PREBUILT = PANEL.parent / 'prebuilt-6d9219477df9'
DEPLOY = '4f7ba7b91f9ce51660072f76976ab3e33b0be4b62cad05e77fca8f704c8b02b3'
LEGACY = '09cad85eaa34199e28d3e8ae0486c239b49a45d42bf230d7b857ba3da8c1ef2c'
JOBS = 'f9d174ccbd9bfac5968bae87b8c2f8c2c2282874f07a219a5a0df078ae409928'
SCRIPTS = '292da4fb07bad3736b3f9df6509c7f3338350ac186515c0e5e3e0b63bd21ac9b'
V4 = 'e2134b4c17fab5428bd7eba000ec8401e344b6bf72be51d3fc2b025321f0a8cb'
READER = '7ac5e52891cf3de978bc7e6f032a1d8792168ce18d97ed4c7b7f5abaff5e36d6'


def need(value, reason):
    if not value:
        raise RuntimeError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def once(data, old, new, count=1):
    need(data.count(old) == count, 'unexpected_panel_call_site')
    return data.replace(old, new)


def jobs_for(raw, pin):
    need(sha(raw) == JOBS, 'unsupported_jobs')
    old = ('from panel_prebuilt_' + LEGACY + ' import ').encode()
    client = ('from panel_capacity_' + pin + ' import ').encode()
    raw = once(raw, old + b'ensure_graphics_host\n',
               client + b'ensure_graphics_host, auto_capacity, updated as capacity_updated\n')
    raw = once(raw, old + b'prepare as prepare_prebuilt\n',
               client + b'prepare as prepare_prebuilt\n', 2)
    raw = once(raw, b'count = min(recommended, 100) if requested == "auto" else requested',
               b'count = auto_capacity(ssh, report) if requested == "auto" else requested')
    raw = once(raw, b'if prebuilt else PANEL_DEVICE_CREATE)',
               b'if prebuilt or capacity_updated(ssh) else PANEL_DEVICE_CREATE)')
    compile(raw, 'jobs.py', 'exec')
    return raw


def reader_for(raw, reader):
    need(sha(raw) == SCRIPTS and sha(reader) == READER, 'unsupported_scripts')
    nodes = [n for n in ast.parse(raw).body if isinstance(n, ast.Assign)
             and isinstance(n.targets[0], ast.Name) and n.targets[0].id == 'INSTALL']
    need(len(nodes) == 1, 'reader_install')
    value = ast.literal_eval(nodes[0].value)
    old = reader[:reader.rindex(b'\nFUNCTIONAL_FAMILIES = ')]
    need(sha(old) == V4 and value.count(old.decode()) == 1, 'unknown_reader')
    new = value.replace(old.decode(), reader.decode())
    data = once(raw, b'INSTALL = ' + repr(value).encode(), b'INSTALL = ' + repr(new).encode())
    compile(data, 'device_scripts.py', 'exec')
    return data


def write(target, old, data, api):
    need(target.name in ('jobs.py', 'device_scripts.py'), 'panel_path')
    st = api['trusted'](target)
    fd, path = tempfile.mkstemp(dir=target.parent, prefix='.capacity-')
    try:
        with os.fdopen(fd, 'wb') as f:
            os.fchmod(fd, stat.S_IMODE(st.st_mode))
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        need(api['read'](target) == old, 'panel_changed')
        os.replace(path, target)
        api['sync'](target.parent)
    finally:
        if os.path.lexists(path):
            os.unlink(path)


def deploy(action, pin, previous=None):
    need(os.geteuid() == 0, 'root_required')
    helper = PREBUILT / 'deploy.py'
    need(helper.resolve() == helper and sha(helper.read_bytes()) == DEPLOY, 'previous_deployer_pin')
    api = runpy.run_path(str(helper))
    read, publish = api['read'], api['publish']
    panel = PANEL.resolve(strict=True)
    for folder in (ROOT, PREBUILT, panel):
        api['trusted'](folder, directory=True)
    read(panel / ('panel_prebuilt_' + LEGACY + '.py'), LEGACY)
    client = read(ROOT / 'panel.py', pin)
    compile(client, 'capacity_client', 'exec')
    reader = read(ROOT / 'reader.py', READER)
    files = [panel / 'device_scripts.py', panel / 'jobs.py']
    current = [read(p) for p in files]
    base = ROOT if previous is None else previous.resolve(strict=True)
    api['trusted'](base, directory=True)
    old = [value if sha(value) == expected else read(base / (path.name + '.before'), expected)
           for path, value, expected in zip(files, current, [SCRIPTS, JOBS])]
    new = [reader_for(old[0], reader), jobs_for(old[1], pin)]
    if previous is None:
        need(all(got in (a, b) for got, a, b in zip(current, old, new)), 'unrecognized_deployment')
    else:
        # A reviewed client-only revision can reuse the same pinned reader.
        prior = '8617db5f13ccd62e9e6c7237bae191004c0fa99c9bec5626fa13441c11bddc48'
        need(action != 'rollback' and current == [new[0], jobs_for(old[1], prior)], 'prior_client')
        read(panel / ('panel_capacity_' + prior + '.py'), prior)
        read(base / 'panel.py', prior)
    module = panel / ('panel_capacity_' + pin + '.py')
    if current[1] == new[1]:
        read(module, pin)
    target = old if action == 'rollback' else new
    busy = api['status']()
    if action == 'check' or current == target:
        return dict(ok=True, activeJobs=busy, changed=False, current=current == new,
                    jobs=sha(current[1]), scripts=sha(current[0]), nextJobs=sha(target[1]))
    need(busy == 0, 'controller_busy')
    for path, data in zip(files, old):
        publish(ROOT / (path.name + '.before'), data, private=True)
    if action == 'install':
        publish(module, client)
    need(api['status']() == 0, 'controller_busy')
    order = [0, 1] if action == 'install' else [1, 0]
    try:
        for i in order:
            if current[i] != target[i]:
                write(files[i], current[i], target[i], api)
        need([read(p) for p in files] == target, 'deploy_readback')
        api['restart']()
    except Exception:
        for i in reversed(order):
            if read(files[i]) == target[i] and current[i] != target[i]:
                write(files[i], target[i], current[i], api)
        api['restart']()
        raise
    return dict(ok=True, changed=True, current=target == new,
                jobs=sha(target[1]), scripts=sha(target[0]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'install', 'rollback'])
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--previous', type=Path)
    args = parser.parse_args()
    with os.fdopen(os.open(PANEL.parent / '.proxy-capacity.lock',
                           os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'wb') as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        print(json.dumps(deploy(args.action, args.sha256, args.previous)))
