"""Panel pre-create check for the Mesa YUV default and its CPU Vulkan DS parent.

Runs via the panel's authenticated root channel. The wrapper supplies only
the pinned public inputs. Never call device creation from this program.
"""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

HOME = Path('/opt/xenoid-fleet')
NATIVE = '6c9d44264a34988de42a048ddb921fb4fc6b5ee1ceab6e1abca7a4324c584ee6'
SDK = '166fbaa638c48bb14335bef8abd2790c03c5e5b88724ce43d5bb1f9baf605427'
WORKER = '73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356'
DS = 'e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf'
YUV = '0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2'
GENERATIONS = {'ds': DS, 'yuv': YUV}
FLEET = 'aa60d00c5eb1a076da171bd84abb917afb2e8f7ae44db27b0c7d6b66f321142a'
PINS = {
    'panel-bootstrap/noble.py': '0e51174e2e2e2a4e91615e933b19b40d5fc61506cf79cd85508b4428813ba2ba',
    'entry.sh': '563fe0953e0ec983a1588c2ac7f798ae709d5a0c3a12b675a5b2278639169e54',
    'boot-health/install.py': '6e90d19bbab74453417490a03e3d661f800ad3dc736b443866876bd78f1a734a',
    'boot-health/boot_health.py': 'a0d0fbfb9722b2d44043bd54166f600401624a7984e4a882d06c5dde35463c13',
    'boot-health/boot_health.sha256': '23b7f03b19103af1d8026e9c4e7f3d7c8f706c8503427cfc77b6959558551d55',
    'model-ram/install.py': '18ad02b37db2e88d58d50cac0a763e956367b901618c927c08d91ca8c75ead6e',
    'model-ram/xenoid-model-ram': '976b3a60377f329d770840ec88e8360b9c37eec99c6fef6329ad65e145bc0864',
}
ENV = {'HOME': '/root', 'LANG': 'C', 'PATH': '/usr/sbin:/usr/bin:/sbin:/bin',
       'GIT_OPTIONAL_LOCKS': '0', 'PYTHONDONTWRITEBYTECODE': '1'}


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path, pin=None, limit=16*1024**2, mode=None):
    need(path.resolve() == path, 'unexpected_link')
    try:
        info = path.lstat()
        need(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
             and not info.st_mode & 0o022 and info.st_nlink == 1
             and info.st_size <= limit, 'unsafe_file')
        need(mode is None or stat.S_IMODE(info.st_mode) == mode, 'unexpected_mode')
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
            data = f.read(limit + 1)
            need(os.path.samestat(info, os.fstat(f.fileno())) and len(data) == info.st_size
                 and path.lstat().st_ctime_ns == info.st_ctime_ns, 'changed_file')
    except OSError as exc:
        raise RuntimeError('unreadable_file') from exc
    need(pin is None or sha(data) == pin, 'digest_mismatch')
    return data


def git(upstream, *args):
    return subprocess.check_output(['/usr/bin/git', '-C', str(upstream), *args],
                                   env=ENV, timeout=60, stderr=subprocess.PIPE)


def verify_tree(upstream, manifest):
    need(git(upstream, 'rev-parse', 'HEAD').decode().strip() == manifest['upstream_revision'],
         'base_revision_changed')
    rows = manifest['files']
    paths = {r['path'] for r in rows}
    need(len(paths) == len(rows) == 128, 'native_count')
    changed = set(git(upstream, 'diff', '--name-only', '-z', 'HEAD', '--').decode().split('\0')) - {''}
    generated = 'native/xenoid-proxy-sandbox/xenoid-proxy-sandbox'
    need(not changed - paths - {generated}, 'undeclared_tracked_edit')
    if generated in changed:
        data = read(upstream / generated, limit=64*1024**2)
        need(data[:6] == b'\x7fELF\x02\x01' and data[18:20] == b'\xb7\x00', 'generated_binary')
    for row in rows:
        path = Path(row['path'])
        need(not path.is_absolute() and '..' not in path.parts and path.as_posix() == row['path']
             and row['mode'] in ('0644', '0755') and type(row['bytes']) is int
             and 0 <= row['bytes'] <= 16*1024**2 and isinstance(row['sha256'], str)
             and re.fullmatch('[a-f0-9]{64}', row['sha256']), 'native_path')
        data = read(upstream / path, row['sha256'], row['bytes'], int(row['mode'], 8))
        need(len(data) == row['bytes'], 'native_size')


def verify_readers(folder):
    # A committed graphics selection can precede the v4 service restore.
    # Older, manually provisioned hosts may have neither receipt.
    plan = folder / 'reader-plan.json'
    done = folder / 'complete.json'
    if os.path.lexists(plan) or os.path.lexists(done):
        need(os.path.lexists(plan) and os.path.lexists(done), 'reader_recovery_required')
        digest = sha(read(plan, limit=131072))
        receipt = json.loads(read(done, limit=131072))
        need(isinstance(receipt, dict) and receipt.get('readerPlanSha256') == digest,
             'reader_recovery_required')


def verify_sources():
    verify_readers(HOME / 'functional-successor-default')
    base = HOME / 'panel-scripts'
    package = HOME / 'graphics-addon-overlays' / NATIVE
    sdk = HOME / 'sdk-compat-overlays' / SDK
    native = json.loads(read(package / 'native-manifest.json', NATIVE, 1024**2, 0o600))
    need(json.loads(read(base / '.graphics-addon-overlay.json', mode=0o600)) == {
        'schema': 'dev.xenoid.manager-graphics-overlay/v1', 'nativeManifestSha256': NATIVE},
        'graphics_pointer')
    need(json.loads(read(base / '.sdk-compat-overlay.json', mode=0o600)) == {
        'schema': 'dev.xenoid.manager-sdk-compat-overlay/v1', 'manifestSha256': SDK}, 'sdk_pointer')
    read(sdk / 'manifest.json', SDK, mode=0o600)
    for folder in (sdk, base):
        read(folder / 'script_host.py', WORKER, mode=0o755)
    for field in ('rootfs_graphics_addon', 'rootfs_graphics_host_memory_addon'):
        row = native[field]
        for folder in (package, base):
            read(folder / Path(row['path']).name, row['sha256'], row['bytes'], int(row['mode'], 8))
    root = HOME / 'upstream'
    journal = json.loads(read(root / '.xenoid/native-source-bundles' / NATIVE / 'journal.json'))
    need(journal['manifest_sha256'] == NATIVE and journal['complete'] is True
         and len(journal['completed']) == 128
         and set(journal['completed']) == {row['path'] for row in native['files']}, 'native_journal')
    verify_tree(root, native)


def verify_fields(value, required, reason):
    need(isinstance(value, dict) and all(type(value.get(k)) is type(v) and value[k] == v
                                         for k, v in required.items()), reason)


def verify_status(value, default='ds'):
    need(default in GENERATIONS, 'invalid_default')
    count = value.get('stoppedInheritors') if isinstance(value, dict) else None
    need(type(count) is int and count >= 0, default + '_inheritance')
    required = dict(ok=True, patchId=GENERATIONS[default], default=default, phase='complete', staged=True,
                    changed=False, existingInstancesChanged=False, rollbackAvailable=True,
                    futureInstancesOnly=(count == 0), stoppedDefaultSelectionsChanged=0,
                    stoppedInheritors=count)
    verify_fields(value, required, default + '_not_ready')


def run(args, stage):
    # Retry only a known failed lock acquisition, before any write.
    # An ambiguous response or a failure inside a transition is final.
    transition = stage in ('yuv_stage', 'yuv_select')
    for delay in ((1, 2, 3) * 7 + (None,) if transition else (None,)):
        proc = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=1800, env=ENV)
        lines = proc.stdout.strip().splitlines()
        need(lines and len(proc.stdout) <= 2*1024**2, stage + '_output')
        result = json.loads(lines[-1])
        need(isinstance(result, dict), stage + '_shape')
        if (delay is None or proc.returncode != 1 or result.get('ok') is not False
                or result.get('error') != 'busy'
                or result.get('lockScope') not in ('running', 'stopped', 'install')):
            break
        time.sleep(delay)
    reason = result.get('error')
    if not isinstance(reason, str) or not re.fullmatch('[a-zA-Z0-9_-]{1,80}', reason):
        reason = 'failed'
    need(proc.returncode == 0 and result.get('ok', True) is True, stage + '_' + reason)
    return result


def default_status(entry, stage):
    # The published reader takes nonblocking locks. A normal background
    # inspection can briefly own one. Never repeat an installer or ignore drift.
    default, _, action = stage.partition('_')
    need(default in GENERATIONS and action in ('status', 'readback'), 'invalid_status_stage')
    for delay in (1, 2, 3) * 7 + (None,):
        try:
            result = run(entry + ['--status-' + default + '-default'], stage)
            verify_status(result, default)
            return result['stoppedInheritors']
        except RuntimeError as exc:
            if delay is None or str(exc) != stage + '_busy':
                raise
            time.sleep(delay)


def ds_status(entry, stage):
    """Keep the original DS-only status interface for historical checks."""
    need(stage in ('ds_status', 'ds_readback'), 'invalid_status_stage')
    return default_status(entry, stage)


def sync_dir(folder):
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def cache(assets):
    need(set(assets) == set(PINS), 'package_members')
    space = os.statvfs(HOME)
    need(space.f_bavail * space.f_frsize > 64*1024**2 + sum(map(len, assets.values())), 'cache_space')
    key = sha(json.dumps(PINS, sort_keys=True).encode())
    root = HOME / 'graphics-bootstrap' / key
    for folder in (root.parent, root, root / 'boot-health', root / 'model-ram', root / 'panel-bootstrap'):
        folder.mkdir(exist_ok=True, mode=0o700)
        st = folder.lstat()
        need(folder.resolve() == folder and stat.S_ISDIR(st.st_mode) and st.st_uid == 0
             and stat.S_IMODE(st.st_mode) == 0o700, 'cache_directory')
    for name, pin in PINS.items():
        path = root / name
        raw = base64.b64decode(assets[name], validate=True)
        need(sha(raw) == pin, 'package_changed')
        if not os.path.lexists(path):
            with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
                tmp.write(raw)
                tmp.flush()
                os.fsync(tmp.fileno())
                os.link(tmp.name, path)
            sync_dir(path.parent)
        read(path, pin, len(raw), 0o600)
    for folder in (root, root.parent, HOME):
        sync_dir(folder)
    return root


def verify_fresh(home, state):
    """Only permit initial installation on an unregistered, empty base."""
    for folder in (state, home / 'upstream/.xenoid'):
        if os.path.lexists(folder):
            need(folder.resolve() == folder and folder.is_dir(), 'ambiguous_state')
        instances = folder / 'instances'
        if os.path.lexists(instances):
            need(instances.resolve() == instances and instances.is_dir() and not any(instances.iterdir()),
                 'existing_instances')
    registry = state / 'registry.json'
    if os.path.lexists(registry):
        doc = json.loads(read(registry))
        need(doc.get('leases') == {} and not doc.get('pending'), 'existing_leases')
    need(not any(os.path.lexists(home / x) for x in (
        'functional-source-history', 'panel-scripts/.graphics-addon-overlay.json',
        'panel-scripts/.sdk-compat-overlay.json', 'functional-cpu-vulkan-ds', 'functional-mesa-yuv',
        'functional-cpu-pair', 'functional-cpu-vulkan-v2', 'functional-successor-default',
        'upstream/.xenoid/imports/rootfs-graphics-default.json')), 'incomplete_host')


def select_yuv(entry):
    # Never delegate recovery or opt stopped inheritors into a default change.
    for action, default in (('stage', 'ds'), ('select', 'yuv')):
        name = 'yuv_' + action
        result = run(entry + ['--' + action + '-yuv-default'], name)
        expected = dict(ok=True, staged=True, default=default, patchId=GENERATIONS[default],
                        existingInstancesChanged=False, futureInstancesOnly=True,
                        stoppedDefaultSelectionsChanged=0, stoppedInheritors=0)
        if action == 'stage':
            expected.update(phase='initial', rollbackAvailable=False)
        else:
            expected.update(phase='complete', rollbackAvailable=True)
        verify_fields(result, expected, name + '_unconfirmed')
        need(type(result.get('changed')) is bool, name + '_unconfirmed')


def prepare(root, check):
    entry = ['/bin/bash', str(root / 'entry.sh')]
    python = ['/usr/bin/python3', '-I', '-B']
    boot = python + [str(root / 'boot-health/install.py')]
    ram = python + [str(root / 'model-ram/install.py')]
    read(HOME / 'xenoid-fleet', FLEET)
    # A missing receipt on a populated host must never trigger reinstallation.
    ds_journal = HOME / 'functional-cpu-vulkan-ds/state.json'
    yuv_journal = HOME / 'functional-mesa-yuv/state.json'
    if not os.path.lexists(ds_journal):
        need(not check, 'missing_ds_receipt')
        verify_fresh(HOME, Path('/root/.xenoid'))
        run(entry + ['--install-only'], 'yuv_install')
        need(os.path.lexists(ds_journal) and os.path.lexists(yuv_journal), 'missing_install_receipt')
    verify_sources()
    registry = Path('/root/.xenoid/registry.json')
    before = sha(read(registry)) if os.path.lexists(registry) else None
    default = 'yuv' if os.path.lexists(yuv_journal) else 'ds'
    inherited = default_status(entry, default + '_status')
    need(not inherited or before is not None, 'missing_registry')
    upgrade = default == 'ds' and not check
    need(not upgrade or not inherited, 'explicit_stopped_inheritance_required')
    ram_check = run(ram + ['--check'], 'ram_check')
    installed = Path('/opt/xenoid-boot-health/boot_health.py')
    old = sha(read(installed)) if os.path.lexists(installed) else None
    if old is not None:
        seen = run(python + [str(root / 'boot-health/boot_health.py'), '--check'], 'boot_inventory')
        need(seen.get('ok') is True and isinstance(seen.get('slots'), dict)
             and all(v in ('current', 'stopped') for v in seen['slots'].values()), 'boot_records_unconfirmed')
    if not check:
        if not ram_check['installed']:
            run(ram + ['--install'], 'ram_install')
        if old != PINS['boot-health/boot_health.py']:
            run(boot + ['--upgrade' if old else '--install'], 'boot_install')
    ram_report = run(ram + ['--status'], 'ram_status')
    need(ram_report['installed'] is True and ram_report['sha256'] == PINS['model-ram/xenoid-model-ram'],
         'model_report')
    health = run(boot + ['--status'], 'boot_status')
    need(health['installed'] is True and health['timer'] == 'active'
         and health['sha256'] == PINS['boot-health/boot_health.py'], 'boot_version')
    verify_sources()
    if upgrade:
        need(not os.path.lexists(yuv_journal), 'yuv_receipt_appeared')
        need(before == (sha(read(registry)) if os.path.lexists(registry) else None), 'registry_changed')
        select_yuv(entry)
        need(os.path.lexists(yuv_journal), 'missing_yuv_receipt')
        default = 'yuv'
        verify_sources()
    need(default_status(entry, default + '_readback') == inherited, default + '_inheritance_changed')
    need(os.path.lexists(ds_journal) and os.path.lexists(yuv_journal) == (default == 'yuv'),
         'default_receipts_changed')
    after = sha(read(registry)) if os.path.lexists(registry) else None
    need(before == after, 'registry_changed')
    return dict(ok=True, patchId=GENERATIONS[default], native=NATIVE, nativeCount=128, sdk=SDK,
                boot=health['sha256'], ram=ram_report['sha256'], bootChanged=old != health['sha256'])


def main(assets, check):
    try:
        need(os.geteuid() == 0 and HOME.resolve(strict=True) == HOME, 'host_root')
        with os.fdopen(os.open(HOME / '.panel-ds.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
                               0o600), 'r+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            root = cache(assets)
            output = prepare(root, check)
    except Exception as exc:
        reason = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        output = dict(ok=False, error=reason if re.fullmatch('[a-zA-Z0-9_-]{1,100}', reason) else 'host_failed')
    print(json.dumps(output, sort_keys=True))
    return int(not output['ok'])
