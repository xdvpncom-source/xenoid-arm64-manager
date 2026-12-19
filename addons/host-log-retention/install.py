#!/usr/bin/env python3
"""Bound host log storage while retaining compressed rsyslog history."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile


RSYSLOG = Path('/etc/logrotate.d/rsyslog')
POWER = Path('/etc/systemd/system/logrotate.service.d/10-xenoid-server-power.conf')
TIMER = Path('/etc/systemd/system/logrotate.timer.d/10-xenoid-hourly.conf')
JOURNAL = Path('/etc/systemd/journald.conf.d/60-xenoid-retention.conf')
BACKUPS = Path('/var/backups/xenoid-host-log-retention')
POWER_TEXT = b'[Unit]\nConditionACPower=\n'
TIMER_TEXT = b'[Timer]\nOnCalendar=\nOnCalendar=hourly\nAccuracySec=1min\nPersistent=true\n'
JOURNAL_TEXT = b'[Journal]\nSystemMaxUse=512M\nSystemKeepFree=2G\n'
ORIGINAL = (
    '/var/log/syslog', '/var/log/mail.log', '/var/log/kern.log',
    '/var/log/auth.log', '/var/log/user.log', '/var/log/cron.log', '{',
    'rotate 4', 'weekly', 'missingok', 'notifempty', 'compress',
    'delaycompress', 'sharedscripts', 'postrotate',
    '/usr/lib/rsyslog/rsyslog-rotate', 'endscript', '}',
)
MANAGED = tuple('rotate 28' if s == 'rotate 4' else 'nodelaycompress' if s == 'delaycompress'
                else s for s in ORIGINAL)
MANAGED = MANAGED[:8] + ('daily', 'maxsize 128M') + MANAGED[9:]


def need(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def transform_rsyslog(raw):
    """Accept only the audited six-file policy or this exact managed policy."""
    text = raw.decode('utf-8')
    lines = tuple(line.strip() for line in text.splitlines()
                  if line.strip() and not line.lstrip().startswith('#'))
    if lines == MANAGED:
        return raw
    need(lines == ORIGINAL, 'unsupported_rsyslog_policy')
    replacements = {
        'rotate 4': 'rotate 28',
        'weekly': 'daily\n\tmaxsize 128M',
        'delaycompress': 'nodelaycompress',
    }
    for old, new in replacements.items():
        pattern = r'(?m)^([ \t]*)' + re.escape(old) + r'[ \t]*$'
        text, count = re.subn(pattern, lambda m: m[1] + new, text)
        need(count == 1, 'unsupported_rsyslog_policy')
    result = text.encode('utf-8')
    need(tuple(line.strip() for line in text.splitlines()
               if line.strip() and not line.lstrip().startswith('#')) == MANAGED,
         'invalid_rendered_policy')
    return result


def safe_directory(path, *, create=False, mode=0o755):
    path = Path(path)
    if path == path.parent:
        return
    safe_directory(path.parent, create=False)
    if not os.path.lexists(path):
        need(create, 'missing_directory')
        path.mkdir(mode=mode)
    st = path.lstat()
    need(stat.S_ISDIR(st.st_mode) and not path.is_symlink() and st.st_uid == 0
         and not st.st_mode & 0o022, 'untrusted_directory')


def read_file(path, *, optional=False):
    path = Path(path)
    # Missing optional drop-in directories are normal before installation.
    parent = path.parent
    while not os.path.lexists(parent):
        parent = parent.parent
    safe_directory(parent)
    if not os.path.lexists(path):
        need(optional, 'missing_config')
        return None
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        before = os.fstat(f.fileno())
        need(stat.S_ISREG(before.st_mode) and before.st_uid == 0 and before.st_nlink == 1
             and not before.st_mode & 0o022 and before.st_size <= 1024**2, 'untrusted_config')
        raw = f.read(before.st_size + 1)
        after = os.fstat(f.fileno())
    stamp = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    need(stamp(before) == stamp(after) and len(raw) == before.st_size, 'config_changed')
    return raw, stat.S_IMODE(before.st_mode)


def command(args, *, data=None, timeout=120, combined=False):
    p = subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=timeout, check=False)
    need(p.returncode == 0, 'command_failed_' + Path(args[0]).name)
    output = p.stdout + p.stderr if combined else p.stdout
    return output.decode(errors='replace')


def validate_policy(rendered):
    # Debug mode does not rotate files or update logrotate state. Validate the
    # existing include tree and the replacement stanza before writing config.
    command(['/usr/sbin/logrotate', '--debug', '--state', '/dev/null',
             '/etc/logrotate.conf'])
    # Logrotate silently skips nonregular configuration files such as stdin.
    # A private regular file makes this an actual parse, including all six logs.
    with tempfile.TemporaryDirectory(prefix='xenoid-logrotate-check-') as folder:
        path = Path(folder) / 'rsyslog.conf'
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(b'su root adm\ncreate\n' + rendered)
            f.flush()
            os.fsync(f.fileno())
        output = command(['/usr/sbin/logrotate', '--debug', '--state', '/dev/null', str(path)],
                         combined=True)
        need(all(re.search(r'(?m)^\s*considering log ' + re.escape(log) + r'\s*$', output)
                 for log in ORIGINAL[:6]), 'replacement_policy_not_parsed')


def plan():
    previous = {RSYSLOG: read_file(RSYSLOG)}
    wanted = {RSYSLOG: transform_rsyslog(previous[RSYSLOG][0])}
    for path, body in ((POWER, POWER_TEXT), (TIMER, TIMER_TEXT), (JOURNAL, JOURNAL_TEXT)):
        old = read_file(path, optional=True)
        need(old is None or old[0] == body, 'unrecognized_managed_dropin')
        previous[path] = old
        wanted[path] = body
    validate_policy(wanted[RSYSLOG])
    return previous, wanted


def write_atomic(path, raw, mode=0o644):
    path = Path(path)
    missing = []
    parent = path.parent
    while not os.path.lexists(parent):
        missing.append(parent)
        parent = parent.parent
    safe_directory(parent)
    for directory in reversed(missing):
        safe_directory(directory, create=True)
    safe_directory(path.parent)
    fd, temporary = tempfile.mkstemp(prefix='.xenoid-log-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            os.fchmod(f.fileno(), mode)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def backup(previous, wanted):
    safe_directory(BACKUPS.parent)
    if not os.path.lexists(BACKUPS):
        BACKUPS.mkdir(mode=0o700)
    safe_directory(BACKUPS)
    need(stat.S_IMODE(BACKUPS.stat().st_mode) == 0o700, 'untrusted_backup_directory')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder = BACKUPS / (stamp + '-' + str(os.getpid()))
    folder.mkdir(mode=0o700)
    records = []
    for number, (path, old) in enumerate(previous.items()):
        item = {'path': str(path), 'existed': old is not None,
                'installed_sha256': hashlib.sha256(wanted[path]).hexdigest()}
        if old is not None:
            raw, mode = old
            name = str(number) + '.before'
            write_atomic(folder / name, raw, 0o600)
            item.update(file=name, mode=mode, sha256=hashlib.sha256(raw).hexdigest())
        records.append(item)
    write_atomic(folder / 'manifest.json',
                 (json.dumps({'created_utc': stamp, 'files': records}, sort_keys=True) + '\n').encode(), 0o600)
    return folder


def restore(previous, changed):
    for path in reversed(changed):
        old = previous[path]
        if old is None:
            path.unlink()
        else:
            write_atomic(path, old[0], old[1])


def install(previous, wanted):
    changed = [p for p in wanted if previous[p] is None or previous[p][0] != wanted[p]]
    folder = backup(previous, wanted) if changed else None
    written = []
    try:
        for path in changed:
            need(read_file(path, optional=True) == previous[path], 'config_changed')
            write_atomic(path, wanted[path])
            written.append(path)
        # Validate the now complete include tree before activating configuration.
        command(['/usr/sbin/logrotate', '--debug', '--state', '/dev/null', '/etc/logrotate.conf'])
        command(['/usr/bin/systemctl', 'daemon-reload'])
        command(['/usr/bin/systemctl', 'restart', 'systemd-journald.service'])
        command(['/usr/bin/systemctl', 'enable', '--now', 'logrotate.timer'])
        command(['/usr/bin/systemctl', 'restart', 'logrotate.timer'])
    except Exception:
        restore(previous, written)
        # Reload the restored configuration. Logs already kept on disk remain intact.
        for args in (['/usr/bin/systemctl', 'daemon-reload'],
                     ['/usr/bin/systemctl', 'restart', 'systemd-journald.service'],
                     ['/usr/bin/systemctl', 'restart', 'logrotate.timer']):
            try:
                command(args)
            except Exception:
                pass
        raise
    return {'changed': bool(changed), 'backup': str(folder) if folder else None}


def maintain():
    # Native journal retention removes older journal files according to the cap.
    # Rsyslog rotates normally and retains the old authentication log as gzip.
    command(['/usr/bin/journalctl', '--rotate'])
    command(['/usr/bin/journalctl', '--vacuum-size=512M'])
    command(['/usr/bin/systemctl', 'start', 'logrotate.service'], timeout=1800)
    command(['/usr/bin/systemctl', 'is-active', '--quiet', 'logrotate.timer'])
    status = command(['/usr/bin/systemctl', 'show', 'logrotate.service',
                      '--property=Result,ExecMainStatus,ConditionResult']).strip()
    fields = dict(line.split('=', 1) for line in status.splitlines() if '=' in line)
    need(fields == {'Result': 'success', 'ExecMainStatus': '0', 'ConditionResult': 'yes'},
         'logrotate_not_completed')
    return {'journals': command(['/usr/bin/journalctl', '--disk-usage']).strip(),
            'logrotate': fields}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--check', action='store_true')
    group.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    need(os.geteuid() == 0, 'root_required')
    previous, wanted = plan()
    if args.check:
        print(json.dumps({'ok': True, 'check': True,
                          'changed': any(previous[p] is None or previous[p][0] != v
                                         for p, v in wanted.items())}, sort_keys=True))
        return
    result = install(previous, wanted)
    try:
        result.update(maintain())
    except Exception:
        print(json.dumps({'ok': False, 'configuration_installed': True, **result}, sort_keys=True))
        raise
    print(json.dumps({'ok': True, **result}, sort_keys=True))


if __name__ == '__main__':
    main()
