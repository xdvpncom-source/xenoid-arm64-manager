"""Install verified artifact records on empty ARM64 hosts without invoking a compiler.

Run from the installed upstream directory after sourcing toolchain/env.sh.
Only seed and trial consume the compressed release on standard input.
No instance data, build tools or signing keys are imported.
"""
import base64
import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import zlib

ROOT = Path('/opt/xenoid-fleet/upstream')
REGISTRY = Path('/root/.xenoid')
CACHE = Path('.xenoid/cache/artifacts')
PIN = 'aad2e70de322304ccbaab32253863f840c32cf8fcc9618f1a80d3a9f3642cb50'
DS = 'e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf'
RELEASE = '6d9219477df9a15d4ed0560a82a47b3719f9a794ac76b34b6121d4496e78fdf5'
PACK_BYTES = 8476064
MAX = 32 * 1024**2
# Independently pin every permitted Cartesian selection. The target's own
# source and tool digests decide which single combination may be installed.
MANIFESTS = (
    '0894853569c85fec70e354fddab14b1a9fb6748a47cff40149962acc180e335a',
    '2221b0060a905d12c821741c6bc69dc137a60f219af169c619fcb8da6ee8661d',
    '3f820869b09e8df0dedd3d0fc482c332af6a0793db53beaeaad46c4e9f19fbb6',
    '5a476140302587ff90ef2ea895ab05f49aea1e9c18c123f8d63a8391ea24a646',
    '986b081143dee536f790f881d457d890674d3812bb74034a09b5e4544a020310',
    '9aaef7a37b5993c6b5af00e26082adf6d1a230e2d1eb616e4bac33c5968ca08b',
    'd5eb7a79e558e07ce4924bf5b17fd252bcd6bf2622ac3c55ddfbb47fe048fa7b',
    'df892af4fb8ced66ba7c88db50b71645c46998c4d92315395d1a2e5125f62446',
)
VARIANTS = {'daemon', 'keymint', 'proxySandbox'}
DAEMON_APKS = {
    '63dfd37c00c6ce47c8a338498afc22e4dcd3c26bc5e8c918fada81cb50301fb6':
        '7d7f7f48828a02ec8d93311b1409e61f6d0e2c0742cda8ec6985933ea3adf029',
    '6983d524ce95915382c882ad522402067bd521de99ebe1a0ac840a3da58e24e1':
        '7d7f7f48828a02ec8d93311b1409e61f6d0e2c0742cda8ec6985933ea3adf029',
}
RETIRED_DAEMON = '2e374c49ea796baeba741d1b9989cd671044af1b0cbac724041f0cfe0c212ea1'
HEX = re.compile('[a-f0-9]{64}')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def norm(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def regular(path, maximum=MAX, mode=None):
    info = path.lstat()
    need(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode)
         and info.st_uid == os.geteuid() and not info.st_mode & 0o022
         and info.st_nlink == 1 and info.st_size <= maximum
         and (mode is None or stat.S_IMODE(info.st_mode) == mode), 'unsafe_file')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as f:
        need(os.path.samestat(info, os.fstat(f.fileno())), 'file_changed')
        data = f.read(info.st_size + 1)
        end = path.lstat()
        need(len(data) == info.st_size and os.path.samestat(info, end)
             and end.st_ctime_ns == info.st_ctime_ns, 'file_changed')
        return data


def home(path, private=False):
    info = path.lstat()
    need(path.resolve(strict=True) == path and stat.S_ISDIR(info.st_mode)
         and info.st_uid == os.geteuid() and not info.st_mode & 0o022
         and (not private or stat.S_IMODE(info.st_mode) == 0o700), 'unsafe_directory')


def checked_parents(base):
    for rel in ('.', '.xenoid', '.xenoid/cache', '.xenoid/locks'):
        if os.path.lexists(base / rel):
            home(base / rel)
    for rel in (CACHE, CACHE / 'objects', CACHE / 'objects/sha256',
                CACHE / 'v1', '.xenoid/locks/artifacts'):
        if os.path.lexists(base / rel):
            home(base / rel, private=True)


def load_sdk():
    global sdk, renderer
    need(sha(regular(ROOT / 'src/xenoid/artifacts.py')) == PIN, 'unsupported_builder')
    state = json.loads(regular(ROOT.parent / 'functional-cpu-vulkan-ds/state.json'))
    need(state['phase'] == 'complete' and state['goal'] == DS, 'host_release')
    sys.path.insert(0, str(ROOT / 'src'))
    from xenoid import artifacts as sdk
    from xenoid.graphics import renderer_environment
    renderer = renderer_environment(None)
    need(len(sdk.TARGETS) == len(set(sdk.ALL_TARGETS)) == 26 and
         set(sdk.TARGETS) == set(sdk.ALL_TARGETS) and
         sum(len(t.outputs) for t in sdk.TARGETS.values()) == 35 and
         all(not t.dependencies for t in sdk.TARGETS.values()), 'catalog')


def never_build(*args, **kwargs):
    raise RuntimeError('unexpected_build')


def builder(base, readonly=False):
    class Observer(sdk.ArtifactBuilder):
        def _initialize_private_trees(self):
            # Neither audit nor the source copy for trial may create cache trees.
            checked_parents(self.project_root)

    cls = Observer if readonly else sdk.ArtifactBuilder
    result = cls(base, environment=renderer, runner=never_build)
    result._digest_store_path = None  # Always hash actual source and tool bytes.
    return result


def validate_record(row):
    need(isinstance(row, dict) and set(row) == {
        'completedAt', 'inputSha256', 'outputs', 'schema', 'target', 'toolSha256'}
        and row['schema'] == 'dev.xenoid.artifact/v1' and row['target'] in sdk.TARGETS
        and isinstance(row['completedAt'], str) and 0 < len(row['completedAt']) <= 64
        and all(isinstance(row[k], str) and HEX.fullmatch(row[k])
                for k in ('toolSha256', 'inputSha256')), 'record')
    specs = {o.path: o for o in sdk.TARGETS[row['target']].outputs}
    items = row['outputs']
    need(isinstance(items, list) and len(items) == len(specs), 'paths')
    for item in items:
        need(isinstance(item, dict) and set(item) == {'mode', 'path', 'sha256', 'size'}
             and item['path'] in specs and item['mode'] == f"0{specs.pop(item['path']).mode:03o}"
             and isinstance(item['sha256'], str) and HEX.fullmatch(item['sha256'])
             and type(item['size']) is int and 0 < item['size'] <= MAX, 'object')
    if row['target'] == 'daemon':
        need(len(items) == 1 and DAEMON_APKS.get(row['toolSha256']) == items[0]['sha256'],
             'daemon_digest')


def check_daemon(base, row, fresh):
    # The release uses a single signer. Even a host with no registered
    # guests can have a signing key or a prior APK from a different build.
    validate_record(row)
    item = row['outputs'][0]
    path = base / item['path']
    if os.path.lexists(path):
        need(sha(regular(path)) == item['sha256'], 'daemon_apk_conflict')
    if fresh:
        need(not os.path.lexists(base / '.xenoid/debug.keystore'), 'daemon_keystore_present')
        for digest in {*DAEMON_APKS.values(), RETIRED_DAEMON}:
            if digest != item['sha256']:
                need(not os.path.lexists(base / CACHE / 'objects/sha256' / digest),
                     'daemon_cache_conflict')


def decode(raw):
    need(len(raw) == PACK_BYTES and sha(raw) == RELEASE, 'untrusted_package')
    z = zlib.decompressobj()
    decoded = z.decompress(raw, MAX + 1)
    need(z.eof and len(decoded) <= MAX and not z.unused_data and not z.unconsumed_tail, 'compression')
    pack = json.loads(decoded)
    need(set(pack) == {'format', 'builder', 'records', 'objects'}
         and type(pack['format']) is int and pack['format'] == 1 and pack['builder'] == PIN
         and isinstance(pack['records'], list) and isinstance(pack['objects'], dict), 'package')
    rows, objects = {}, {}
    counts = dict.fromkeys(sdk.ALL_TARGETS, 0)
    for row in pack['records']:
        validate_record(row)
        name = row['target']
        key = (name, row['inputSha256'], row['toolSha256'])
        need(key not in rows, 'ambiguous')
        rows[key] = row
        counts[name] += 1
        for item in row['outputs']:
            digest = item['sha256']
            if digest not in objects:
                need(digest in pack['objects'], 'missing_object')
                data = base64.b64decode(pack['objects'][digest], validate=True)
                need(sha(data) == digest, 'digest')
                objects[digest] = data
            need(len(objects[digest]) == item['size'], 'size')
    need(all(count == 1 + (name in VARIANTS) for name, count in counts.items()), 'target_set')
    need(set(pack['objects']) == set(objects), 'unreferenced')
    return rows, objects


def select(b, rows):
    selected = []
    for name in sdk.ALL_TARGETS:
        identity = b._identity(sdk.TARGETS[name])
        row = rows.get((name, *identity))
        if row is None:
            kind = 'tool' if any(k[:2] == (name, identity[0]) for k in rows) else 'input'
            raise ValueError('incompatible_' + kind + '_' + name)
        selected.append(row)
    return selected


def status(mode, manifest, writes=0, **extra):
    need(manifest in MANIFESTS, 'cache_manifest_changed')
    return dict(ok=True, mode=mode, targets=len(sdk.ALL_TARGETS), files=35,
                manifest=manifest, writes=writes, compiled=0, **extra)


def audit(base, probe=False):
    """Check all cache bytes and current identities without creating lock files."""
    b = builder(base, readonly=True)
    records = []
    for name in sdk.ALL_TARGETS:
        path = base / CACHE / 'v1' / (name + '.json')
        if probe and not os.path.lexists(path):
            return dict(ok=True, mode='empty')
        record = b._load_record(name, validate_objects=False)
        need(record is not None, 'invalid_record_' + name)
        if probe and any(not os.path.lexists(base / CACHE / 'objects/sha256' / item.sha256)
                         for item in record.outputs):
            return dict(ok=True, mode='empty')
        need(b._load_record(name, validate_objects=True) == record, 'invalid_object_' + name)
        records.append(record)
    for record in records:
        actual = b._identity(sdk.TARGETS[record.target])
        need(record.input_sha256 == actual[0], 'incompatible_input_' + record.target)
        need(record.tool_sha256 == actual[1], 'incompatible_tool_' + record.target)
        if record.target == 'daemon':
            check_daemon(base, record.as_dict(), fresh=probe)
    need(all(b._load_record(r.target, validate_objects=True) == r for r in records), 'cache_changed')
    return status('cached' if probe else 'audit', sdk._manifest_digest(records))


def publish_one(src, dst):
    # Atomic, no replacement, no transient second link to a private object.
    libc = ctypes.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(src), -100, os.fsencode(dst), 1):
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), dst.name)
    fd = os.open(dst.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def stage_files(base, selected, objects):
    b = builder(base)
    files = {}
    for row in selected:
        for item in row['outputs']:
            key = item['sha256']
            files[Path('objects/sha256') / key] = objects[key]
        files[Path('v1') / (row['target'] + '.json')] = norm(row) + b'\n'
    for name, data in files.items():
        with (base / CACHE / name).open('xb') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    snapshot = b.snapshot(sdk.ALL_TARGETS)
    need(snapshot.manifest_sha256 in MANIFESTS, 'release_manifest')
    return snapshot.manifest_sha256, sorted(files)


def compatible(path, candidate):
    old = regular(path, mode=0o600)
    new = regular(candidate, mode=0o600)
    if path.parent.name == 'v1':
        old, new = json.loads(old), json.loads(new)
        validate_record(old)
        old.pop('completedAt')
        new.pop('completedAt')
        need(old == new, 'manifest_conflict')
    else:
        need(old == new, 'object_conflict')


def seed(base, rows, objects, check):
    checked_parents(base)
    selected = select(builder(base, readonly=True), rows)
    daemon = next(row for row in selected if row['target'] == 'daemon')
    check_daemon(base, daemon, fresh=True)
    b = builder(base)
    dest = base / CACHE
    with tempfile.TemporaryDirectory(dir=dest, prefix='.import-') as name, contextlib.ExitStack() as locks:
        stage = Path(name)
        manifest, files = stage_files(stage, selected, objects)
        # Shared output directories use the same flock inode. Taking one twice
        # on different descriptors would deadlock even in a single process.
        directories = {target.output_directory: target for target in sdk.TARGETS.values()}
        for key in sorted(directories):
            locks.enter_context(b._output_lock(directories[key]))
        with b._manifest_lock():
            need(select(b, rows) == selected, 'input_changed')
            planned = []
            for rel in files:
                candidate = stage / CACHE / rel
                dst = dest / rel
                if os.path.lexists(dst):
                    compatible(dst, candidate)
                else:
                    planned.append((candidate, dst))
            check()
            check_daemon(base, daemon, fresh=True)
            for src, dst in planned:  # Sorted paths publish every object before the first record.
                publish_one(src, dst)
        need(b.snapshot(sdk.ALL_TARGETS).manifest_sha256 == manifest, 'readback')
    return status('seed', manifest, len(planned))


def copy_sources(src, base):
    b = builder(src, readonly=True)
    paths = {'daemon/gradlew'}
    for t in sdk.TARGETS.values():
        paths.update(b._expand_source_closure(t.sources))
    for part in sorted(paths):
        path = Path(part)
        need(not path.is_absolute() and '..' not in path.parts
             and path.parts[0] in ('daemon', 'native', 'scripts'), 'source_scope')
        original = src / path
        if not os.path.lexists(original):
            continue
        need(original.resolve() == original and original.is_file()
             and original.stat().st_uid == os.geteuid(), 'source_file')
        (base / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, base / path)


def trial(blob, rows, objects):
    try:
        decode(blob[:-1] + bytes([blob[-1] ^ 1]))
    except ValueError as exc:
        need(str(exc) == 'untrusted_package', 'invalid_test')
    else:
        raise ValueError('missed_corruption')
    with tempfile.TemporaryDirectory(prefix='prebuilt-trial-') as scratch:
        base = Path(scratch).resolve()
        copy_sources(ROOT, base)
        selected = select(builder(ROOT, readonly=True), rows)
        need(select(builder(base, readonly=True), rows) == selected, 'staged_identity')
        receipt = seed(base, rows, objects, lambda: None)
        need(receipt['writes'] == 61, 'incomplete_trial')
        result = builder(base).ensure(sdk.ALL_TARGETS)
        need(result.get('ok') and set(result['targets']) == set(sdk.ALL_TARGETS)
             and all(x['status'] == 'reused' for x in result['targets'].values()), 'cache_miss')
        for row in selected:
            for item in row['outputs']:
                data = regular(base / item['path'], mode=int(item['mode'], 8))
                need(sha(data) == item['sha256'], 'output')
        again = seed(base, rows, objects, lambda: None)
        need(again['writes'] == 0 and again['manifest'] == receipt['manifest'], 'not_idempotent')
        with (base / 'native/xenoid-gralloc/gralloc.cpp').open('ab') as f:
            f.write(b'\n')
        try:
            select(builder(base, readonly=True), rows)
        except ValueError as exc:
            need(str(exc) == 'incompatible_input_gralloc', 'wrong_error')
        else:
            raise ValueError('missed_source_change')
        return dict(receipt, mode='trial', secondWrites=0, rejectedSourceChange=True,
                    rejectedCorruptPackage=True, ensureMs=result['durationMs'])


def is_unused():
    for path in (REGISTRY, ROOT / '.xenoid'):
        if not os.path.lexists(path):
            continue
        home(path)
        registry = path / 'registry.json'
        if os.path.lexists(registry):
            doc = json.loads(regular(registry, 4 * 1024**2))
            if doc.get('leases') != {} or doc.get('pending'):
                return False
        instances = path / 'instances'
        if os.path.lexists(instances):
            home(instances)
            if any(instances.iterdir()):
                return False
    return True


@contextlib.contextmanager
def empty_host_lock():
    REGISTRY.mkdir(mode=0o700, exist_ok=True)
    home(REGISTRY)
    fd = os.open(REGISTRY / 'registry.lock', os.O_RDWR | os.O_CREAT |
                 os.O_NONBLOCK | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        need(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and
             not info.st_mode & 0o077 and info.st_nlink == 1, 'unsafe_lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)



def services():
    """Stage both names used by the profile and the runtime-context generator."""
    pin = 'e9f1e8492024c990b8d690c162bcb508a2d4ad1096fa30a8a78c58350e61eaa6'
    need(sha(regular(ROOT / 'src/xenoid/google_services.py')) == pin, 'unsupported_services')
    from xenoid import google_services as gs
    bluejay = gs.load_release_spec(ROOT, gs.MICROG_BLUEJAY_RELEASE)
    base = gs.load_release_spec(ROOT, gs.MICROG_PLAY_RELEASE)
    result = gs.ensure_google_services_assets(ROOT, bluejay)
    paths = gs.asset_paths(ROOT, bluejay)
    gs.import_microg(ROOT, paths['gmsCore'], paths['gsfProxy'], release=base.release)
    for spec in (base, bluejay):
        gs.quick_validate_assets(ROOT, spec)
    return dict(ok=True, mode='services', downloaded=result['downloaded'])


def main():
    os.umask(0o077)
    need(len(sys.argv) == 2 and sys.argv[1] in ('trial', 'seed', 'probe', 'audit', 'services'), 'invalid_action')
    mode = sys.argv[1]
    need(os.geteuid() == 0 and os.uname().machine == 'aarch64' and Path.cwd() == ROOT, 'platform')
    home(ROOT)
    if mode in ('probe', 'seed') and not is_unused():
        return dict(ok=True, mode='existing')
    load_sdk()
    if mode == 'services':
        with empty_host_lock():
            need(is_unused(), 'host_changed')
            return services()
    if mode in ('audit', 'probe'):
        return audit(ROOT, probe=mode == 'probe')
    blob = sys.stdin.buffer.read(PACK_BYTES + 1)
    rows, objects = decode(blob)
    if mode == 'trial':
        return trial(blob, rows, objects)
    with empty_host_lock():
        def check():
            need(is_unused(), 'host_changed')
        check()
        return seed(ROOT, rows, objects, check)


if __name__ == '__main__':
    try:
        print(json.dumps(main(), sort_keys=True))
    except Exception as exc:
        reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        if not re.fullmatch('[a-zA-Z0-9_]{1,60}', reason):
            reason = 'validation_failed'
        print(json.dumps(dict(ok=False, reason=reason)), file=sys.stderr)
        sys.exit(1)
