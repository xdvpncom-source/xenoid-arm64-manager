"""Controller hook for unallocated servers. Assets are restored once per controller."""
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import stat

STAGE = Path('/opt/xenoid-fleet-panel/prebuilt-6d9219477df9')
PACK = '6d9219477df9a15d4ed0560a82a47b3719f9a794ac76b34b6121d4496e78fdf5'
CLIENT = 'abf6bd9e9da7cf8633936bf7babc6b9d5a84e4c61f6b72f924f9ab28ede95d44'
CARGO = '56f046d41f09098e41257d70813fdd0e9f561833bc69675eeade9d0257389196'
RUNNER = """set -eu
cd /opt/xenoid-fleet/upstream
source /opt/xenoid-fleet/toolchain/env.sh
export XENOID_PROJECT="$PWD"
exec /usr/bin/python3 -IB -c "$1" "$2"
"""

# The v54 installer skips cargo install when its pinned executable already exists.
# Only prepare a new base, never replace a pre-existing toolchain.
BOOTSTRAP = """
import hashlib, json, os, stat, sys, tempfile
from pathlib import Path
def check(ok):
    if not ok:
        raise ValueError('unsupported_bootstrap')
os.umask(0o022)
data = sys.stdin.buffer.read(2245897)
check(len(data) == 2245896 and hashlib.sha256(data).hexdigest() == sys.argv[1])
check(os.geteuid() == 0 and os.uname().machine == 'aarch64')
release = dict(x.split('=', 1) for x in Path('/etc/os-release').read_text().splitlines() if '=' in x)
check(release.get('ID', '').strip('"') == 'ubuntu' and release['VERSION_ID'].strip('"') == '24.04')
root = Path('/opt/xenoid-fleet')
check(not any(os.path.lexists(p) for p in (root/'xenoid-fleet', '/root/.xenoid/registry.json',
          root/'upstream/.xenoid/instances', '/root/.xenoid/instances')))
folder = root/'toolchain/cargo/bin'
for p in (root.parent, root, root/'toolchain', folder.parent, folder):
    p.mkdir(mode=0o755, exist_ok=True)
    s = p.lstat()
    check(stat.S_ISDIR(s.st_mode) and not s.st_mode & 0o022 and s.st_uid == 0
          and p.resolve(strict=True) == p)
dest = folder/'cargo-ndk'
new = not os.path.lexists(dest)
if new:
    with tempfile.NamedTemporaryFile(dir=folder) as f:
        f.write(data)
        f.flush()
        os.fchmod(f.fileno(), 0o755)
        os.fsync(f.fileno())
        os.link(f.name, dest)
s = dest.lstat()
check(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and stat.S_IMODE(s.st_mode) == 0o755
      and s.st_size == len(data) and s.st_nlink == 1 and dest.read_bytes() == data)
print(json.dumps(dict(ok=True, mode='tools', writes=int(new), sha256=sys.argv[1])))
"""


def require(value, message):
    if not value:
        raise RuntimeError(message)


def asset(name, pin):
    path = STAGE / name
    top = STAGE.lstat()
    require(stat.S_ISDIR(top.st_mode) and not top.st_mode & 0o022 and
            top.st_uid == 0 and STAGE.resolve(strict=True) == STAGE, 'stage_permissions')
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and not st.st_mode & 0o022 and st.st_uid == 0 and
            st.st_nlink == 1 and 0 < st.st_size < 12 * 1024**2, 'asset_permissions')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
        require(os.path.samestat(st, os.fstat(f.fileno())), 'asset_changed')
        data = f.read(st.st_size + 1)
    require(hashlib.sha256(data).hexdigest() == pin, 'prebuilt_integrity_' + name)
    return data


def worker():
    source = asset('seed.py', CLIENT).decode('utf-8')
    assignments = {n.targets[0].id: n.value for n in ast.parse(source).body
                   if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    require(ast.literal_eval(assignments['RELEASE']) == PACK, 'mismatched_worker')
    return source, ast.literal_eval(assignments['MANIFESTS'])


GRAPHICS = '60901ac832637874e909adba8ad7d7d0cea70139e07ba194fc9cb2ca6a68158b'


# The stock health timer inventories the registry even before the first
# allocation. Persist upstream's empty default once under its registry lock.
# Existing state, including incomplete allocations, is never repaired here.
REGISTRY_INIT = """
def initialize():
    need(os.geteuid() == 0 and os.uname().machine == 'aarch64', 'platform')
    target = REGISTRY / 'registry.json'
    if os.path.lexists(target):
        return False
    home(ROOT)
    need(sha(regular(ROOT.parent / 'xenoid-fleet')) ==
         'aa60d00c5eb1a076da171bd84abb917afb2e8f7ae44db27b0c7d6b66f321142a', 'fleet_version')
    with empty_host_lock():
        if os.path.lexists(target):
            return False
        home(REGISTRY, private=True)
        need(is_unused() and not os.path.lexists(ROOT / '.xenoid/registry.json'), 'unbound_instances')
        data = norm(dict(schemaVersion=1, leases={}, pending={})) + bytes([10])
        with tempfile.TemporaryDirectory(dir=REGISTRY) as staging:
            temp = Path(staging) / 'new'
            with temp.open('xb') as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            publish_one(temp, target)
        need(regular(target, mode=0o600) == data, 'registry_changed')
        return True
os.umask(0o077)
print(json.dumps(dict(ok=True, mode='registry', initialized=initialize())))
"""


def prepare_registry(ssh, log):
    log.check()
    source, _ = worker()
    # Load the pinned worker's file, locking and atomic no-replace helpers.
    program = "__name__ = 'registry_init'\n" + source + '\n' + REGISTRY_INIT
    result = rpc(ssh, 'registry', ['/usr/bin/python3', '-IB', '-'], program.encode())
    require(result.get('mode') == 'registry' and type(result.get('initialized')) is bool,
            'invalid_registry_receipt')
    if result['initialized']:
        log.write('Initialized the empty Fleet registry before boot health checks.\n', force=True)
    log.check()


def check_qa_timer(ssh, log):
    """Check maintenance after host setup without resuming paused updates."""
    log.check()
    result = ssh.root(['/usr/bin/systemctl', 'show', '--no-pager', '--property=LoadState,UnitFileState,ActiveState',
                       'xenoid-qa-resources.timer'], timeout=30, capture=4096)
    expected = [b'ActiveState=active', b'LoadState=loaded', b'UnitFileState=enabled']
    require(result.code == 0 and sorted(result.stdout.splitlines()) == expected,
            'xenoid_qa_resources_timer_not_ready')
    log.check()


def ensure_graphics_host(host_id, ssh, log, **kwargs):
    env = {'CANARY': None}
    exec(compile(asset('graphics-yuv.py', GRAPHICS), 'graphics-yuv.py', 'exec'), env)
    require(env['DESCRIPTOR'] == kwargs.get('descriptor_sha256') and type(host_id) is int
            and host_id > 0, 'unknown_panel_bootstrap')
    prepare_registry(ssh, log)
    result = env['ensure_graphics_host'](host_id, ssh, log, **kwargs)
    check_qa_timer(ssh, log)
    return result


def verify_assets():
    asset('graphics-yuv.py', GRAPHICS)
    worker()
    asset('central.pack', PACK)
    asset('cargo-ndk', CARGO)


def rpc(ssh, action, argv, payload=None):
    response = ssh.root(argv, stdin=payload, timeout=1800 if action == 'services' else 360, capture=4096)
    if response.code:
        reason = 'check_failed'
        try:
            candidate = json.loads(response.stderr).get('reason')
            if isinstance(candidate, str) and re.fullmatch('[a-zA-Z0-9_]{1,60}', candidate):
                reason = candidate
        except (ValueError, AttributeError, TypeError):
            pass
        raise RuntimeError('prebuilt_' + action + '_' + reason)
    data = json.loads(response.stdout)
    require(isinstance(data, dict) and data.get('ok') is True, 'invalid_response')
    return data


def prepare_tools(ssh, log):
    log.check()
    d = rpc(ssh, 'tools', ['/usr/bin/python3', '-IB', '-c', BOOTSTRAP, CARGO],
            asset('cargo-ndk', CARGO))
    require(d.get('mode') == 'tools' and d.get('sha256') == CARGO, 'tool_receipt')
    log.write('Verified prebuilt cargo-ndk on Ubuntu 24.04 ARM64.\n', force=True)
    log.check()
    return d


# The first read-only up observation stages a signed APK under the image
# cache before RuntimeImageBuilder.__init__ normally creates its directories.
# Create the two private directories without importing or building an image.
IMAGE_CACHE = """
def prepare_cache():
    need(os.geteuid() == 0 and os.uname().machine == 'aarch64', 'platform')
    home(ROOT)
    with empty_host_lock():
        need(is_unused(), 'host_changed')
        checked_parents(ROOT)
        for folder in ('cache', 'locks'):
            parent = ROOT / '.xenoid' / folder
            home(parent)
            directory = parent / 'runtime-images'
            directory.mkdir(mode=0o700, exist_ok=True)
            home(directory, private=True)
os.umask(0o077)
prepare_cache()
print(json.dumps(dict(ok=True, mode='image_cache')))
"""


def prepare_image_cache(ssh, log):
    log.check()
    source, _ = worker()
    program = "__name__ = 'image_cache'\n" + source + '\n' + IMAGE_CACHE
    result = rpc(ssh, 'image_cache', ['/usr/bin/python3', '-IB', '-'], program.encode())
    require(result.get('mode') == 'image_cache', 'invalid_image_cache_receipt')
    log.check()


def prepare_services(ssh, log):
    log.check()
    log.write('Checking pinned Google services inputs for the first runtime image.\n', force=True)
    source, _ = worker()
    result = rpc(ssh, 'services', ['/bin/bash', '-e', '-c', RUNNER, 'prebuilt', source, 'services'])
    require(result.get('mode') == 'services' and type(result.get('downloaded')) is bool,
            'invalid_services_receipt')
    prepare_image_cache(ssh, log)
    return result


def prepare(ssh, log, *, trial=False, audit=False):
    log.check()
    source, manifests = worker()

    def call(action, payload=None):
        data = rpc(ssh, action, ['/bin/bash', '-e', '-c', RUNNER, 'prebuilt', source, action], payload)
        log.check()
        return data

    if trial or audit:
        mode = 'trial' if trial else 'audit'
        data = call(mode, asset('central.pack', PACK) if trial else None)
    else:
        data = call('probe')
        if data.get('mode') == 'existing':
            return data
        mode = 'cached'
        if data.get('mode') == 'empty':
            mode = 'seed'
            data = call(mode, asset('central.pack', PACK))
    require(data.get('mode') == mode and data.get('manifest') in manifests, 'prebuilt_receipt')
    for key, expected in (('targets', 26), ('files', 35), ('compiled', 0)):
        require(type(data.get(key)) is int and data[key] == expected, 'prebuilt_count')
    writes = data.get('writes')
    require(type(writes) is int and 0 <= writes <= 61, 'prebuilt_writes')
    if mode in ('audit', 'cached'):
        require(writes == 0, 'unexpected_cache_change')
    if trial:
        require(data.get('secondWrites') == 0 and data.get('rejectedSourceChange') is True
                and data.get('rejectedCorruptPackage') is True, 'prebuilt_trial')
    log.write(f'Validated 26/26 Android targets and 35 files ({mode}, {writes} cache writes).\n',
              force=True)
    if mode in ('seed', 'cached'):
        prepare_services(ssh, log)
    return data
