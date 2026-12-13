#!/usr/bin/python3 -I
"""Offline, additive CPU Vulkan v2 host default. Never writes to an instance."""
import argparse
import bz2
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import types

HERE = Path(__file__).absolute().parent
PINS = {
    'cpu-pair.py': 'a4374ec5c7c4c6c00d4ec6f93c9e517b7ddca64535b07011d10bb50d21437727',
    'fresh-default.py': 'bf2f3cab3af6a0aba4642c7e9759b6a506fe6a5539779e1a228aadc5913a4d98',
    'preservation.py': '8ba979149bd26f132951b035a07b311f3689cbd00e1c5f37ed711baa83646cea',
    'lvp-v1-layout.bsdiff': '189989c9eae2cca77d482653ea4764be84d1e19bafb905e3689959998256744c',
}
VK = 'vendor/lib64/hw/vulkan.lvp.so'
DRI = 'vendor/lib64/libgallium_dri.so'
NEW = '931d437ff622ccc7bf3a44bc2d1f4c7023202f4dd2c426583e2e5d4b07b2608d'
MANIFEST = '2039f2086d8c7d0513be32b38ee967b393cf1dba4598454260955db961de6683'
VULKAN = 'ea7915f5acc2feb7e9f3d2f01b0b13ece93fdb40cf234b2f4d14c34d7e83afe5'
BASELINE = '4c667e629bb012329504405621244b92ec13e9b74deef24535e677a5aca811ec'
SCHEMA = 'dev.xenoid.future-cpu-vulkan-default/v2'
exists = os.path.lexists


def need(ok, code):
    if not ok:
        raise RuntimeError(code)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def trusted(path, directory=False):
    st = path.lstat()
    kind = stat.S_ISDIR(st.st_mode) if directory else (stat.S_ISREG(st.st_mode) and st.st_nlink == 1)
    need(kind and st.st_uid == 0 and not st.st_mode & 0o022 and path.resolve(strict=True) == path,
         'untrusted_file_or_directory')
    return st


def inputs(folder):
    trusted(folder, True)
    files = {}
    for name, pin in PINS.items():
        path = folder / name
        need(trusted(path).st_size <= 200000, 'input_size')
        raw = path.read_bytes()
        need(sha(raw) == pin, 'input_hash')
        files[name] = raw

    def load(name):
        mod = types.ModuleType(name[:-3])
        mod.__file__ = str(folder / name)
        exec(compile(files[name], mod.__file__, 'exec'), mod.__dict__)
        return mod
    return load('cpu-pair.py'), load('fresh-default.py'), load('preservation.py'), files['lvp-v1-layout.bsdiff']


def candidate(cpu, baseline):
    need(sha(cpu.encode(baseline)) == cpu.MANIFEST and baseline['id'] == cpu.CURRENT, 'v1_manifest')
    result = json.loads(cpu.encode(baseline))
    rows = {r['path']: r for r in result['files']}
    need(len(rows) == len(result['files']) == 27 and rows[VK]['sha256'] == BASELINE, 'v1_files')
    rows[VK].update(bytes=11858080, sha256=VULKAN)
    result.pop('id')
    result['id'] = sha(cpu.encode(result))
    need(result['id'] == NEW and sha(cpu.encode(result)) == MANIFEST, 'v2_manifest')
    return result


def rebuild(old, patch):
    need(sha(old) == BASELINE and sha(patch) == PINS['lvp-v1-layout.bsdiff'], 'delta_input')
    magic, nc, nd, nout = struct.unpack_from('<8sQQQ', patch)
    need(magic == b'BSDIFF40' and nout == 11858080, 'delta_header')
    control = bz2.decompress(patch[32:32 + nc])
    data = bz2.decompress(patch[32 + nc:32 + nc + nd])
    need(len(data) == nout and not bz2.decompress(patch[32 + nc + nd:]), 'delta_stream')
    result, offset = bytearray(), 0
    for span, extra, jump in struct.iter_unpack('<QQQ', control):
        start = len(result)
        need(not extra and 0 <= offset <= len(old) - span and start + span <= nout, 'delta_run')
        result.extend((a + b) & 255 for a, b in zip(old[offset:offset + span], data[start:start + span]))
        offset += span + (-(jump & ((1 << 63) - 1)) if jump >> 63 else jump)
    need(len(result) == nout and sha(result) == VULKAN, 'delta_result')
    return bytes(result)


def abi(raw, library):
    """Compare dynamic linkage and exported ABI of the pinned CPU libraries."""
    ident, kind, machine, version, _, _, off, _, size, _, _, stride, count, _ = struct.unpack_from(
        '<16sHHIQQQIHHHHHH', raw)
    need(ident[:7] == b'\x7fELF\x02\x01\x01' and (kind, machine, version, size, stride) ==
         (3, 183, 1, 64, 64) and 1 < count < 4096 and off + stride * count <= len(raw), 'elf_arm64')
    sections = [struct.unpack_from('<IIQQQQIIQQ', raw, off + i * stride) for i in range(count)]

    def content(section):
        start, length = section[4:6]
        need(start + length <= len(raw), 'elf_bounds')
        return raw[start:start + length]

    def records(kind, fmt):
        section, = [s for s in sections if s[1] == kind]
        strings = sections[section[6]]
        need(section[9] == struct.calcsize(fmt) and strings[1] == 3, 'elf_table')
        pool = content(strings)
        return struct.iter_unpack(fmt, content(section)), lambda i: pool[i:pool.index(b'\0', i)]

    dynamic, lookup = records(6, '<qQ')
    entries = list(dynamic)
    need([lookup(x) for k, x in entries if k == 14] == [Path(library).name.encode()], 'elf_soname')
    deps = [lookup(x) for k, x in entries if k == 1]
    need({b'libLLVM.so', b'libc.so'} <= set(deps) and b'llvmpipe' in raw, 'elf_cpu')
    symbols, name = records(11, '<IBBHQQ')
    exports = sorted((name(i), info, vis, n if info & 15 != 2 else 0)
                     for i, info, vis, index, _, n in symbols if index and info >> 4 and vis & 3 in (0, 3))
    expected = ({b'HMI', b'vk_icdGetInstanceProcAddr', b'vk_icdNegotiateLoaderICDInterfaceVersion'}
                if library == VK else {b'driBindContext', b'driCopyContext'})
    need(expected <= {x[0] for x in exports}, 'elf_exports')
    return deps, exports


def exact(f, path, row):
    raw, ref = f.read(path, row['bytes'])
    need(ref['sha256'] == row['sha256'] and len(raw) == row['bytes']
         and stat.S_IMODE(ref['full9'][2]) == int(row['mode'], 8), 'payload_file_changed')
    return raw


def stage(f, g, root, source, spec, vk, publish):
    """One new payload only. Resume an interrupted copy without editing published files."""
    dest = source.parent / NEW
    work = dest.with_name('.pending-' + NEW)
    versioned = g._versioned_path(root, NEW)
    rows = {r['path']: r for r in spec['files']}
    if exists(versioned):
        need(g._versioned_manifest(root, NEW, MANIFEST) == spec and exists(dest), 'orphan_manifest')
    if exists(dest):
        need(not exists(work), 'staging_conflict')
        g._payload(root, spec)
    else:
        missing = set(rows)
        if exists(work):
            trusted(work, True)
            dirs = {p.as_posix() for key in rows for p in Path(key).parents}
            for p in work.rglob('*'):
                key = p.relative_to(work).as_posix()
                if key in dirs:
                    trusted(p, True)
                else:
                    need(key in rows, 'unexpected_staged_file')
                    exact(f, p, rows[key])
                    missing.remove(key)
        disk = os.statvfs(source.parent)
        required = sum(rows[k]['bytes'] for k in missing) + 32 * 1024**2
        need(disk.f_bavail * disk.f_frsize >= required, 'staging_space')
        if not publish:
            return False
        f.directory(work)
        for key in sorted(missing):
            row, path = rows[key], work / key
            data = vk if key == VK else exact(f, source / key, row)
            f.directory(path.parent)
            # Atomic writer's private temporary is outside the payload layout.
            pending = work.with_name(work.name + '-file')
            if exists(pending):
                need(f.read(pending, row['bytes'])[0] == data, 'staging_file_conflict')
            else:
                g._write_bytes(pending, data)
            with pending.open('rb') as stream:
                os.fchmod(stream.fileno(), int(row['mode'], 8))
                os.fsync(stream.fileno())
            need(not exists(path), 'staging_file_changed')
            os.rename(pending, path)
            f.sync(path.parent)
            f.sync(work.parent)
        g._validate_payload(work, spec)
        __import__(g.__package__ + '.graphics_abi', fromlist=['validate_payload']).validate_payload(work)
        need(not exists(dest), 'payload_conflict')
        os.rename(work, dest)
        f.sync(dest.parent)
        g._payload(root, spec)
    if not exists(versioned):
        if not publish:
            return False
        f.directory(versioned.parent)
        g._write(versioned, spec)
    need(g._versioned_manifest(root, NEW, MANIFEST) == spec, 'v2_versioned')
    return True


@contextlib.contextmanager
def install_lock(path):
    info = trusted(path)
    need(not info.st_mode & 0o077, 'install_lock_permissions')
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        need(os.path.samestat(info, os.fstat(fd)) and os.path.samestat(info, path.lstat()), 'install_lock_changed')
        yield
        need(os.path.samestat(info, path.lstat()), 'install_lock_changed')
    finally:
        os.close(fd)


def selections(f, g, root, instances, registered, inherited, active):
    """Same records as v1. A recorded or disabled device can never become an inheritor."""
    need(inherited <= set(registered), 'unregistered_inheritor')
    records = f.existing_states(instances)
    names = {Path(p).relative_to(instances).parts[0] for p in records} | set(registered)
    if exists(instances):
        names.update(p.name for p in instances.iterdir() if exists(p / 'allocation.json'))
    result = {}
    for key in sorted(names):
        need(re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', key), 'instance_name')
        state = instances / key / 'graphics-patch'
        if key in inherited:
            need(not exists(state) and g.manifest(root, state_path=state)['id'] == active,
                 'unexpected_inheritance')
            result[key] = 'inherits-host-default'
        else:
            need(not exists(state / g.JOURNAL), 'pending_operation')
            need((state / g.RECEIPT).is_file() or (state / g.DISABLED).is_file(), 'unrecorded_instance')
            result[key] = sha(g.canonical(f.recorded_selection(g, root, state)))
    return sha(g.canonical([records, result]))


def archive(f, g, path, raw):
    if not exists(path):
        g._write_bytes(path, raw)
    need(f.read(path, 65536)[0] == raw, 'archive_collision')


def handoff(cpu, f, g, root, owner, parent, instances, registered, inherited, preserve, patch,
            mode, include=False):
    base = root / 'data/graphics/rootfs-patch.json'
    pointer = g._default_path(root)
    journal = owner / 'state.json'
    pending = pointer.with_name('.pending-default-' + NEW)
    returned = parent.with_name('.pending-return-' + NEW)
    need(not exists(pointer.with_name('.cpu-default-pending-' + cpu.CURRENT)), 'pending_v1')
    base_ref = f.read(base, 65536)[1]
    need(base_ref['sha256'] == f.BASE, 'base_changed')
    old = g._versioned_manifest(root, cpu.CURRENT, cpu.MANIFEST)
    source = g._payload(root, old)
    spec = candidate(cpu, old)
    old_rows = {r['path']: r for r in old['files']}
    original_vk = exact(f, source / VK, old_rows[VK])
    abi(exact(f, source / DRI, old_rows[DRI]), DRI)
    vk = rebuild(original_vk, patch)
    need(abi(original_vk, VK) == abi(vk, VK), 'vulkan_abi_changed')
    ids = {cpu.CURRENT: ('v1', cpu.MANIFEST), NEW: ('v2', MANIFEST)}

    def target(key):
        return g.canonical({'schema': g.DEFAULT_SCHEMA, 'patchId': key,
                            'manifestSha256': ids[key][1], 'baseManifestSha256': f.BASE})

    def snapshot():
        active = f.pointer_snapshot(g, root)
        need(active['present'], 'no_baseline')
        key = active['value']['patchId']
        need(key in ids and f.checked(active['ref']) == target(key)
             and g._default_manifest(root, base)['id'] == key, 'unrecognized_default')
        return active, key

    def v1():
        raw, ref = f.read(parent, 65536)
        rec = json.loads(raw)
        need(g.canonical(rec) == raw and rec['schema'] == cpu.STATE and rec['phase'] == 'complete'
             and rec['goal'] == rec['candidate'] == cpu.CURRENT
             and rec['after']['value']['patchId'] == cpu.CURRENT, 'v1_not_installed')
        prior = g.canonical({'schema': g.DEFAULT_SCHEMA, 'patchId': cpu.PREVIOUS,
                             'manifestSha256': f.MANIFEST, 'baseManifestSha256': f.BASE})
        need(rec['oldPointer'].encode() == prior and rec['oldSha256'] == sha(prior), 'v1_history')
        return raw, ref, rec

    current, key = snapshot()
    raw1, ref1, rec1 = v1()
    raw, receipt = f.read(journal, 65536) if exists(journal) else (None, None)
    if raw is not None:
        rec = json.loads(raw)
        need(raw == g.canonical(rec) and rec['schema'] == SCHEMA and rec['candidate'] == NEW
             and rec['goal'] in ids and rec['phase'] in ('prepared', 'returning', 'complete'),
             'v2_journal')
        need(rec['before']['value']['patchId'] in ids and rec['goal'] != rec['before']['value']['patchId']
             and rec['prepared']['sha256'] == sha(target(rec['goal'])), 'v2_transition')
        prior1 = rec['original']['sha256']
        need(re.fullmatch('[0-9a-f]{64}', prior1) and rec['original']['path'] == str(parent), 'v1_scope')
        backup = f.read(owner / (prior1 + '.json'), 65536)[0]
        need(sha(backup) == prior1, 'v1_backup')
        if rec['phase'] == 'complete':
            need(current == rec['after'] and key == rec['goal'] and ref1 == rec['parentAfter'],
                 'owned_pointer_changed')
        else:
            need(current == rec['before'] or
                 (key == rec['goal'] and cpu.pointer_matches(current['ref'], rec['prepared'])),
                 'interrupted_pointer_changed')
            need(ref1 == rec['original'] or
                 (rec['phase'] == 'returning' and cpu.pointer_matches(ref1, rec['handoff'])),
                 'interrupted_parent_changed')
    else:
        rec = None
        need(key == cpu.CURRENT, 'unowned_default')
    phase = rec['phase'] if rec else 'initial'
    interrupted = phase in ('prepared', 'returning')
    if not interrupted and key == cpu.CURRENT:
        need(rec1['after'] == current, 'v1_pointer_changed')
    if not interrupted:
        need(not exists(returned), 'unexpected_parent_stage')
    before = selections(f, g, root, instances, registered, inherited, key)

    def verify(expected):
        preserve()
        f.checked(base_ref)
        need(f.pointer_snapshot(g, root) == expected and
             selections(f, g, root, instances, registered, inherited,
                        expected['value']['patchId']) == before, 'preservation_failed')

    def result(active, changed=False):
        return {'ok': not interrupted, 'patchId': active, 'default': ids[active][0],
                'changed': changed, 'staged': staged, 'phase': phase, 'stoppedInheritors': len(inherited),
                'futureInstancesOnly': not inherited, 'existingInstancesChanged': False,
                'rollbackAvailable': not interrupted and active == NEW}

    if interrupted:
        need(mode in ('recover', 'status'), 'explicit_recovery_required')
        need(rec['instances'] == before, 'recovery_instances_changed')
    if inherited and mode in ('select-default', 'rollback', 'recover'):
        need(include, 'explicit_stopped_inheritance_required')
    staged = stage(f, g, root, source, spec, vk, False)
    need(staged or not rec, 'missing_generation')
    if mode == 'stage' and not staged:
        verify(current)
        f.checked(ref1)
        staged = stage(f, g, root, source, spec, vk, True)
        verify(current)
        f.checked(ref1)
        return result(key, True)
    if mode in ('check', 'stage', 'status') or (mode == 'recover' and not interrupted):
        verify(current)
        f.checked(ref1)
        return result(key)
    if mode != 'recover':
        goal = NEW if mode == 'select-default' else cpu.CURRENT
        need(mode in ('select-default', 'rollback'), 'mode')
        if goal == key:
            verify(current)
            f.checked(ref1)
            return result(key)
        need(staged, 'stage_required')
        verify(current)
        f.checked(ref1)
        f.directory(owner)
        archive(f, g, owner / (sha(raw1) + '.json'), raw1)
        if raw is not None:
            archive(f, g, owner / (sha(raw) + '.json'), raw)
            f.checked(receipt)
        else:
            need(not exists(journal), 'unexpected_journal')
        archive(f, g, pending, target(goal))
        prepared = f.read(pending, 4096)[1]
        rec = {'schema': SCHEMA, 'phase': 'prepared', 'goal': goal, 'candidate': NEW,
               'before': current, 'prepared': prepared, 'original': ref1,
               'instances': before, 'previous': sha(raw) if raw else None}
        verify(current)
        f.checked(ref1)
        g._write(journal, rec)
    goal = rec['goal']
    need(f.read(journal, 65536)[0] == g.canonical(rec), 'journal_changed')
    if current == rec['before']:
        need(rec['phase'] == 'prepared' and f.checked(rec['prepared']) == target(goal)
             and rec['prepared']['path'] == str(pending), 'prepared_changed')
        verify(current)
        f.checked(rec['original'])
        os.replace(pending, pointer)
        f.sync(pointer.parent)
    after, actual = snapshot()
    need(not exists(pending) and actual == goal and cpu.pointer_matches(after['ref'], rec['prepared']),
         'installed_pointer')
    verify(after)
    if goal == cpu.CURRENT:
        # Only ctime/physical evidence of the restored pointer is renewed. Keep the
        # complete original v1 receipt under its digest, never relax its full9 checks.
        if rec['phase'] == 'prepared':
            f.checked(rec['original'])
            restored = g.canonical({**rec1, 'after': after})
            archive(f, g, returned, restored)
            rec = {**rec, 'phase': 'returning', 'handoff': f.read(returned, 65536)[1], 'after': after}
            g._write(journal, rec)
        need(rec['after'] == after and rec['handoff']['path'] == str(returned), 'handback_pointer')
        if ref1 == rec['original']:
            need(f.checked(rec['handoff']) == g.canonical({**rec1, 'after': after}), 'handback_staging')
            verify(after)
            f.checked(rec['original'])
            os.replace(returned, parent)
            f.sync(parent.parent)
        _, ref1, rec1 = v1()
        saved = f.read(owner / (rec['original']['sha256'] + '.json'), 65536)[0]
        need(not exists(returned) and cpu.pointer_matches(ref1, rec['handoff'])
             and sha(saved) == rec['original']['sha256']
             and rec1 == {**json.loads(saved), 'after': after}, 'v1_handback')
        # Call the exact installed-v1 idempotent branch. It must not publish files.
        prior = cpu.switch(f, g, root, parent.parent, instances, registered, None, old,
                           mode='install', preserve=preserve, inheriting=inherited)
        need(prior['ok'] and not prior['changed'] and prior['patchId'] == cpu.CURRENT, 'v1_check')
    else:
        need(rec['phase'] == 'prepared' and ref1 == rec['original'], 'v1_changed')
    verify(after)
    f.checked(ref1)
    need(f.read(journal, 65536)[0] == g.canonical(rec), 'journal_changed')
    phase, interrupted = 'complete', False
    g._write(journal, {**rec, 'phase': phase, 'after': after, 'parentAfter': ref1})
    return result(goal, True)


def execute(cpu, f, p, patch, mode, include):
    root, instances = p.ROOT, p.STATE / 'instances'
    prefix = root.parent
    owner = prefix / 'functional-cpu-vulkan-v2'
    parent = prefix / 'functional-cpu-pair/state.json'
    with install_lock(prefix / 'functional-default/install.lock'), p.hold(root), \
         contextlib.contextmanager(f.graphics)(root) as (g, refs):
        before = p.snapshot(root)
        state = p.scope()
        owned, _, registry, _ = state
        registered = {c['instance'] for c in owned}
        registered.update(k for k, v in registry.get('leases', {}).items() if v.get('state') == 'committed')
        inherited = cpu.inheritors(owned, registry, instances, f)
        stopped = registered - {c['instance'] for c in owned if c['running']}

        def preserve():
            p.compare(before, p.snapshot(root))
            need(state == p.scope() and cpu.inheritors(owned, registry, instances, f) == inherited,
                 'host_scope_changed')
            for ref in refs.values():
                f.checked(ref)

        with cpu.hold_stopped(instances, stopped, f):
            return handoff(cpu, f, g, root, owner, parent, instances, registered, inherited,
                           preserve, patch, mode, include)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ('check', 'status', 'stage', 'select-default', 'rollback', 'recover'):
        modes.add_argument('--' + mode, action='store_const', dest='mode', const=mode)
    parser.add_argument('--include-stopped-inheritors', action='store_true')
    args = parser.parse_args()
    need(os.geteuid() == 0, 'root_required')
    os.umask(0o077)
    sys.dont_write_bytecode = True
    os.environ.clear()
    os.environ.update(PATH='/usr/sbin:/usr/bin:/sbin:/bin', HOME='/root', LANG='C')
    trusted(Path(__file__).absolute())
    return execute(*inputs(HERE), args.mode, args.include_stopped_inheritors)


if __name__ == '__main__':
    try:
        outcome = main()
    except Exception as exc:
        # Do not publish host paths, command output, registry data or instance names.
        error = str(exc)
        code = 'busy' if isinstance(exc, BlockingIOError) else type(exc).__name__
        if isinstance(exc, (ValueError, RuntimeError)) and re.fullmatch('[a-z0-9_]{2,100}', error):
            code = error
        outcome = {'ok': False, 'error': code}
    print(json.dumps(outcome, sort_keys=True))
    sys.exit(0 if outcome['ok'] else 1)
