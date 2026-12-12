"""Publish an absent graphics default or verify an exact existing selection.

No image, instance receipt, input service, SDK or source file is modified here.
The caller holds the existing installer and Native preservation locks.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import types

SCHEMA = 'dev.xenoid.fresh-graphics-default-owner/v1'
BASE = 'd22029150723e45cd336d3d7e909605ce38f329c14e7b139ad9991f0359913c8'
MANIFEST = '63234058e7ac2fe83a2cddd364e44e7f4521171601664855b3d3324a66680ec4'
PATCH = '4349e17d77942f3f2205105002f3c161a38dde663396f962f26b0e78593022f0'
GRAPHICS = ('a5db8c731374934e0a651bc5e43d644825505c37c3bf2f87cd326a7637b633e6', 56948)
ABI = ('c367cfefea95de88c4a78566b90cd96d1b8badc4de8a47508fadb0381768446f', 5645)

def need(value, code):
    if not value:
        raise RuntimeError('fresh_graphics_default_' + code)

def sha(raw): return hashlib.sha256(raw).hexdigest()
def encoded(value): return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()
def stamp(s): return (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid, s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

def sync(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try: os.fsync(fd)
    finally: os.close(fd)

def directory(path):
    path = Path(path)
    if not path.exists():
        directory(path.parent); sync(path.parent); path.mkdir(mode=0o700); sync(path); sync(path.parent)
    s = path.lstat()
    need(path.resolve(strict=True) == path and stat.S_ISDIR(s.st_mode) and s.st_uid == os.geteuid()
         and not s.st_mode & 0o022, 'directory_trust')

def read(path, maximum=2 * 1024**2):
    path = Path(path); before = path.lstat()
    need(path.resolve(strict=True) == path and stat.S_ISREG(before.st_mode)
         and before.st_uid == os.geteuid() and before.st_nlink == 1
         and not before.st_mode & 0o022 and before.st_size <= maximum, 'file_trust')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        need(stamp(os.fstat(stream.fileno())) == stamp(before), 'file_open_changed')
        raw = stream.read(maximum + 1); after = os.fstat(stream.fileno())
    need(stamp(before) == stamp(after) == stamp(path.lstat()) and len(raw) == before.st_size, 'file_changed')
    return raw, {'path': str(path), 'sha256': sha(raw), 'bytes': len(raw), 'full9': list(stamp(after))}

def checked(ref):
    raw, current = read(ref['path'], max(ref['bytes'], 1))
    need(current == ref, 'physical_reference_changed'); return raw

def save(path, value, *, raw=False):
    path = Path(path); data = value if raw else encoded(value)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(data); stream.flush(); os.fsync(stream.fileno())
    sync(path.parent); return read(path, max(len(data), 1))[1]

def process(pid):
    try: raw = Path('/proc', str(pid), 'stat').read_bytes()
    except FileNotFoundError: return None
    need(len(raw) <= 8192, 'owner_stat_bound'); fields = raw[raw.rfind(b')') + 2:].split()
    need(len(fields) > 19, 'owner_stat_shape')
    return None if fields[0] in (b'Z', b'X') else {'pid': pid, 'startTicks': fields[19].decode()}

def graphics(root):
    """Use actual installed source paths in an isolated import namespace."""
    root = Path(root); folder = root / 'src/xenoid'; refs = {}
    for name, pin in (('graphics_patch.py', GRAPHICS), ('graphics_abi.py', ABI)):
        raw, ref = read(folder / name); need((sha(raw), len(raw)) == pin, 'current128_graphics_source'); refs[name] = ref
    name = '_xenoid_fresh_graphics_' + GRAPHICS[0]; package = types.ModuleType(name)
    package.__path__ = [str(folder)]; sys.modules[name] = package
    try:
        spec = importlib.util.spec_from_file_location(name + '.graphics_patch', folder / 'graphics_patch.py')
        module = importlib.util.module_from_spec(spec); sys.modules[spec.name] = module; spec.loader.exec_module(module)
        yield module, refs
    finally:
        for key in list(sys.modules):
            if key == name or key.startswith(name + '.'): sys.modules.pop(key, None)

def existing_states(state_root):
    """Retain every present instance graphics record without inventing a roster."""
    root = Path(state_root); result = {}
    if not root.exists(): return result
    for folder in sorted(root.iterdir()):
        if not re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', folder.name): continue
        graphics_state = folder / 'graphics-patch'
        if not graphics_state.exists(): continue
        for leaf in sorted(graphics_state.rglob('*')):
            s = leaf.lstat()
            if stat.S_ISDIR(s.st_mode): continue
            _, ref = read(leaf, 2 * 1024**2); result[str(leaf)] = ref
    return result

def pointer_snapshot(G, root):
    path = G._default_path(root)
    if not os.path.lexists(path): return {'present': False, 'ref': None}
    raw, ref = read(path, 4096); G._default_pointer(root)
    return {'present': True, 'ref': ref, 'value': json.loads(raw)}

def recorded_selection(G, root, state):
    """Preserve disabled history without resolving an inactive payload."""
    state = Path(state)
    disabled = G._disabled(state)
    if disabled is not None:
        return {'enabled': False, 'disabledMarker': disabled}
    return G.manifest(root, state_path=state)

def existing_default(G, root, spec, expected, before, state, state_root, records,
                     base_ref, manifest_ref, source_refs, assert_preserved):
    """Verify an already-correct default without adopting its ownership."""
    need(before['value'] == expected, 'unowned_default_not_adopted')
    raw, versioned_ref = read(G._versioned_path(root, spec['id']), 65536)
    need(raw == G.canonical(spec) and sha(raw) == expected['manifestSha256'],
         'existing_versioned_manifest_not_exact')
    payload = G._payload(root, spec)
    payload_refs = {row['path']: read(payload / row['path'], 128 * 1024**2)[1]
                    for row in spec['files']}
    states = sorted({str(Path(state_root) / Path(path).relative_to(state_root).parts[0]
                         / 'graphics-patch') for path in records})
    selections = {path: recorded_selection(G, root, path) for path in states}
    need(G._default_manifest(root, root / 'data/graphics/rootfs-patch.json') == spec,
         'existing_default_selection_not_exact')
    assert_preserved()
    for ref in [before['ref'], base_ref, manifest_ref, versioned_ref,
                *source_refs.values(), *payload_refs.values()]: checked(ref)
    need(existing_states(state_root) == records and
         {path: recorded_selection(G, root, path) for path in states} == selections,
         'instance_history_changed')
    need(pointer_snapshot(G, root) == before and not os.path.lexists(state),
         'existing_default_or_owner_changed')
    return {'schema': 'dev.xenoid.existing-graphics-default-readonly/v1', 'ok': True,
            'readOnly': True, 'alreadySelected': True, 'publicationPerformed': False,
            'ownershipAdopted': False, 'rollbackAuthorityCreated': False,
            'existingInstancesChanged': False, 'patchId': spec['id'],
            'defaultBefore': before, 'defaultAfter': before, 'baseRef': base_ref,
            'manifestRef': manifest_ref, 'versionedManifestRef': versioned_ref,
            'sourceRefs': source_refs, 'payloadRefs': payload_refs,
            'instanceRecordRefs': records,
            'recordedSelectionSha256': {path: sha(G.canonical(value))
                                        for path, value in selections.items()}}

def publish_payload(G, root, supplied, specification):
    supplied = Path(supplied); G._validate_payload(supplied, specification)
    destination = Path(root) / '.xenoid/imports/rootfs-graphics' / specification['id']
    if destination.exists():
        G._payload(root, specification); return destination
    directory(destination.parent)
    temporary = Path(tempfile.mkdtemp(prefix='.fresh-payload-', dir=destination.parent))
    try:
        for row in specification['files']:
            source = supplied / row['path']; raw, _ = read(source, 128 * 1024**2)
            need(sha(raw) == row['sha256'] and len(raw) == row['bytes'], 'supplied_payload_changed')
            target = temporary / row['path']; directory(target.parent)
            save(target, raw, raw=True); os.chmod(target, int(row['mode'], 8))
            with target.open('rb') as stream: os.fsync(stream.fileno())
            sync(target.parent)
        G._validate_payload(temporary, specification)
        # Validate the same ABI contract before the create-only publication.
        abi = sys.modules[G.__package__ + '.graphics_abi'] if G.__package__ + '.graphics_abi' in sys.modules else __import__(G.__package__ + '.graphics_abi', fromlist=['validate_payload'])
        abi.validate_payload(temporary); need(not os.path.lexists(destination), 'payload_publication_raced')
        os.rename(temporary, destination); sync(destination.parent); G._payload(root, specification)
    finally:
        if temporary.exists(): shutil.rmtree(temporary)
    return destination

def validate(root, supplied, manifest_path):
    """Offline package checks use the same installed-version source, no writes."""
    from contextlib import contextmanager
    with contextmanager(graphics)(root) as (G, refs):
        raw, _ = read(manifest_path, 65536); need(sha(raw) == MANIFEST, 'exact_qualified27_manifest')
        spec = G._manifest_path(Path(manifest_path)); need(spec['id'] == PATCH and len(spec['files']) == 27, 'qualified27_payload')
        G._validate_payload(Path(supplied), spec)
        abi = __import__(G.__package__ + '.graphics_abi', fromlist=['validate_payload']); abi.validate_payload(Path(supplied))
        for ref in refs.values(): checked(ref)
    return {'ok': True, 'patchId': PATCH, 'files': 27, 'sourceOrRuntimeWritesPerformed': False}

def install(root, supplied, manifest_path, state, state_root, *, assert_preserved, G=None):
    """Publish an absent default, or verify an exact existing selection read-only."""
    from contextlib import contextmanager
    if G is None:
        with contextmanager(graphics)(root) as (loaded, source_refs):
            return install(root, supplied, manifest_path, state, state_root,
                           assert_preserved=assert_preserved, G=(loaded, source_refs))
    module, source_refs = G; root = Path(root); state = Path(state)
    raw, manifest_ref = read(manifest_path, 65536); need(sha(raw) == MANIFEST, 'exact_qualified27_manifest')
    spec = module._manifest_path(Path(manifest_path)); need(spec['id'] == PATCH and len(spec['files']) == 27, 'qualified27_payload')
    base_raw, base_ref = read(root / 'data/graphics/rootfs-patch.json', 65536)
    need(sha(base_raw) == BASE, 'canonical25_source_unchanged'); assert_preserved(); before_states = existing_states(state_root)
    before = pointer_snapshot(module, root)
    expected = {'schema': module.DEFAULT_SCHEMA, 'patchId': PATCH,
                'manifestSha256': sha(module.canonical(spec)), 'baseManifestSha256': BASE}
    if state.exists():
        result_raw, _ = read(state / 'result.json'); result = json.loads(result_raw)
        owner = json.loads(checked(result['ownerRef']))['owner']; need(process(owner['pid']) != owner, 'previous_owner_active')
        intent = json.loads(checked(result['intentRef']))
        need(result['schema'] == SCHEMA and result['ok'] is True and result['futureInstancesOnly'] is True
             and intent['manifestSha256'] == MANIFEST and intent['patchId'] == PATCH
             and result['defaultAfter']['value'] == expected and before == result['defaultAfter'], 'closed_same_release_required')
        need(checked(intent['manifestRef']) == raw, 'owned_manifest_changed')
        module._payload(root, spec); checked(result['baseRef'])
        for ref in source_refs.values(): checked(ref)
        assert_preserved(); need(existing_states(state_root) == before_states, 'instance_history_changed')
        return {**result, 'reused': True, 'existingInstancesChanged': False}
    if before['present']:
        return existing_default(module, root, spec, expected, before, state, state_root,
                                before_states, base_ref, manifest_ref, source_refs,
                                assert_preserved)
    need(not before['present'], 'unowned_default_not_adopted'); directory(state)
    owner_ref = save(state / 'owner.json', {'schema': SCHEMA, 'owner': process(os.getpid())})
    owned_manifest_ref = save(state / 'candidate-manifest.json', raw, raw=True)
    intent_ref = save(state / 'intent.json', {'schema': SCHEMA, 'manifestSha256': MANIFEST,
        'patchId': PATCH, 'baseRef': base_ref, 'defaultBefore': before, 'manifestRef': owned_manifest_ref,
        'sourceRefs': source_refs, 'instanceRecordsBefore': before_states, 'futureInstancesOnly': True})
    publish_payload(module, root, supplied, spec); assert_preserved()
    need(existing_states(state_root) == before_states and pointer_snapshot(module, root) == before, 'prepublication_state_changed')
    value = module.activate_default(root, candidate_manifest_path=Path(owned_manifest_ref['path']))
    after = pointer_snapshot(module, root); need(value == {'ok': True, 'patchId': PATCH, 'futureInstancesOnly': True}
        and after['value'] == expected and module.manifest(root) == module._manifest_path(root / 'data/graphics/rootfs-patch.json'), 'original_future_only_publication')
    checked(base_ref)
    for ref in source_refs.values(): checked(ref)
    assert_preserved(); need(existing_states(state_root) == before_states, 'instance_history_changed')
    result = {'schema': SCHEMA, 'ok': True, 'reused': False, 'futureInstancesOnly': True,
              'existingInstancesChanged': False, 'baseImageOrInputServiceChanged': False,
              'ownerRef': owner_ref, 'intentRef': intent_ref, 'baseRef': base_ref,
              'defaultBefore': before, 'defaultAfter': after, 'sourceRefs': source_refs,
              'manifestSha256': MANIFEST, 'patchId': PATCH}
    save(state / 'result.json', result); return result

def undo(root, state, state_root, *, assert_preserved, G=None):
    """Explicit pointer-only rollback; payload and all instance history remain."""
    from contextlib import contextmanager
    if G is None:
        with contextmanager(graphics)(root) as loaded:
            return undo(root, state, state_root, assert_preserved=assert_preserved, G=loaded)
    module, source_refs = G; state = Path(state); root = Path(root)
    result = json.loads(read(state / 'result.json')[0]); owner = json.loads(checked(result['ownerRef']))['owner']
    need(process(owner['pid']) != owner and result['ok'] is True, 'closed_owner_before_undo')
    need(not (state / 'undo-intent.json').exists(), 'undo_already_consumed_or_unknown')
    before_states = existing_states(state_root); checked(result['baseRef']); checked(result['intentRef'])
    need(pointer_snapshot(module, root) == result['defaultAfter'] and result['defaultBefore'] == {'present': False, 'ref': None}, 'exact_owned_pointer_after')
    assert_preserved(); save(state / 'undo-intent.json', {'schema': SCHEMA, 'defaultAfter': result['defaultAfter'], 'pointerOnly': True})
    module._default_path(root).unlink(); sync(module._default_path(root).parent)
    assert_preserved(); need(existing_states(state_root) == before_states and not os.path.lexists(module._default_path(root)), 'undo_preservation')
    for ref in source_refs.values(): checked(ref)
    value = {'schema': SCHEMA, 'ok': True, 'futureDefaultRemoved': True, 'existingInstancesChanged': False, 'payloadRetained': True}
    save(state / 'undo-result.json', value); return value
