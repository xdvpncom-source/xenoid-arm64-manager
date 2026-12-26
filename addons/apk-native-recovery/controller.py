"""Perform fresh native APK installation with bounded read-only confirmation."""
import json
import re
import time

from apk_replacement import replace_step
from remote import Cancelled, RemoteError
from __APK_RECOVERY_MODULE__ import manifest_name, InstallAttempt, PENDING, FLEET


DELAYS = (1, 2, 4, 8)
CONFIRM_DELAYS = (0, 1, 2, 4, 8)
RECOVERY_DELAYS = (0, 1, 2, 4, 8, 15, 30)
NATIVE_TIMEOUT = 180
PACKAGE = re.compile(r'[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)+')
INSTALLER = re.compile(r'[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)*')
UUID = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}')
SHA = re.compile(r'[0-9a-f]{64}')
TAG = re.compile(r'[0-9a-f]{12}')
INSTALLER_PACKAGE = 'com.android.vending'


class DeviceChanged(RemoteError):
    """A probe observed a different owner or runtime, rather than a failed read."""


class NativeAttempt(InstallAttempt):
    """Recognize a bound native command's structured or transport deadline."""
    def __init__(self, ssh, target, operation):
        super().__init__(ssh, target)
        self.operation = operation

    def root(self, *args, **kwargs):
        # The normal job runner streams with capture=None. Keep a bounded copy
        # too so structured native failures remain available to InstallAttempt.
        if kwargs.get('capture') is None:
            kwargs['capture'] = 65536
        try:
            result = super().root(*args, **kwargs)
        except Cancelled:
            raise
        except RemoteError as error:
            if (kwargs.get('timeout') == NATIVE_TIMEOUT
                    and str(error) == f'SSH exceeded its {NATIVE_TIMEOUT:g}-second deadline. '
                    'Remote completion was not confirmed.'):
                self.timed_out = True
            raise
        if self.operation == 'uninstall' and result.code == 1:
            try:
                payload = json.loads(result.stdout)
            except (ValueError, UnicodeError):
                return result
            self.timed_out = (type(payload) is dict and payload.get('ok') is False
                              and 'source' not in payload
                              and payload.get('errorCode') == 'rootd_command_timeout'
                              and payload.get('error') == 'rootd_command_timeout')
        return result


def binding_for(storage, host_id, device_id, identity, previous):
    if storage.installed_apk_binding(host_id, device_id) != previous:
        raise RemoteError('APK binding changed during native recovery')
    binding = {key: identity.get(key) for key in ('instance_id', 'resource_tag', 'container_id')}
    for key, pattern in (('instance_id', UUID), ('resource_tag', TAG), ('container_id', SHA)):
        if type(binding[key]) is not str or not pattern.fullmatch(binding[key]):
            raise RemoteError('APK device identity is unverified')
    return binding


def probe(ssh, request):
    result = ssh.root(['python3', '-B', '-c', PROBE_SOURCE],
                      stdin=json.dumps(request).encode(), timeout=60, capture=16384)
    try:
        response = json.loads(result.stdout)
    except (ValueError, UnicodeError) as error:
        raise RemoteError('Invalid native APK probe response') from error
    if result.code or type(response) is not dict or response.get('ok') is not True:
        if (type(response) is dict and response.get('error') in {
                'instance_changed', 'container_changed', 'runtime_changed'}):
            raise DeviceChanged('Native APK runtime changed')
        raise RemoteError('Native APK state is unconfirmed')
    if (set(response) != {'ok', 'device_id', 'binding', 'package', 'sha256', 'result',
                         'path', 'actual_sha256', 'update_time', 'runtime_pid', 'busy', 'system',
                         'installer'}
            or type(response['device_id']) is not int
            or any(response[k] != request[k] for k in ('device_id', 'binding', 'package', 'sha256'))
            or type(response['runtime_pid']) is not int or response['runtime_pid'] <= 0
            or type(response['busy']) is not bool or type(response['system']) is not bool
            or response['installer'] is not None and (type(response['installer']) is not str
                                                       or not INSTALLER.fullmatch(response['installer']))
            or request['runtime_pid'] is not None and response['runtime_pid'] != request['runtime_pid']
            or response['update_time'] is not None and (type(response['update_time']) is not str
                                                       or len(response['update_time']) > 100)):
        raise DeviceChanged('Native APK probe identity changed')
    state, path, actual = response['result'], response['path'], response['actual_sha256']
    if state == 'absent':
        if (path is not None or actual is not None or response['update_time'] is not None
                or response['installer'] is not None):
            raise RemoteError('Invalid absent APK response')
    elif state in ('installed', 'mismatch'):
        package = request['package']
        if (type(path) is not str or not path.startswith('/')
                or not response['system'] and (not path.startswith('/data/app/')
                    or ('/' + package + '-') not in path or not path.endswith('/base.apk'))
                or '..' in path or any(character.isspace() for character in path)
                or type(actual) is not str or not SHA.fullmatch(actual)
                or (state == 'installed') != (actual == request['sha256'])):
            raise RemoteError('Invalid installed APK response')
    else:
        raise RemoteError('Unknown native APK probe result')
    return response


def retire(jobs, ssh, host_id, device_id, identity, previous, old_apk, new_apk, log,
           allow_recovery=True):
    if old_apk is None:
        return None
    for index in range(len(DELAYS) + 1):
        log.check()
        binding_for(jobs.storage, host_id, device_id, identity, previous)
        try:
            return replace_step(ssh, device_id, identity, old_apk, new_apk)
        except Cancelled:
            raise
        except RemoteError as error:
            if not allow_recovery or str(error) != PENDING or index == len(DELAYS):
                raise
            binding_for(jobs.storage, host_id, device_id, identity, previous)
            log.write(f'phone-{device_id}: waiting for native APK retirement ({index + 1}/{len(DELAYS)})\n',
                      force=True)
            time.sleep(DELAYS[index])


def install(jobs, ssh, host_id, device_id, identity, previous, old_apk, new_apk,
            parameters, target, log):
    allow_recovery = parameters.get('allow_recovery', True)
    if type(allow_recovery) is not bool:
        raise RemoteError('allow_recovery must be a boolean')
    log.check()
    binding = binding_for(jobs.storage, host_id, device_id, identity, previous)
    package = manifest_name(parameters['source'], new_apk['sha256'])
    if type(package) is not str or not PACKAGE.fullmatch(package):
        raise RemoteError('Invalid APK manifest package')
    request = {'device_id': device_id, 'binding': binding, 'package': package,
               'sha256': new_apk['sha256'], 'runtime_pid': None}

    def read():
        log.check()
        if binding_for(jobs.storage, host_id, device_id, identity, previous) != binding:
            raise DeviceChanged('APK device changed during fresh installation')
        observed = probe(ssh, request)
        if binding_for(jobs.storage, host_id, device_id, identity, previous) != binding:
            raise DeviceChanged('APK binding changed during installation readback')
        if observed['system']:
            raise RemoteError('Fresh installation cannot remove a system package')
        return observed

    def ready(observed):
        if observed['busy']:
            raise RemoteError('Android has an active or unrecognized install session')

    def confirm(state, delays, operation):
        for delay in delays:
            log.check()
            if delay:
                time.sleep(delay)
            log.check()
            try:
                observed = read()
            except (Cancelled, DeviceChanged):
                raise
            except (RemoteError, OSError):
                continue
            if (observed['result'] == state and not observed['busy']
                    and (state != 'installed' or observed['installer'] == INSTALLER_PACKAGE)):
                return observed
        raise RemoteError(f'Native APK {operation} remains unconfirmed; automatic replay was not attempted')

    initial = read()
    ready(initial)
    request['runtime_pid'] = initial['runtime_pid']
    proof = retire(jobs, ssh, host_id, device_id, identity, previous, old_apk, new_apk, log,
                   allow_recovery=allow_recovery)
    current = read()
    ready(current)

    def execute(operation, argument):
        log.check()
        if binding_for(jobs.storage, host_id, device_id, identity, previous) != binding:
            raise DeviceChanged('APK device changed before native command')
        attempt = NativeAttempt(ssh, target, operation)
        try:
            jobs._fleet(attempt, ['run', str(device_id), '--', 'app', operation, argument], log,
                        launcher=FLEET, timeout=NATIVE_TIMEOUT)
            return None
        except Cancelled:
            raise
        except RemoteError as error:
            if not allow_recovery or not attempt.timed_out:
                raise
            log.write(f'phone-{device_id}: native {operation} timed out; checking completion without replay\n',
                      force=True)
            return error

    if current['result'] != 'absent':
        log.write(f'phone-{device_id}: removing the selected APK package before fresh native installation\n',
                  force=True)
        uncertain = execute('uninstall', package)
        try:
            current = confirm('absent', RECOVERY_DELAYS if uncertain else CONFIRM_DELAYS, 'removal')
        except RemoteError as error:
            if uncertain:
                raise error from uncertain
            raise
    ready(current)
    # Absence is established before submission, so an exact later readback
    # cannot be mistaken for an already-installed copy of the selected APK.
    uncertain = execute('install', target)
    try:
        confirm('installed', RECOVERY_DELAYS if allow_recovery else (0,), 'installation')
    except RemoteError as error:
        if uncertain:
            raise error from uncertain
        raise
    if uncertain:
        log.write(f'phone-{device_id}: native APK late completion verified by fresh installation, SHA-256 and installer package\n',
                  force=True)
    return proof, False
