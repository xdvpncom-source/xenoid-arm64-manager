"""Install a tested Mesa CPU pair as the default for new Xenoid instances."""
import argparse
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile
import types

TAG = 'rootfs-graphics-cpu-pair-v1'
ROOT = 'https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/'
V4 = 'e143c31c4ada7e70c4077f51ee1d49f1fc146dc241b81a8a5ea49882ec37ba8f'
PREVIOUS = '4349e17d77942f3f2205105002f3c161a38dde663396f962f26b0e78593022f0'
CURRENT = 'f2f5633126dd64d6506477bab006997e6cdffeb9c9d83fdbc48cb401718f823c'
MANIFEST = '639835e8fb3934d991a2813eda29d300460b45a4cd102b5277d7cacd68f0c3e1'
PAIR = ('33647038fa026eaa90f907986adc7eef76e806137fe2e380be0c9290b434a09f', 4322148)
LIBS = {'vendor/lib64/hw/vulkan.lvp.so', 'vendor/lib64/libgallium_dri.so'}
STATE = 'dev.xenoid.future-cpu-default/v1'
RELEASE = 'dev.xenoid.future-cpu-release/v1'
PROOFS = {'canary', 'fleet', 'fleetReport', 'localInstaller'}
PREFIX = Path('/opt/xenoid-fleet')


def need(check, message):
    if not check:
        raise RuntimeError('cpu_pair_' + message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def release(raw, expected, checking):
    need(sha(raw) == expected, 'release_pin')
    d = json.loads(raw)
    need(encode(d) == raw and d['schema'] == RELEASE and d['tag'] == TAG and d['parent'] == V4
         and d['manifest'] == MANIFEST and d['patchId'] == CURRENT and d['previous'] == PREVIOUS
         and d['pair'] == list(PAIR) and d['program'] == sha(Path(__file__).read_bytes())
         and re.fullmatch('[a-f0-9]{64}', d['sources']), 'release_scope')
    proof = d['qualification']
    if proof is None:
        need(checking, 'release_held')
    else:
        need(set(proof) == PROOFS and all(re.fullmatch('[a-f0-9]{64}', value)
             for value in proof.values()), 'qualification')
    return d


def fetch(root, tag, name, pin, size=None):
    need(re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9._-]+', name), 'asset_name')
    path = root / name
    local = os.environ.get('XENOID_SUCCESSOR_ASSETS')
    if local:
        source = Path(local) / name
        need(source.is_file() and source.stat().st_size <= 128 * 1024**2, 'asset_shape')
        path.write_bytes(source.read_bytes())
    else:
        subprocess.run(['curl', '-q', '--proto', '=https', '--proto-redir', '=https',
                        '--tlsv1.2', '-fsSL', '--retry', '3', '--max-filesize', '134217728',
                        ROOT + tag + '/' + name, '-o', str(path)], check=True)
    data = path.read_bytes()
    need((size is None or size == len(data)) and sha(data) == pin, 'asset_pin')
    return data


def write(target, data, mode):
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with target.open('xb') as f:
        f.write(data)
        os.fchmod(f.fileno(), mode)


def unpack(blob, rows, out):
    with tarfile.open(fileobj=io.BytesIO(blob), mode='r:*') as archive:
        seen = set()
        for item in archive:
            name = item.name
            need(item.isfile() and name in rows and name not in seen and not Path(name).is_absolute()
                 and '..' not in Path(name).parts, 'archive_scope')
            row = rows[name]
            need(item.size == row['bytes'] and item.mode == int(row['mode'], 8)
                 and item.mode in (0o644, 0o755), 'archive_attributes')
            data = archive.extractfile(item).read()
            need(sha(data) == row['sha256'], 'archive_digest')
            write(out / name, data, item.mode)
            seen.add(name)
        need(seen == set(rows), 'incomplete_archive')


def check_delta(old, new):
    need(old['id'] == PREVIOUS and new['id'] == CURRENT and sha(encode(new)) == MANIFEST,
         'manifest_pin')
    for spec in (old, new):
        need(len(spec['files']) == 27 and sha(encode({k: v for k, v in spec.items() if k != 'id'}))
             == spec['id'], 'manifest_digest')
    rows = {r['path']: r for r in new['files']}
    need(len(rows) == 27 and LIBS <= rows.keys() and old['baseImageIds'] == new['baseImageIds']
         and old['schema'] == new['schema'], 'manifest_scope')
    for before in old['files']:
        name = before['path']
        delta = {k for k in rows[name].keys() | before.keys() if rows[name].get(k) != before.get(k)}
        need(delta == ({'sha256', 'bytes'} if name in LIBS else set()), 'unexpected_delta')
    return rows


def assemble(parent, candidate, pair, out):
    need((sha(pair), len(pair)) == PAIR, 'pair_pin')
    spec = json.loads(candidate)
    need(sha(candidate) == MANIFEST, 'candidate_pin')
    rows = check_delta(parent, spec)
    unpack(pair, {k: rows[k] for k in LIBS}, out)
    for name in LIBS:
        b = (out / name).read_bytes()
        need(b[:6] == b'\x7fELF\x02\x01' and b[18:20] == b'\xb7\x00' and
             b'llvmpipe' in b and b'libLLVM.so' in b and b'Mali-G78' not in b, 'software_arm64_only')
    return spec


def load(path):
    m = types.ModuleType('_cpu_' + path.stem)
    m.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), 'exec'), m.__dict__)
    return m


def prepare(root, getter=fetch):
    """Authenticate the original v4 tools and all five v3 archives separately."""
    d = json.loads(getter(root, 'rootfs-graphics-addon-v4', 'functional-successor-release.json', V4))
    need(d['runtimeQualified'] is True and d['defaultActivation'] is True, 'parent_qualification')
    def item(tag, row):
        return getter(root, tag, row['file'], row['sha256'], row['bytes'])
    programs = root / 'tools'
    unpack(item(d['tag'], d['tools']), d['toolFiles'], programs)
    for row in d['archives'].values():
        item('rootfs-graphics-addon-v3', row)
    legacy = programs / 'v3'
    f = load(legacy / 'fresh-default.py')
    old = json.loads((legacy / 'fresh27-manifest.json').read_bytes())
    new = getter(root, TAG, 'candidate.json', MANIFEST)
    pair = getter(root, TAG, 'xenoid-cpu-libraries.tar.xz', *PAIR)
    payload = root / 'payload'
    spec = assemble(old, new, pair, payload)
    old_payload = root / 'parent-payload'
    unpack((root / d['archives']['fresh27Payload']['file']).read_bytes(),
           {r['path']: r for r in old['files']}, old_payload)
    for r in spec['files']:
        if r['path'] not in LIBS:
            write(payload / r['path'], (old_payload / r['path']).read_bytes(), int(r['mode'], 8))
    # Verify both packages with the original native reader before any host write.
    with tarfile.open(root / d['archives']['functional128']['file'], 'r:gz') as archive:
        source = root / 'reader'
        for name in ('graphics_patch.py', 'graphics_abi.py'):
            path = 'src/xenoid/' + name
            write(source / path, archive.extractfile('nativebundle/source/' + path).read(), 0o644)
    with contextlib.contextmanager(f.graphics)(source) as (g, _):
        for directory, manifest in ((old_payload, old), (payload, spec)):
            g._validate_payload(directory, manifest)
            __import__(g.__package__ + '.graphics_abi', fromlist=['validate_payload']).validate_payload(directory)
        need(g._manifest_path(root / 'candidate.json') == spec, 'native_manifest')
    return load(programs / 'install.py'), f, spec


def inheritors(owned, registry, instances, f):
    """Only stopped, committed Xenoid instances with no graphics directory."""
    allowed = set()
    for c in owned:
        key = c['instance']
        lease = registry.get('leases', {}).get(key, {})
        if (c.get('owner') != 'xenoid' or c.get('running') is not False or c.get('pid') != 0
                or not re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', key)
                or sum(other['instance'] == key for other in owned) != 1
                or lease.get('state') != 'committed' or lease.get('instance_id') != key
                or not c.get('resource') or lease.get('resource_tag') != c['resource']
                or os.path.lexists(instances / key / 'graphics-patch')):
            continue
        path = instances / key / 'allocation.json'
        if path.is_file() and json.loads(f.read(path, 65536)[0]) == lease:
            allowed.add(key)
    return frozenset(allowed)


@contextlib.contextmanager
def hold_stopped(instances, names, f):
    """The parent holds the running operation locks. Never create a missing lock."""
    with contextlib.ExitStack() as stack:
        for key in sorted(names):
            folder = instances / key
            ref = f.read(folder / 'allocation.json', 65536)[1]
            path = folder / 'operation.lock'
            st = path.lstat()
            need(path.resolve(strict=True) == path and stat.S_ISREG(st.st_mode)
                 and st.st_uid == 0 and st.st_nlink == 1 and not st.st_mode & 0o077,
                 'stopped_lock')
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            need(os.path.samestat(st, os.fstat(fd)) and os.path.samestat(st, path.lstat()),
                 'stopped_lock_changed')
            stack.callback(f.checked, ref)
        yield


def selections(f, g, root, instances, registered, inheriting=frozenset()):
    """Preserve recorded choices and validate explicit inheritance through the native reader."""
    need(inheriting <= set(registered), 'unregistered_inheritor')
    records = f.existing_states(instances)
    names = {Path(p).relative_to(instances).parts[0] for p in records}
    names.update(registered)
    if instances.exists():
        names.update(path.name for path in instances.iterdir() if (path / 'allocation.json').exists())
    result = {}
    for key in sorted(names):
        need(re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', key), 'instance_name')
        state = instances / key / 'graphics-patch'
        if key in inheriting:
            need(not os.path.lexists(state), 'inherited_state_changed')
            active = f.pointer_snapshot(g, root)
            need(active['present'] and active['value']['patchId'] in (PREVIOUS, CURRENT)
                 and g.manifest(root, state_path=state)['id'] == active['value']['patchId'],
                 'unexpected_inheritance')
            result[key] = 'inherits-host-default'
            continue
        need(not os.path.lexists(state / g.JOURNAL), 'pending_operation')
        need((state / g.RECEIPT).is_file() or (state / g.DISABLED).is_file(), 'unrecorded_instance')
        result[key] = sha(g.canonical(f.recorded_selection(g, root, state)))
    return sha(encode([records, result]))


def native_pointer(f, g, root, spec, source, supplied):
    """Ask the installed native code to prepare a new pointer in isolation."""
    f.publish_payload(g, root, supplied, spec)
    imports = g._default_path(root).parent
    with tempfile.TemporaryDirectory(dir=imports, prefix='.cpu-validate-') as tmp:
        shadow = Path(tmp)
        base = root / 'data/graphics/rootfs-patch.json'
        write(shadow / 'data/graphics/rootfs-patch.json', f.read(base, 65536)[0], 0o600)
        f.publish_payload(g, shadow, supplied, spec)
        result = g.activate_default(shadow, candidate_manifest_path=source)
        need(result == {'ok': True, 'patchId': CURRENT, 'futureInstancesOnly': True},
             'native_default')
        raw = f.read(g._versioned_path(shadow, CURRENT), 65536)[0]
        need(raw == g.canonical(spec), 'versioned_manifest')
        path = g._versioned_path(root, CURRENT)
        f.directory(path.parent)
        if not os.path.lexists(path):
            f.save(path, raw, raw=True)
        need(g._versioned_manifest(root, CURRENT, sha(raw)) == spec, 'versioned_changed')
        return f.read(g._default_path(shadow), 4096)[0]


def pointer_matches(ref, prepared):
    # A same-filesystem rename changes ctime and the pathname.
    return (ref['full9'][:-1] == prepared['full9'][:-1] and ref['sha256'] == prepared['sha256']
            and ref['bytes'] == prepared['bytes'])


def switch(f, g, root, owner, instances, registered, supplied, spec, *, mode,
           preserve, initial=None, inheriting=frozenset()):
    """Caller owns the v3 install lock and operation locks throughout."""
    need(mode in ('install', 'rollback', 'recover'), 'mode')
    base = root / 'data/graphics/rootfs-patch.json'
    need(sha(f.read(base, 65536)[0]) == f.BASE, 'base_changed')
    pointer = g._default_path(root)
    stage = pointer.with_name('.cpu-default-pending-' + CURRENT)
    current = f.pointer_snapshot(g, root)
    need(current['present'], 'no_baseline')
    old = current['value']['patchId']
    need(old in (PREVIOUS, CURRENT) and g._default_manifest(root, base)['id'] == old, 'default_unknown')
    before = selections(f, g, root, instances, registered, inheriting)
    preserve()

    def unchanged():
        preserve()
        need(selections(f, g, root, instances, registered, inheriting) == before, 'instance_history_changed')
        need(sha(f.read(base, 65536)[0]) == f.BASE, 'base_changed')

    journal = owner / 'state.json'
    raw = f.read(journal, 65536)[0] if os.path.lexists(journal) else None
    record = json.loads(raw) if raw is not None else None
    if record is None:
        need(initial == current and old == PREVIOUS and mode == 'install', 'unowned_default')
        parent = f.read(pointer, 4096)[0]
    else:
        need(record['schema'] == STATE and record['candidate'] == CURRENT
             and record['phase'] in ('prepared', 'complete'), 'state_scope')
        parent = record['oldPointer'].encode()
        need(json.loads(parent)['patchId'] == PREVIOUS and sha(parent) == record['oldSha256'], 'prior_pointer')
        if record['phase'] == 'prepared':
            need(mode == 'recover' and before == record['instances'], 'explicit_recovery_required')
        else:
            need(mode != 'recover' and current == record['after'], 'owned_pointer_changed')
    need(parent == g.canonical({'schema': g.DEFAULT_SCHEMA, 'patchId': PREVIOUS,
         'baseManifestSha256': f.BASE, 'manifestSha256': f.MANIFEST}), 'parent_pointer')
    if mode != 'recover':
        goal = PREVIOUS if mode == 'rollback' else CURRENT
        if goal == old:
            unchanged()
            need(f.pointer_snapshot(g, root) == current, 'pointer_changed')
            return {'ok': True, 'patchId': old, 'changed': False,
                    'futureInstancesOnly': not inheriting, 'stoppedInheritors': len(inheriting)}
        f.directory(owner)
        if raw is not None:
            history = owner / (sha(raw) + '.json')
            if not os.path.lexists(history):
                f.save(history, raw, raw=True)
            need(f.read(history, 65536)[0] == raw, 'history_changed')
        if mode == 'rollback':
            prior = g._versioned_manifest(root, PREVIOUS, f.MANIFEST)
            g._payload(root, prior)
            target = parent
        else:
            source = supplied.parent / 'candidate.json'
            target = native_pointer(f, g, root, spec, source, supplied)
        # Unique staging is created by the native atomic writer. A pre-journal
        # crash leaves an unreachable temporary whose bytes are revalidated.
        if os.path.lexists(stage):
            need(f.read(stage, 4096)[0] == target, 'staging_conflict')
        else:
            g._write_bytes(stage, target)
        staged = f.read(stage, 4096)[1]
        record = {'schema': STATE, 'phase': 'prepared', 'candidate': CURRENT, 'goal': goal,
                  'before': current, 'prepared': staged, 'oldPointer': parent.decode(),
                  'oldSha256': sha(parent), 'instances': before, 'previous': sha(raw) if raw else None}
        unchanged()
        need(f.pointer_snapshot(g, root) == current, 'pointer_changed')
        g._write(journal, record)
    need(record['goal'] in (PREVIOUS, CURRENT)
         and record['goal'] != record['before']['value']['patchId'], 'transition')
    need(f.read(journal, 65536)[0] == g.canonical(record), 'journal_changed')
    if current == record['before']:
        unchanged()
        need(f.pointer_snapshot(g, root) == current and f.read(stage, 4096)[1] == record['prepared'],
             'before_swap_changed')
        os.replace(stage, pointer)
        f.sync(pointer.parent)
    after = f.pointer_snapshot(g, root)
    need(not os.path.lexists(stage) and pointer_matches(after['ref'], record['prepared'])
         and after['value']['patchId'] == record['goal']
         and g._default_manifest(root, base)['id'] == record['goal'], 'installed_pointer')
    unchanged()
    need(f.pointer_snapshot(g, root) == after, 'post_swap_changed')
    g._write(journal, {**record, 'phase': 'complete', 'after': after})
    return {'ok': True, 'patchId': record['goal'], 'futureInstancesOnly': not inheriting,
            'stoppedInheritors': len(inheriting),
            'changed': True, 'existingInstancesChanged': False, 'rollbackAvailable': record['goal'] == CURRENT}


def install_default(host, original, f, payload, spec, mode, include_stopped=False):
    owner = host.base.parent / 'functional-cpu-pair'
    instances = host.P.STATE / 'instances'
    first = not os.path.lexists(owner / 'state.json')
    need(not first or mode == 'install', 'owner_missing')
    # The original callback acquires P.hold on reuse and is called only
    # before the first transaction. Its full9 receipt stays immutable.
    initial = None
    expected = None
    if first:
        # Never let the original callback select a default for an old unrecorded device.
        with contextlib.contextmanager(f.graphics)(host.upstream) as (g, _):
            owned, _, registry, _ = host.P.scope()
            roster = {x['instance'] for x in owned}
            roster.update(k for k, v in registry.get('leases', {}).items() if v.get('state') == 'committed')
            expected = inheritors(owned, registry, instances, f) if include_stopped else frozenset()
            selections(f, g, host.upstream, instances, roster, expected)
        inherited = original()
        need(inherited['ok'] and inherited['patchId'] == PREVIOUS, 'parent_default')
        initial = inherited['defaultAfter']
    lease = contextlib.nullcontext() if host.own_reader_plan else host.P.hold(host.upstream)
    with lease, contextlib.contextmanager(f.graphics)(host.upstream) as (g, refs):
        before = host.snapshot()
        def preserve():
            host.compare(before, host.snapshot())
            if include_stopped:
                scope, _, leases, _ = host.P.scope()
                need(inheritors(scope, leases, instances, f) == stopped, 'inheritors_changed')
            for ref in refs.values():
                f.checked(ref)
        owned, _, registry, _ = host.P.scope()
        registered = {c['instance'] for c in owned}
        registered.update(k for k, v in registry.get('leases', {}).items() if v.get('state') == 'committed')
        stopped = inheritors(owned, registry, instances, f) if include_stopped else frozenset()
        need(expected is None or stopped == expected, 'inheritors_changed')
        with hold_stopped(instances, stopped, f):
            return switch(f, g, host.upstream, owner, instances, registered, payload,
                          spec, mode=mode, preserve=preserve, initial=initial, inheriting=stopped)


def execute(v4, f, spec, root, args):
    """Pass the new callback to the same v4 transaction under the original lock."""
    state = PREFIX / 'functional-cpu-pair/state.json'
    if args.rollback_successor and os.path.lexists(state):
        prior = json.loads(f.read(state, 65536)[0])
        need(prior['phase'] == 'complete' and prior['goal'] == PREVIOUS, 'restore_graphics_first')
    if args.mode != 'install':
        candidate = json.loads((root / 'functional-successor-release.json').read_bytes())['candidate']
        need(v4.route(PREFIX, candidate, recover=False, rollback=False) == 'successor', 'no_source')
        need(os.path.lexists(state) and (PREFIX / 'xenoid-fleet').is_file(), 'no_owned_operation')
        args.install_only = True
    args.release = root / 'functional-successor-release.json'
    args.release_sha256, args.asset_root = V4, root
    original = v4.transaction

    def child(host, owner, manifest, *, fresh_default, recover=False, rollback=False):
        if args.mode != 'install':
            v4.ready(owner.observe(), manifest['candidate'])
        return original(host, owner, manifest,
                        fresh_default=lambda: install_default(host, fresh_default, f, root / 'payload',
                                                              spec, args.mode, args.include_stopped_inheritors),
                        recover=recover, rollback=rollback)

    v4.transaction = child
    try:
        return v4.main(args)
    finally:
        v4.transaction = original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release', type=Path, required=True)
    parser.add_argument('--release-sha256', required=True)
    parser.add_argument('--install-only', action='store_true')
    parser.add_argument('--include-stopped-inheritors', action='store_true')
    parser.add_argument('--accept-android-licenses', action='store_true')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--check', action='store_true')
    modes.add_argument('--recover-owned', action='store_true')
    modes.add_argument('--rollback-successor', action='store_true')
    modes.add_argument('--recover-cpu-default', dest='mode', action='store_const', const='recover')
    modes.add_argument('--rollback-cpu-default', dest='mode', action='store_const', const='rollback')
    parser.set_defaults(mode='install')
    args = parser.parse_args()
    if args.include_stopped_inheritors:
        need((args.install_only or args.mode != 'install') and not args.check
             and not args.recover_owned and not args.rollback_successor, 'explicit_pointer_operation')
    need(os.geteuid() == 0, 'root_required')
    d = release(args.release.read_bytes(), args.release_sha256, args.check)
    with tempfile.TemporaryDirectory(prefix='xenoid-cpu-pair-') as tmp:
        root = Path(tmp).resolve()
        v4, f, spec = prepare(root)
        result = execute(v4, f, spec, root, args)
        if args.check:
            return {**result, 'cpuDefaultChecked': True, 'cpuQualified': d['qualification'] is not None}
        return result


if __name__ == '__main__':
    print(json.dumps(main(), sort_keys=True))
