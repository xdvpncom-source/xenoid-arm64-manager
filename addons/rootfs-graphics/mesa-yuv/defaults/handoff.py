"""Select the prebuilt Mesa YUV generation under the existing DS locks.

The DS receipt remains the parent. Its original pointer reference is
updated only during a verified handback to DS. Existing device selections
are immutable across all normal operations, including recovery.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat

OWNER = 'functional-mesa-yuv'
PARENT = 'functional-cpu-vulkan-ds'
SCHEMA = 'dev.xenoid.future-mesa-yuv-default/v1'
PRIOR = 'e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf'
PRIOR_MANIFEST = 'a0821eb87cea543f7c9b8408f3cd940a2e8d1671a2fe52d92273b9088aa3882c'
NEW = '0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2'
MANIFEST = '072829c9ffa10ef96f6db026ec3aa8b3b26d604f06f6dbd7217b915d3b3d01ef'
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


def candidate(prebuilt, g, old):
    need(sha(g.canonical(old)) == PRIOR_MANIFEST and old['id'] == PRIOR, 'ds_required')
    raw = prebuilt.pinned(prebuilt.HERE / 'candidate.json', 7233, MANIFEST)
    spec = json.loads(raw)
    need(g.canonical(spec) == raw and spec['id'] == NEW and
         sha(g.canonical({k: v for k, v in spec.items() if k != 'id'})) == NEW, 'yuv_manifest')
    rows = {r['path']: r for r in spec['files']}
    need(len(rows) == len(spec['files']) == len(old['files']) == 27 and
         {k:v for k,v in spec.items() if k not in ('files','id')} ==
         {k:v for k,v in old.items() if k not in ('files','id')}, 'manifest_shape')
    for prior, row in zip(old['files'], spec['files'], strict=True):
        name = prior['path']
        expected = dict(prior)
        if name in prebuilt.INPUTS:
            need((prior['bytes'], prior['sha256']) == prebuilt.INPUTS[name][:2], 'old_library')
            expected.update(bytes=row['bytes'], sha256=row['sha256'])
        need(expected == row, 'unexpected_manifest_change')
    return spec


def decode(prebuilt, vk, old, spec, read):
    src = {r['path']: r for r in old['files']}
    dst = {r['path']: r for r in spec['files']}
    result = {}
    for key, (size, digest, delta_size, delta_sha) in prebuilt.INPUTS.items():
        raw = read(key, src[key])
        need(len(raw) == size and sha(raw) == digest, 'ds_library')
        delta = prebuilt.pinned(prebuilt.HERE / 'deltas' / (Path(key).name + '.bsdiff'),
                                delta_size, delta_sha)
        data = bytes(prebuilt.reconstruct(raw, delta, dst[key]['bytes']))
        need(sha(data) == dst[key]['sha256'], 'yuv_digest')
        if key in (vk.VK, vk.DRI):
            need(vk.abi(raw, key) == vk.abi(data, key), 'yuv_abi')
        result[key] = data
    need(len(result) == 3, 'yuv_libraries')
    return result


def exact(f, path, row):
    raw, ref = f.read(path, row['bytes'])
    need(ref['sha256'] == row['sha256'] and len(raw) == row['bytes']
         and stat.S_IMODE(ref['full9'][2]) == int(row['mode'], 8), 'payload_file_changed')
    return raw


def stage(f, g, root, source, spec, binaries, publish):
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
            data = binaries[key] if key in binaries else exact(f, source / key, row)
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
    need(g._versioned_manifest(root, NEW, MANIFEST) == spec, 'yuv_versioned')
    return True


def handoff(prebuilt, ds, vk, cpu, f, g, root, instances, registered, inherited, preserve, previous_delta, patch,
            mode, include=False):
    """Only call with the original install + instance locks and stable source."""
    need(mode in ('stage','status','select-default','rollback','recover'), 'yuv_mode')
    need(inherited <= set(registered), 'unregistered_inheritor')
    if inherited and mode in ('select-default', 'rollback', 'recover'):
        need(include is True, 'explicit_stopped_inheritance_required')
    # The pinned CPU reader already verified stopped ownership and the exact
    # committed allocation. Keep only a digest of those files in the journal.
    allocations = [f.read(instances / k / 'allocation.json', 65536)[1] for k in sorted(inherited)]
    inheritance = {'count': len(inherited), 'allocationRefsSha256': sha(g.canonical(allocations))}
    prefix = root.parent
    owner = prefix / OWNER
    parent = prefix / PARENT / 'state.json'
    grandparent = prefix / ds.PARENT / 'state.json'
    base = root / 'data/graphics/rootfs-patch.json'
    pointer = g._default_path(root)
    journal = owner / 'state.json'
    pending = pointer.with_name('.pending-default-' + NEW)
    returned = parent.with_name('.pending-return-' + NEW)
    need(not exists(pointer.with_name('.pending-default-' + ds.PRIOR))
         and not exists((prefix / 'functional-cpu-pair/state.json').with_name('.pending-return-' + ds.PRIOR))
         and not exists(pointer.with_name('.cpu-default-pending-' + cpu.CURRENT))
         and not exists(pointer.with_name('.pending-default-' + PRIOR))
         and not exists(grandparent.with_name('.pending-return-' + PRIOR)), 'pending_parent')
    base_ref = f.read(base, 65536)[1]
    need(base_ref['sha256'] == f.BASE, 'base_changed')
    old = g._versioned_manifest(root, PRIOR, PRIOR_MANIFEST)
    source = g._payload(root, old)
    spec = candidate(prebuilt, g, old)
    ids = {PRIOR: ('ds', PRIOR_MANIFEST), NEW: ('yuv', MANIFEST)}

    def parent_status():
        outcome = ds.handoff(vk, cpu, f, g, root, instances, registered, inherited, preserve,
                             previous_delta, patch, 'status')
        need(outcome['ok'] and not outcome['changed'] and outcome['patchId'] == PRIOR
             and outcome['phase'] == 'complete', 'parent_not_verified')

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

    grand_raw, grand_ref = f.read(grandparent, 65536)
    grand = json.loads(grand_raw)
    need(g.canonical(grand) == grand_raw and grand['schema'] == vk.SCHEMA
         and grand['goal'] == grand['candidate'] == ds.PRIOR
         and grand['phase'] == 'complete', 'prior_chain')
    pair_raw, pair_ref = f.read(prefix / 'functional-cpu-pair/state.json', 65536)
    pair = json.loads(pair_raw)
    need(g.canonical(pair) == pair_raw and pair['schema'] == cpu.STATE
         and pair['goal'] == pair['candidate'] == cpu.CURRENT and pair['phase'] == 'complete'
         and grand['parentAfter'] == grand['original'] == pair_ref
         and f.read(grandparent.parent / (pair_ref['sha256'] + '.json'), 65536)[0] == pair_raw,
         'cpu_parent_history')
    original_v1 = g._versioned_manifest(root, cpu.CURRENT, cpu.MANIFEST)
    original_v2 = g._versioned_manifest(root, ds.PRIOR, ds.PRIOR_MANIFEST)
    need(vk.candidate(cpu, original_v1) == original_v2 and ds.candidate(cpu, original_v2) == old,
         'prior_payload')
    for previous in (original_v1, original_v2):
        g._payload(root, previous)

    def prior():
        data, ref = f.read(parent, 65536)
        rec = json.loads(data)
        need(g.canonical(rec) == data and rec['schema'] == ds.SCHEMA and rec['phase'] == 'complete'
             and rec['goal'] == rec['candidate'] == PRIOR
             and rec['before']['value']['patchId'] == ds.PRIOR
             and rec['parentAfter'] == rec['original'] == grand_ref
             and rec['prepared']['sha256'] == sha(target(PRIOR))
             and g.canonical(rec['after']['value']) == target(PRIOR), 'parent_not_installed')
        backup = parent.parent / (grand_ref['sha256'] + '.json')
        need(f.read(backup, 65536)[0] == grand_raw, 'parent_history')
        return data, ref, rec

    current, key = snapshot()
    raw1, ref1, rec1 = prior()
    raw, receipt = f.read(journal, 65536) if exists(journal) else (None, None)
    if raw is not None:
        rec = json.loads(raw)
        need(raw == g.canonical(rec) and rec['schema'] == SCHEMA and rec['candidate'] == NEW
             and rec['goal'] in ids and rec['phase'] in ('prepared', 'returning', 'complete'),
             'yuv_journal')
        need(rec['before']['value']['patchId'] in ids and rec['goal'] != rec['before']['value']['patchId']
             and rec['prepared']['sha256'] == sha(target(rec['goal'])), 'yuv_transition')
        prior1 = rec['original']['sha256']
        need(re.fullmatch('[0-9a-f]{64}', prior1) and rec['original']['path'] == str(parent), 'parent_scope')
        backup = f.read(owner / (prior1 + '.json'), 65536)[0]
        need(sha(backup) == prior1, 'parent_backup')
        if rec['phase'] == 'complete':
            need(current == rec['after'] and key == rec['goal'] and ref1 == rec['parentAfter'],
                 'owned_pointer_changed')
            need(rec1 == (json.loads(backup) if key == NEW else {**json.loads(backup), 'after': current}),
                 'yuv_parent_changed')
        else:
            need(current == rec['before'] or
                 (key == rec['goal'] and cpu.pointer_matches(current['ref'], rec['prepared'])),
                 'interrupted_pointer_changed')
            need(ref1 == rec['original'] or
                 (rec['phase'] == 'returning' and cpu.pointer_matches(ref1, rec['handoff'])),
                 'interrupted_parent_changed')
    else:
        rec = None
        need(key == PRIOR, 'unowned_default')
    phase = rec['phase'] if rec else 'initial'
    interrupted = phase in ('prepared', 'returning')
    if not interrupted and key == PRIOR:
        need(rec1['after'] == current, 'parent_pointer_changed')
        parent_status()
    if not interrupted:
        need(not exists(returned), 'unexpected_parent_stage')
    before = vk.selections(f, g, root, instances, registered, inherited, key)

    def verify(expected):
        preserve()
        for ref in allocations:
            f.checked(ref)
        f.checked(pair_ref)
        f.checked(grand_ref)
        f.checked(base_ref)
        need(f.pointer_snapshot(g, root) == expected
             and vk.selections(f, g, root, instances, registered, inherited,
                               expected['value']['patchId']) == before, 'preservation_failed')

    def result(active, changed=False):
        return {'ok': not interrupted, 'patchId': active, 'default': ids[active][0],
                'changed': changed, 'staged': staged, 'phase': phase,
                'stoppedInheritors': len(inherited), 'futureInstancesOnly': not inherited,
                'stoppedDefaultSelectionsChanged': len(inherited) if changed and mode != 'stage' else 0,
                'existingInstancesChanged': False,
                'rollbackAvailable': not interrupted and active == NEW}

    if interrupted:
        need(mode in ('recover', 'status'), 'explicit_recovery_required')
        need(rec['instances'] == before, 'recovery_instances_changed')
        need(rec.get('stoppedInheritance') == inheritance or
             ('stoppedInheritance' not in rec and not inherited), 'recovery_inheritance_changed')
    # Already-published payloads are read and hash-checked in place. Only
    # reconstruct the three prebuilt libraries for a missing payload.
    staged = stage(f, g, root, source, spec, {}, False)
    need(staged or not rec, 'missing_generation')
    if mode == 'stage' and not staged:
        binaries = decode(prebuilt, vk, old, spec, lambda k, row: exact(f, source / k, row))
        verify(current)
        f.checked(ref1)
        staged = stage(f, g, root, source, spec, binaries, True)
        verify(current)
        f.checked(ref1)
        return result(key, True)
    if mode in ('stage', 'status') or (mode == 'recover' and not interrupted):
        verify(current)
        f.checked(ref1)
        return result(key)
    if mode != 'recover':
        goal = NEW if mode == 'select-default' else PRIOR
        if goal == key:
            verify(current)
            f.checked(ref1)
            return result(key)
        need(staged, 'stage_required')
        verify(current)
        f.checked(ref1)
        f.directory(owner)
        vk.archive(f, g, owner / (sha(raw1) + '.json'), raw1)
        if raw is not None:
            vk.archive(f, g, owner / (sha(raw) + '.json'), raw)
            f.checked(receipt)
        else:
            need(not exists(journal), 'unexpected_journal')
        vk.archive(f, g, pending, target(goal))
        prepared = f.read(pending, 4096)[1]
        rec = {'schema': SCHEMA, 'phase': 'prepared', 'goal': goal, 'candidate': NEW,
               'before': current, 'prepared': prepared, 'original': ref1,
               'instances': before, 'stoppedInheritance': inheritance,
               'previous': sha(raw) if raw else None}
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
    if goal == PRIOR:
        if rec['phase'] == 'prepared':
            f.checked(rec['original'])
            restored = g.canonical({**rec1, 'after': after})
            vk.archive(f, g, returned, restored)
            rec = {**rec, 'phase': 'returning', 'handoff': f.read(returned, 65536)[1], 'after': after}
            g._write(journal, rec)
        need(rec['after'] == after and rec['handoff']['path'] == str(returned), 'handback_pointer')
        if ref1 == rec['original']:
            need(f.checked(rec['handoff']) == g.canonical({**rec1, 'after': after}), 'handback_staging')
            verify(after)
            f.checked(rec['original'])
            os.replace(returned, parent)
            f.sync(parent.parent)
        _, ref1, rec1 = prior()
        saved = f.read(owner / (rec['original']['sha256'] + '.json'), 65536)[0]
        need(not exists(returned) and cpu.pointer_matches(ref1, rec['handoff'])
             and sha(saved) == rec['original']['sha256']
             and rec1 == {**json.loads(saved), 'after': after}, 'parent_handback')
        parent_status()
    else:
        need(rec['phase'] == 'prepared' and ref1 == rec['original'], 'parent_changed')
    verify(after)
    f.checked(ref1)
    need(f.read(journal, 65536)[0] == g.canonical(rec), 'journal_changed')
    phase, interrupted = 'complete', False
    g._write(journal, {**rec, 'phase': phase, 'after': after, 'parentAfter': ref1})
    return result(goal, True)


def invoke(prebuilt, ds, vk, cpu, f, provider, previous_delta, patch, mode, *, host=None, include=False):
    """Reuse the original lock, host snapshot, registry, reader and instance locks."""
    p = host.P if host else provider
    root = host.upstream if host else p.ROOT
    instances = p.STATE / 'instances'
    prefix = root.parent
    journal = prefix / OWNER / 'state.json'
    if host:
        need(prefix == host.base.parent, 'host_scope')
    lock = contextlib.nullcontext() if host else vk.install_lock(prefix / 'functional-default/install.lock')
    lease = contextlib.nullcontext() if host and host.own_reader_plan else p.hold(root)
    with lock, lease, contextlib.contextmanager(f.graphics)(root) as (g, refs):
        before = host.snapshot() if host else p.snapshot(root)
        state = p.scope()
        owned, _, registry, _ = state
        registered = {c['instance'] for c in owned}
        registered.update(k for k, v in registry.get('leases', {}).items() if v.get('state') == 'committed')
        inherited = cpu.inheritors(owned, registry, instances, f)
        stopped = registered - {c['instance'] for c in owned if c['running']}

        def preserve():
            if host:
                host.compare(before, host.snapshot())
            else:
                p.compare(before, p.snapshot(root))
            need(state == p.scope() and cpu.inheritors(owned, registry, instances, f) == inherited,
                 'host_scope_changed')
            for ref in refs.values():
                f.checked(ref)

        def action(operation):
            return handoff(prebuilt, ds, vk, cpu, f, g, root, instances, registered, inherited, preserve,
                           previous_delta, patch, operation, include)

        with cpu.hold_stopped(instances, stopped, f):
            if mode == 'install':
                need(not inherited or include is True, 'explicit_stopped_inheritance_required')
                staged = action('stage')
                need(staged['ok'] and staged['staged'], 'yuv_stage_incomplete')
                result = action('select-default')
                need(result['ok'] and result['patchId'] == NEW, 'yuv_selection_incomplete')
                return result
            result = action(mode)
            if mode in ('rollback', 'recover') and result['ok'] and result['patchId'] == PRIOR and exists(journal):
                # The verified parent is back in control. Archive the closed
                # receipt before allowing any operation on an older generation.
                raw, ref = f.read(journal, 65536)
                receipt = json.loads(raw)
                need(receipt['phase'] == 'complete' and receipt['goal'] == PRIOR
                     and receipt['after'] == f.pointer_snapshot(g, root), 'yuv_not_returned')
                f.checked(receipt['parentAfter'])
                vk.archive(f, g, journal.parent / (sha(raw) + '.json'), raw)
                preserve()
                f.checked(ref)
                journal.unlink()
                f.sync(journal.parent)
            return result
