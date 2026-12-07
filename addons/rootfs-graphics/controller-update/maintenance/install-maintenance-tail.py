#!/usr/bin/env python3
"""Exact-pin controller addon install/rollback; no database or device writes."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import tempfile

ORIGINAL = '7a92bf8d8335ff355ecf3e8e061ac9e3ce9377193a6e645e8f587151b7a70bed'
OVERLAY = 'fc2dc1437023dbb996efa0ab593c8dab30b36de220184967d94a8ce59e8c9b26'
SOURCE = 'a24f20f790aa621eb0f2594b2aae393c68978d29a2b1b2c0919cb2626d8875bf'
ADDON = 'a49aace7d94a5af1711b39de7ce8f583ac3bc52b56a9b77cd6a10b1cc9e2f2ba'
HERE = Path(__file__).resolve().parent


def need(value, code):
    if not value:
        raise RuntimeError('maintenance_tail_install_' + code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def regular(path, owner):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        before = os.fstat(stream.fileno())
        raw = stream.read(4 * 1024 * 1024 + 1)
        after = os.fstat(stream.fileno())
    fields = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    need(stat.S_ISREG(before.st_mode) and before.st_uid == owner and before.st_nlink == 1
         and not before.st_mode & 0o022 and len(raw) == before.st_size <= 4 * 1024 * 1024
         and fields(before) == fields(after), 'file_untrusted')
    return raw, stat.S_IMODE(before.st_mode)


def directory(path, owner, private=False):
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and not path.is_symlink() and info.st_uid == owner
         and not info.st_mode & (0o077 if private else 0o022), 'directory_untrusted')


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, raw, mode):
    fd, name = tempfile.mkstemp(prefix='.maintenance-tail-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.replace(name, path)
        sync(path.parent)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def document(path, value):
    publish(path, (json.dumps(value, sort_keys=True) + '\n').encode(), 0o600)


class Service:
    def state(self):
        result = subprocess.run(['systemctl', 'show', 'xenoid-fleet-control.service',
            '--property=ActiveState,MainPID'], capture_output=True, text=True, check=True, timeout=15)
        return dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)

    def stop(self):
        subprocess.run(['systemctl', 'stop', 'xenoid-fleet-control.service'], check=True, timeout=60)
        state = self.state()
        need(state.get('ActiveState') in {'inactive', 'failed'} and state.get('MainPID') == '0', 'controller_not_stopped')

    def start(self):
        subprocess.run(['systemctl', 'start', 'xenoid-fleet-control.service'], check=True, timeout=60)
        need(self.state().get('ActiveState') == 'active', 'controller_not_started')


def active_jobs():
    database = Path('/var/lib/xenoid-fleet-control/fleet.sqlite3')
    need(database.is_file(), 'database_missing')
    with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=3) as db:
        db.execute('PRAGMA query_only=ON')
        return db.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0]


def operate(controller_root, archive, *, mode, restart=False, owner=0,
            service=None, job_check=active_jobs, payload_root=HERE, fault=lambda phase: None):
    need(mode in {'check', 'apply', 'rollback'}, 'invalid_mode')
    root = controller_root.resolve(strict=True)
    directory(root, owner)
    source, addon = root / 'device_scripts.py', root / 'maintenance_tail.py'
    raw, source_mode = regular(source, owner)
    current = digest(raw)
    need(current in {ORIGINAL, OVERLAY, SOURCE}, 'unrecognized_source')
    addon_present = os.path.lexists(addon)
    addon_raw, addon_mode = regular(addon, owner) if addon_present else (None, None)
    need(addon_raw is None or (digest(addon_raw) == ADDON and addon_mode == 0o644), 'unrecognized_addon')
    desired_source, _ = regular(payload_root / 'device_scripts.py', owner)
    desired_addon, _ = regular(payload_root / 'maintenance_tail.py', owner)
    need(digest(desired_source) == SOURCE and digest(desired_addon) == ADDON, 'payload_pin_mismatch')
    if mode == 'check':
        return {'ok': True, 'check': True, 'wouldChange': current != SOURCE or not addon_present,
                'beforeSha256': current, 'sourceSha256': SOURCE, 'addonSha256': ADDON,
                'databaseChanged': False, 'serviceChanged': False}
    service = service or Service()
    archive.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory(archive.parent, owner, True)
    archive.mkdir(mode=0o700, exist_ok=True)
    directory(archive, owner, True)
    sync(archive.parent)
    lock = os.open(archive / 'operation.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(lock)
        need(stat.S_ISREG(info.st_mode) and info.st_uid == owner and info.st_nlink == 1
             and not info.st_mode & 0o077, 'lock_untrusted')
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        record_path, backup = archive / 'operation.json', archive / 'original-device_scripts.py'
        if os.path.lexists(record_path):
            record = json.loads(regular(record_path, owner)[0])
            need(record.get('schema') == 'dev.xenoid.controller-maintenance-tail-install/v1'
                 and record.get('target') == str(root) and record.get('sourceSha256') == SOURCE
                 and record.get('addonSha256') == ADDON and record.get('beforeSha256') in {ORIGINAL, OVERLAY}, 'archive_scope_changed')
            original, _ = regular(backup, owner)
            need(digest(original) == record['beforeSha256'] and current in {record['beforeSha256'], SOURCE}, 'backup_or_source_changed')
        else:
            need(mode == 'apply' and current in {ORIGINAL, OVERLAY} and not addon_present, 'original_backup_required')
            original = raw
            # The backup is durable before the first source mutation. A crash
            # here leaves harmless orphan backup bytes that the retry verifies.
            if os.path.lexists(backup):
                need(regular(backup, owner)[0] == original, 'orphan_backup_changed')
            else:
                publish(backup, original, 0o600)
            record = {'schema': 'dev.xenoid.controller-maintenance-tail-install/v1', 'target': str(root),
                'beforeSha256': current, 'sourceSha256': SOURCE, 'addonSha256': ADDON,
                'sourceMode': source_mode, 'phase': 'prepared'}
            document(record_path, record)
        desired = SOURCE if mode == 'apply' else record['beforeSha256']
        complete = (current == desired and addon_present == (mode == 'apply'))
        if complete and record.get('phase') == ('applied' if mode == 'apply' else 'rolled-back'):
            return {'ok': True, 'reused': True, 'sourceSha256': current, 'databaseChanged': False, 'serviceChanged': False}
        state = service.state()
        active = state.get('ActiveState') in {'active', 'activating', 'reloading'}
        need(restart or not active, 'controller_must_be_quiescent_or_restart_requested')
        need(job_check() == 0, 'panel_jobs_active')
        record['wasActive'] = record.get('wasActive', active)
        record['phase'] = 'stopping'
        document(record_path, record)
        if active:
            service.stop()
        try:
            need(job_check() == 0, 'panel_jobs_became_active')
            need(controller_root.resolve(strict=True) == root, 'controller_release_changed')
            need(digest(regular(source, owner)[0]) == current, 'source_changed_before_publish')
            if mode == 'apply':
                publish(addon, desired_addon, 0o644)
                fault('addon-published')
                publish(source, desired_source, record['sourceMode'])
            else:
                publish(source, original, record['sourceMode'])
                if os.path.lexists(addon):
                    need(digest(regular(addon, owner)[0]) == ADDON, 'addon_changed_before_remove')
                    addon.unlink()
                    sync(root)
            fault('source-published')
            need(digest(regular(source, owner)[0]) == desired
                 and ((mode == 'apply' and digest(regular(addon, owner)[0]) == ADDON)
                      or (mode == 'rollback' and not os.path.lexists(addon))), 'readback_failed')
            record['phase'] = 'published'
            document(record_path, record)
            if record['wasActive']:
                service.start()
            record['phase'] = 'applied' if mode == 'apply' else 'rolled-back'
            document(record_path, record)
        except BaseException:
            # With the controller stopped, restore the exact original pair.
            # Preserve operation evidence; no SQLite or Android writes occur.
            service.stop()
            need(digest(regular(source, owner)[0]) in {record['beforeSha256'], SOURCE}, 'source_changed_during_failure')
            publish(source, original, record['sourceMode'])
            if os.path.lexists(addon):
                need(digest(regular(addon, owner)[0]) == ADDON, 'addon_changed_during_failure')
                addon.unlink()
                sync(root)
            record['phase'] = 'activation-failed-restored'
            document(record_path, record)
            if record['wasActive']:
                service.start()
            raise
        return {'ok': True, 'mode': mode, 'sourceSha256': desired, 'addonSha256': ADDON if mode == 'apply' else None,
                'serviceChanged': record['wasActive'], 'databaseChanged': False}
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--controller-root', type=Path, default=Path('/opt/xenoid-fleet-panel/current'))
    parser.add_argument('--archive', type=Path, default=Path('/var/lib/xenoid-fleet-control/controller-maintenance-tail') / SOURCE / ADDON)
    modes = parser.add_mutually_exclusive_group(required=True)
    for name in ('check', 'apply', 'rollback'):
        modes.add_argument('--' + name, action='store_true')
    parser.add_argument('--restart-controller', action='store_true')
    args = parser.parse_args()
    need(os.geteuid() == 0, 'root_required')
    mode = 'check' if args.check else 'apply' if args.apply else 'rollback'
    print(json.dumps(operate(args.controller_root, args.archive, mode=mode, restart=args.restart_controller), sort_keys=True))


if __name__ == '__main__':
    main()
