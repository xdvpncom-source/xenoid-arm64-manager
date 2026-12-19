#!/usr/bin/env python3
"""Add the public bootstrap-list host through the existing native routing helper."""
import argparse
import copy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess


HOST = 'raw.githubusercontent.com'
HELPER = Path('/opt/xenoid-fleet/panel-scripts/qa_proxy_routing.py')
HELPER_SHA256 = '27be0cfff881c99ec60ff204ab115aeea9efad6c3fbb54a79e95035a9f5ff2b7'
POLICY = Path('/etc/xenoid-proxy-routing/policy.json')
BACKUPS = Path('/var/backups/xenoid-proxy-bootstrap-route')
LOCK = Path('/run/xenoid-proxy-bootstrap-route.lock')


class NativeError(RuntimeError):
    def __init__(self, code, records):
        super().__init__(code)
        self.records = records


def need(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def amend_policy(policy):
    """Keep every original key and ordered exception, adding one exact host."""
    need(isinstance(policy, dict) and isinstance(policy.get('exceptions'), list),
         'routing_policy_invalid')
    result = copy.deepcopy(policy)
    for row in result['exceptions']:
        need(isinstance(row, dict) and isinstance(row.get('domain'), str)
             and type(row.get('include_subdomains')) is bool, 'routing_policy_invalid')
        domain = row['domain'].lower().rstrip('.')
        if domain == HOST or (row['include_subdomains'] and HOST.endswith('.' + domain)):
            return result
    result['exceptions'].append({'domain': HOST, 'include_subdomains': False})
    return result


def safe_directory(path, *, create=False, mode=0o755):
    path = Path(path)
    if path == path.parent:
        return
    safe_directory(path.parent)
    if not os.path.lexists(path):
        need(create, 'missing_directory')
        path.mkdir(mode=mode)
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and not path.is_symlink() and info.st_uid == 0
         and not info.st_mode & 0o022, 'untrusted_directory')


def read_trusted(path, maximum=1024**2):
    safe_directory(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        first = os.fstat(stream.fileno())
        need(stat.S_ISREG(first.st_mode) and first.st_uid == 0 and first.st_nlink == 1
             and not first.st_mode & 0o022 and 0 < first.st_size <= maximum,
             'untrusted_file')
        body = stream.read(first.st_size + 1)
        last = os.fstat(stream.fileno())
    stamp = lambda value: (value.st_dev, value.st_ino, value.st_size,
                           value.st_mtime_ns, value.st_ctime_ns)
    need(stamp(first) == stamp(last) and len(body) == first.st_size, 'file_changed')
    return body


def helper(args, *, policy=None, timeout=220):
    # Validate immediately before every native call. No credentials enter argv.
    need(hashlib.sha256(read_trusted(HELPER)).hexdigest() == HELPER_SHA256,
         'native_helper_changed')
    data = None if policy is None else (json.dumps(policy, separators=(',', ':')) + '\n').encode()
    result = subprocess.run(['/usr/bin/python3', '-B', str(HELPER), *args], input=data,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout, check=False)
    records = []
    try:
        for line in result.stdout.decode('utf-8').splitlines():
            records.append(json.loads(line))
    except (ValueError, UnicodeError):
        raise RuntimeError('invalid_native_reply') from None
    need(records and all(isinstance(row, dict) for row in records), 'invalid_native_reply')
    if result.returncode or any(row.get('ok') is not True for row in records):
        codes = [row.get('code') or row.get('error') for row in records if row.get('ok') is not True]
        code = next((value for value in codes if isinstance(value, str)
                     and re.fullmatch('[a-z][a-z0-9_]{0,100}', value)), 'native_operation_failed')
        raise NativeError(code, records)
    return records


def inspect_policy():
    raw = read_trusted(POLICY)
    value = json.loads(raw)
    observed = helper(['show'])
    need(len(observed) == 1 and observed[0].get('policy') == value,
         'policy_changed_or_not_canonical')
    need(read_trusted(POLICY) == raw, 'routing_policy_changed')
    return raw, value


def backup(raw):
    safe_directory(BACKUPS.parent)
    if not os.path.lexists(BACKUPS):
        BACKUPS.mkdir(mode=0o700)
    safe_directory(BACKUPS)
    need(stat.S_IMODE(BACKUPS.stat().st_mode) == 0o700, 'untrusted_backup_directory')
    leaf = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + str(os.getpid()) + '.json'
    path = BACKUPS / leaf
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return path


def apply(devices, seconds):
    raw, policy = inspect_policy()
    wanted = amend_policy(policy)
    saved = None
    if wanted != policy:
        saved = backup(raw)
        need(read_trusted(POLICY) == raw, 'routing_policy_changed')
        helper(['configure', '--json-stdin'], policy=wanted)
    # A configured policy can survive a partial native reconciliation. A retry
    # only rechecks it and reconciles the explicitly selected devices again.
    _, observed = inspect_policy()
    need(observed == wanted, 'routing_policy_not_applied')
    args = ['reconcile', '--timeout', str(seconds)]
    for device in devices:
        args += ['--device', device]
    timeout = None if seconds == 0 else max(220, (seconds + 40) * len(devices))
    try:
        result = helper(args, timeout=timeout)
    except NativeError as error:
        _, observed = inspect_policy()
        need(observed == wanted, 'routing_policy_changed')
        return {'ok': False, 'code': str(error), 'policy_installed': True,
                'changed': wanted != policy, 'backup': str(saved) if saved else None,
                'devices': error.records, 'exception_host': HOST}
    need([row.get('instance') for row in result] == devices, 'native_selection_changed')
    _, observed = inspect_policy()
    need(observed == wanted, 'routing_policy_changed')
    return {'ok': True, 'changed': wanted != policy, 'backup': str(saved) if saved else None,
            'devices': result, 'exception_host': HOST}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--check', action='store_true')
    choice.add_argument('--apply', action='store_true')
    parser.add_argument('--device', action='append', default=[])
    parser.add_argument('--timeout', type=int, default=180)
    args = parser.parse_args(argv)
    need(os.geteuid() == 0, 'root_required')
    need(args.timeout >= 0 and all(re.fullmatch('phone-[1-9][0-9]*', value)
                                  for value in args.device), 'invalid_arguments')
    devices = list(dict.fromkeys(args.device))
    need(args.check or devices, 'explicit_devices_required')
    safe_directory(LOCK.parent)
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o077,
             'untrusted_lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.check:
            _, policy = inspect_policy()
            result = {'ok': True, 'check': True, 'changed': amend_policy(policy) != policy,
                      'exception_host': HOST, 'devices': devices}
        else:
            result = apply(devices, args.timeout)
        print(json.dumps(result, sort_keys=True))
        return 0 if result['ok'] else 1
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        code = str(error)
        code = code if re.fullmatch('[a-z][a-z0-9_]{0,100}', code) else 'bootstrap_route_failed'
        print(json.dumps({'ok': False, 'code': code}))
        raise SystemExit(1)
