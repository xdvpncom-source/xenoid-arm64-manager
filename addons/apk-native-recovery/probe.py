"""Read an APK installation without invoking any Android mutation."""
import json
import re
import subprocess
import sys


PACKAGE = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)+")
LIST_PACKAGE = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)*")
UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
SHA = re.compile(r"[0-9a-f]{64}")
TAG = re.compile(r"[0-9a-f]{12}")


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def validate(request):
    require(type(request) is dict and set(request) == {
        'device_id', 'binding', 'package', 'sha256', 'runtime_pid'}, 'invalid_request')
    binding = request['binding']
    require(type(binding) is dict and set(binding) == {
        'instance_id', 'resource_tag', 'container_id'}, 'invalid_binding')
    require(type(request['device_id']) is int and 0 < request['device_id'] <= 2**31 - 1,
            'invalid_device')
    for key, pattern in (('instance_id', UUID), ('resource_tag', TAG), ('container_id', SHA)):
        require(type(binding[key]) is str and pattern.fullmatch(binding[key]), 'invalid_binding')
    require(type(request['package']) is str and PACKAGE.fullmatch(request['package']), 'invalid_package')
    require(type(request['sha256']) is str and SHA.fullmatch(request['sha256']), 'invalid_digest')
    pid = request['runtime_pid']
    require(pid is None or type(pid) is int and pid > 0, 'invalid_pid')


class Probe:
    def __init__(self, manager, request):
        self.manager = manager
        self.request = request
        self.pid = request['runtime_pid']

    def guard(self):
        manager, binding = self.manager, self.request['binding']
        require(manager.context.instance_id == binding['instance_id']
                and manager.context.resource_tag == binding['resource_tag'], 'instance_changed')
        value, _ = manager._owned_container_record(timeout=5)
        require(value and value['Id'] == binding['container_id']
                and value['State']['Running'] is True, 'container_changed')
        pid = value['State']['Pid']
        require(type(pid) is int and pid > 0 and self.pid in (None, pid), 'runtime_changed')
        self.pid = pid

    def android(self, *args, timeout=15):
        result = subprocess.run(['docker', 'exec', self.request['binding']['container_id'], *args],
                                capture_output=True, timeout=timeout)
        require(result.returncode == 0, 'android_read_failed')
        return result.stdout.decode('utf-8').strip()

    def active(self):
        listing = self.android('dumpsys', 'package', 'installs')
        _, start, tail = listing.partition('Active install sessions:')
        active, finish, _ = tail.partition('Finalized install sessions:')
        require(start and finish, 'unknown_installer_state')
        if not active.strip():
            return False
        parts = re.split(r'(?m)^[ \t]*Active Session [0-9]+:[ \t]*$', active)
        if len(parts) < 2 or parts[0].strip():
            return True
        return any(re.findall(r'\bmDestroyed=(\w+)', item) != ['true']
                   or set(re.findall(r'\bisStaged=(\w+)', item)) != {'false'}
                   for item in parts[1:])

    def system(self, package):
        listing = self.android('pm', 'list', 'packages', '-s', '-u', '--user', '0')
        names = set()
        for line in listing.splitlines():
            require(line.startswith('package:') and LIST_PACKAGE.fullmatch(line[8:])
                    and line[8:] not in names, 'invalid_system_listing')
            names.add(line[8:])
        require('android' in names, 'incomplete_system_listing')
        return package in names

    def installer(self, package):
        listing = self.android('pm', 'list', 'packages', '-i', '--user', '0', package)
        records = [fields for line in listing.splitlines() if (fields := line.split())
                   and fields[0] == 'package:' + package]
        require(len(records) == 1 and len(records[0]) == 2
                and records[0][1].startswith('installer='), 'invalid_installer_response')
        value = records[0][1].removeprefix('installer=')
        require(value == 'null' or LIST_PACKAGE.fullmatch(value), 'invalid_installer_response')
        return None if value == 'null' else value

    def inspect(self):
        self.guard()
        require(self.android('getprop', 'sys.boot_completed') == '1'
                and self.android('am', 'get-current-user') == '0', 'android_not_ready')
        users = self.android('pm', 'list', 'users').splitlines()
        require(len(users) == 2 and users[0] == 'Users:'
                and re.fullmatch(r'\s*UserInfo\{0:.*\} running', users[1]), 'unsupported_users')
        listing = self.android('pm', 'list', 'packages', '-f', '-u', '--user', '0')
        packages = {}
        for line in listing.splitlines():
            path, separator, package = line.removeprefix('package:').rpartition('=')
            require(line.startswith('package:') and separator and LIST_PACKAGE.fullmatch(package)
                    and package not in packages, 'invalid_package_listing')
            packages[package] = path
        require(packages.get('android', '').startswith('/'), 'incomplete_package_listing')
        package = self.request['package']
        system = self.system(package)
        busy = self.active()
        path, actual, update, installer = None, None, None, None
        if package not in packages:
            result = 'absent'
        else:
            path = packages[package]
            require(path.startswith('/') and (system or path.startswith('/data/app/')
                    and ('/' + package + '-') in path and path.endswith('/base.apk'))
                    and '..' not in path
                    and not any(character.isspace() for character in path)
                    and self.android('pm', 'path', '--user', '0', package) == 'package:' + path,
                    'ambiguous_package')
            digest = self.android('sha256sum', path, timeout=45).split()
            require(len(digest) == 2 and SHA.fullmatch(digest[0]) and digest[1] == path,
                    'invalid_digest_response')
            actual = digest[0]
            result = 'installed' if actual == self.request['sha256'] else 'mismatch'
            details = self.android('dumpsys', 'package', package)
            updates = re.findall(r'(?m)^\s*lastUpdateTime=([^\r\n]{1,100})$', details)
            update = updates[0] if len(updates) == 1 else None
            installer = self.installer(package)
        busy = self.active() or busy
        self.guard()
        return {key: self.request[key] for key in ('device_id', 'binding', 'package', 'sha256')} | {
            'ok': True, 'result': result, 'path': path, 'actual_sha256': actual,
            'update_time': update, 'runtime_pid': self.pid, 'busy': busy, 'system': system,
            'installer': installer}


def run(request):
    validate(request)
    sys.path.insert(0, '/opt/xenoid-fleet/panel-scripts')
    import script_host as host
    host.adopt_native_environment()
    sys.path.insert(0, str(host.UPSTREAM / 'src'))
    from xenoid.config import resolve_instance
    from xenoid.backend import RuntimeManager

    context, config, lease = resolve_instance('phone-%d' % request['device_id'],
                                             project_root=host.UPSTREAM, migrate_legacy=False)
    manager = RuntimeManager(context, config, lease)
    with manager.instance_operation_lock(timeout_seconds=5):
        return Probe(manager, request).inspect()


if __name__ == '__main__':
    try:
        response = run(json.load(sys.stdin))
    except Exception as error:
        reason = str(error) if type(error) is RuntimeError else type(error).__name__
        response = {'ok': False, 'error': reason if re.fullmatch(r'[a-zA-Z0-9_]{1,70}', reason)
                    else 'apk_probe_failed'}
    print(json.dumps(response, separators=(',', ':')))
