#!/usr/bin/env python3
"""Explicit third controller source layer, after the unchanged public SDK layer.

This owner reuses the pinned SDK installer's transaction/service algorithm.
Only its exact before/after source and patch function are specialized. An
additional journal binds physical preimages and every source publication to
owned full metadata. Partial owners require explicit recovery; equal bytes in
an unrelated inode never authorize a write. Runtime qualification is separate.
"""
import argparse
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import types

HERE = Path(__file__).resolve().parent
BEFORE = 'a386a3f57359b60e0a123de0d134f519b5afafa1fb4cb8bc2dea657132feae8d'
AFTER = 'aef7c38cea98727e52234c137270b21c5acdf94fd23516d81907df9c42d5f8d6'
INSTALLER = '2c1dbb4d11dedcfdabdf413b301aedfadc30b96517ffbba1b9089d7e4e9c4ea6'
REGISTRY = '96dba76be9b2dccdaaf7bc20a0e74a12c66181fe8f2481f170c86bee9e42ee5e'
PREFIX = '83a18ea19a7d2a1feebeae46b73443eb75cc3f2d3cf20e8f35d601d2b53078b7'
SCHEMA = 'dev.xenoid.public-functional-controller-owner/v1'
FIELDS = ('st_dev', 'st_ino', 'st_mode', 'st_uid', 'st_gid', 'st_nlink', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
PROTECTED = {'script_host.py': 'e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f',
             'maintenance_tail.py': 'a49aace7d94a5af1711b39de7ce8f583ac3bc52b56a9b77cd6a10b1cc9e2f2ba'}


def need(value, code):
    if not value:
        raise RuntimeError('controller_functional_' + code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def full9(info):
    return [getattr(info, name) for name in FIELDS]


def read(path, owner=0):
    path = Path(path)
    need(path.resolve(strict=True) == path, 'canonical_file_required')
    before = path.lstat()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        opened = os.fstat(stream.fileno())
        raw = stream.read(4 * 1024 * 1024 + 1)
        after = os.fstat(stream.fileno())
    need(stat.S_ISREG(before.st_mode) and before.st_uid == owner and before.st_nlink == 1
         and not before.st_mode & 0o022 and len(raw) == before.st_size <= 4 * 1024 * 1024,
         'untrusted_file')
    need(full9(before) == full9(opened) == full9(after) == full9(path.lstat()), 'file_changed')
    return raw, {'path': str(path), 'sha256': sha(raw), 'bytes': len(raw), 'full9': full9(before)}


def checked(ref, owner):
    raw, observed = read(Path(ref['path']), owner)
    need(observed == ref, 'physical_preimage_changed')
    return raw


def directory(path, owner, private=False):
    need(path.resolve(strict=True) == path, 'canonical_directory_required')
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == owner
         and not info.st_mode & (0o077 if private else 0o022), 'untrusted_directory')


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def document(raw):
    def unique(rows):
        result = {}
        for key, value in rows:
            need(key not in result, 'duplicate_document_key')
            result[key] = value
        return result
    value = json.loads(raw, object_pairs_hook=unique)
    need(type(value) is dict, 'document_required')
    return value


def save_new(path, raw, owner):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    sync(path.parent)
    return read(path, owner)[1]


def process(pid):
    """Linux process generation, used only to refuse recovery of a live owner."""
    try:
        raw = (Path('/proc') / str(pid) / 'stat').read_bytes()
    except FileNotFoundError:
        return None
    tail = raw[raw.rfind(b')') + 2:].split()
    need(len(tail) > 19 and tail[19].isdigit(), 'process_generation_invalid')
    return {'pid': pid, 'startTicks': int(tail[19])}


def installer(owner=0):
    path = HERE.parent / 'sdk/install-controller-sdk-overlay.py'
    raw, _ = read(path, owner)
    need(sha(raw) == INSTALLER, 'original_installer_changed')
    module = types.ModuleType('_pinned_public_controller_sdk_owner')
    module.__file__ = str(path)
    exec(compile(raw, str(path), 'exec'), module.__dict__)
    return module


def candidate(raw, registry):
    need(sha(raw) == BEFORE and sha(registry) == REGISTRY and sha(registry[:11591]) == PREFIX,
         'patch_inputs_changed')
    old = ast.parse(raw)
    assignments = [node for node in old.body if isinstance(node, ast.Assign)
                   and any(isinstance(name, ast.Name) and name.id == 'INSTALL' for name in node.targets)]
    need(len(assignments) == 1, 'one_install_assignment_required')
    node = assignments[0]; value = ast.literal_eval(node.value)
    prefix = registry[:11591].decode()
    need(type(value) is str and value.startswith('\nimport fcntl, json, os, stat, sys, tempfile\n' + prefix)
         and value.count(prefix) == 1, 'original_registry_literal_changed')
    replacement = ('INSTALL = ' + repr(value.replace(prefix, registry.decode(), 1)) + '\n').encode()
    lines = raw.splitlines(keepends=True)
    original_line = b''.join(lines[node.lineno - 1:node.end_lineno])
    result = b''.join(lines[:node.lineno - 1]) + replacement + b''.join(lines[node.end_lineno:])
    need(sha(result) == AFTER and result.replace(replacement, original_line, 1) == raw,
         'exact_inverse_failed')
    new = ast.parse(result)
    for tree in (old, new):
        for item in tree.body:
            if isinstance(item, ast.Assign) and any(isinstance(name, ast.Name) and name.id == 'INSTALL'
                                                   for name in item.targets):
                item.value = ast.Constant(value=None)
    need(ast.dump(old, include_attributes=False) == ast.dump(new, include_attributes=False),
         'unrelated_controller_ast_changed')
    return result


def operate(controller_root, archive, *, mode, restart=False, service=None, job_check=None,
            owner=0, fault=lambda phase: None):
    need(mode in {'check', 'apply', 'rollback', 'recover'}, 'mode_invalid')
    layer = installer(owner)
    registry, _ = read(HERE.parent.parent / 'sdk-compat/overlay_registry_v3.py', owner)
    expected, _ = read(HERE / 'device_scripts.py', owner)
    need(sha(expected) == AFTER, 'candidate_changed')
    root = Path(controller_root).resolve(strict=True); directory(root, owner)
    source = root / 'device_scripts.py'; raw, current = read(source, owner)
    protected = {name: read(root / name, owner)[1] for name in PROTECTED}
    need(all(protected[name]['sha256'] == pin for name, pin in PROTECTED.items()), 'protected_source_changed')
    need(current['sha256'] in {BEFORE, AFTER}, 'unrecognized_source')
    if current['sha256'] == BEFORE:
        need(candidate(raw, registry) == expected, 'candidate_source_join_failed')
    if mode == 'check':
        # A hash is descriptive here; only an owned physical receipt permits a write.
        return {'ok': True, 'check': True, 'wouldChange': current['sha256'] != AFTER,
                'sourceRef': current, 'targetSha256': AFTER, 'runtimeMigrationQualified': False,
                'serviceChanged': False, 'deviceStateChanged': False}
    service = service or layer.Service()
    job_check = job_check or (lambda: layer.active_jobs(Path('/var/lib/xenoid-fleet-control/fleet.sqlite3')))
    archive = Path(archive)
    need(archive.is_absolute(), 'absolute_archive_required')
    if not archive.parent.exists():
        directory(archive.parent.parent, owner)
        archive.parent.mkdir(mode=0o700); sync(archive.parent.parent)
    directory(archive.parent, owner, private=True)
    if not archive.exists():
        need(mode == 'apply' and current['sha256'] == BEFORE, 'new_apply_before_required')
        archive.mkdir(mode=0o700); sync(archive.parent)
    directory(archive, owner, private=True)
    fd = os.open(archive / 'functional.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    source_fd = None; directory_fd = None
    try:
        info = os.fstat(fd)
        need(stat.S_ISREG(info.st_mode) and info.st_uid == owner and info.st_nlink == 1
             and not info.st_mode & 0o077, 'untrusted_owner_lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # The directory inode survives source renames. Hold this stable owner
        # lock through publication, activation/restoration and journal close;
        # the source-inode lock alone cannot serialize a later fresh archive.
        directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        need(full9(os.fstat(directory_fd)) == full9(root.lstat()), 'directory_open_raced')
        fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
        need(full9(os.fstat(source_fd)) == current['full9'], 'source_open_raced')
        fcntl.flock(source_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        need(read(source, owner)[1] == current, 'source_changed_before_owner_lock')
        intent_path = archive / 'intent.json'; state_path = archive / 'state.json'
        if intent_path.exists():
            intent = document(read(intent_path, owner)[0]); state = document(read(state_path, owner)[0])
            need(intent['schema'] == SCHEMA and intent['target'] == str(source)
                 and intent['beforeSha256'] == BEFORE and intent['afterSha256'] == AFTER
                 and intent['originalInstallerSha256'] == INSTALLER
                 and intent['protected'] == protected, 'owner_scope_changed')
            checked(intent['beforeBackupRef'], owner)
            checked(state['intentRef'], owner)
            need(state['intentSha256'] == sha(read(intent_path, owner)[0]), 'intent_join_failed')
            checked(state['eventRef'], owner)
            need(document(checked(state['eventRef'], owner))['state'] == {key: value for key, value in state.items() if key != 'eventRef'},
                 'event_join_failed')
            need(current == state['currentRef'], 'foreign_same_bytes_or_metadata_changed')
            if state['phase'] not in {'applied', 'rolled-back'}:
                need(mode == 'recover', 'partial_requires_explicit_recovery')
                need(process(state['actor']['pid']) != state['actor'], 'partial_owner_still_live')
            else:
                need(mode != 'recover', 'partial_owner_required')
            if mode == 'apply':
                need(state['phase'] == 'applied', 'owner_cannot_be_replayed')
                return {'ok': True, 'reused': True, 'sourceRef': current, 'runtimeMigrationQualified': False}
            if mode == 'rollback' and state['phase'] == 'rolled-back':
                return {'ok': True, 'reused': True, 'sourceRef': current, 'runtimeMigrationQualified': False}
        else:
            need(mode == 'apply' and current['sha256'] == BEFORE and not state_path.exists(), 'new_owner_before_required')
            # Refuse unrelated contents rather than adopting an old private archive.
            need(set(path.name for path in archive.iterdir()) == {'functional.lock'}, 'foreign_owner_archive')
            before_backup = save_new(archive / 'before-device_scripts.py', raw, owner)
            actor = process(os.getpid()); need(actor is not None, 'linux_owner_generation_required')
            intent = {'schema': SCHEMA, 'target': str(source), 'beforeSha256': BEFORE, 'afterSha256': AFTER,
                      'originalInstallerSha256': INSTALLER, 'beforeRef': current,
                      'beforeBackupRef': before_backup, 'protected': protected,
                      'runtimeMigrationQualified': False, 'automaticReplay': False}
            intent_ref = save_new(intent_path, encoded(intent), owner)
            state = {'intentSha256': sha(encoded(intent)), 'actor': actor, 'phase': 'ready',
                     'currentRef': current, 'sequence': 0, 'originalBackupRef': None,
                     'originalJournalRef': None, 'intentRef': intent_ref}
        original_publish = layer.publish; original_regular = layer.regular
        def update(phase, **changes):
            state.pop('eventRef', None); state.update(changes); state['phase'] = phase
            state['sequence'] += 1
            event = archive / ('event-%04d.json' % state['sequence'])
            state['eventRef'] = save_new(event, encoded({'schema': SCHEMA, 'state': state}), owner)
            original_publish(state_path, encoded(state), 0o600)
        def preserve():
            need(Path(controller_root).resolve(strict=True) == root, 'controller_release_changed')
            directory(root, owner)
            for ref in protected.values():
                checked(ref, owner)
            checked(state['currentRef'], owner)
            checked(intent['beforeBackupRef'], owner)
            checked(state['intentRef'], owner)
            if state['originalJournalRef'] is not None:
                checked(state['originalJournalRef'], owner)
            if state['originalBackupRef'] is not None:
                checked(state['originalBackupRef'], owner)
        def regular(path, selected_owner=0):
            if Path(path) == source:
                preserve()
            if Path(path) == archive / 'original-sdk-owner/original-device_scripts.py' and state['originalBackupRef'] is not None:
                checked(state['originalBackupRef'], owner)
            return original_regular(path, selected_owner)
        def publish(path, data, file_mode):
            path = Path(path)
            if path != source:
                need(path.parent == archive / 'original-sdk-owner', 'original_writer_scope_changed')
                if path.name == 'original-device_scripts.py':
                    need(state['originalBackupRef'] is None and data == checked(intent['beforeBackupRef'], owner), 'original_backup_changed')
                else:
                    need(path.name == 'operation.json', 'original_writer_name_changed')
                    if state['originalJournalRef'] is not None:
                        checked(state['originalJournalRef'], owner)
                original_publish(path, data, file_mode)
                if path.name == 'original-device_scripts.py':
                    update('original-backup', originalBackupRef=read(path, owner)[1])
                else:
                    update('original-journal', originalJournalRef=read(path, owner)[1])
                return
            preserve(); need(job_check() == 0, 'jobs_became_active')
            need(service.state().get('ActiveState') in {'inactive', 'failed'}
                 and service.state().get('MainPID') == '0', 'source_write_requires_stopped_controller')
            need(sha(data) in {BEFORE, AFTER} and file_mode == stat.S_IMODE(state['currentRef']['full9'][2]), 'unexpected_source_publication')
            tmpfd, name = tempfile.mkstemp(prefix='.controller-functional-', dir=root)
            temporary = Path(name)
            with os.fdopen(tmpfd, 'wb') as stream:
                stream.write(data); stream.flush(); os.fchmod(stream.fileno(), file_mode); os.fsync(stream.fileno())
            prepared = read(temporary, owner)[1]
            update('source-prepared', preparedRef=prepared)
            fault('source-prepared')
            preserve(); os.replace(temporary, source); sync(root)
            observed = read(source, owner)[1]
            # Rename may change ctime. The prepared inode and every other field
            # must match; subsequent actions use the exact complete AFTER ref.
            need(observed['sha256'] == prepared['sha256'] and observed['bytes'] == prepared['bytes']
                 and observed['full9'][:8] == prepared['full9'][:8], 'published_inode_not_owned')
            update('source-written', currentRef=observed)
            fault('owned-source-written')
        if not state_path.exists():
            update('ready')
        else:
            actor = process(os.getpid()); need(actor is not None, 'linux_owner_generation_required')
            update('recovery-started' if mode == 'recover' else 'rollback-started', actor=actor)
        layer.BEFORE_SHA = BEFORE; layer.AFTER_SHA = AFTER
        layer.patched = lambda value: candidate(value, registry)
        layer.publish = publish; layer.regular = regular
        original_mode = 'rollback' if mode in {'recover', 'rollback'} else 'apply'
        try:
            preserve()
            result = layer.operate(Path(controller_root), archive / 'original-sdk-owner', mode=original_mode,
                                   restart=restart, service=service, job_check=job_check, owner=owner, fault=fault)
            preserve(); need(state['currentRef']['sha256'] == (AFTER if mode == 'apply' else BEFORE), 'final_source_mismatch')
            update('applied' if mode == 'apply' else 'rolled-back')
        except BaseException:
            # The original installer retains its original restoration algorithm.
            # This wrapper never retries or adopts a new same-bytes source inode.
            update('partial')
            raise
        return {'ok': True, 'mode': mode, 'sourceRef': state['currentRef'], 'intentRef': read(intent_path, owner)[1],
                'eventRef': state['eventRef'], 'originalInstallerResult': result,
                'runtimeMigrationQualified': False, 'databaseChanged': False, 'deviceStateChanged': False,
                'sourceFamilyOrSdkBindingChanged': False, 'automaticReplay': False}
    finally:
        if source_fd is not None:
            os.close(source_fd)
        if directory_fd is not None:
            os.close(directory_fd)
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--controller-root', type=Path, default=Path('/opt/xenoid-fleet-panel/current'))
    parser.add_argument('--archive', type=Path, default=Path('/var/lib/xenoid-controller-functional-overlay') / AFTER)
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ('check', 'apply', 'rollback', 'recover'):
        modes.add_argument('--' + mode, action='store_true')
    parser.add_argument('--restart-controller', action='store_true')
    args = parser.parse_args(); need(os.geteuid() == 0, 'root_required')
    mode = next(mode for mode in ('check', 'apply', 'rollback', 'recover') if getattr(args, mode))
    print(json.dumps(operate(args.controller_root, args.archive, mode=mode,
                             restart=args.restart_controller), sort_keys=True))


if __name__ == '__main__':
    main()
