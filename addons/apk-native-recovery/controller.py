"""Use native installation and read-only recovery of uncertain native results."""
import json
import re
import time

from apk_replacement import replace_step
from remote import Cancelled, RemoteError
from __APK_RECOVERY_MODULE__ import manifest_name, InstallAttempt, PENDING, FLEET


DELAYS = (1, 2, 4, 8)
PACKAGE = re.compile(r'[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)+')
UUID = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}')
SHA = re.compile(r'[0-9a-f]{64}')
TAG = re.compile(r'[0-9a-f]{12}')


class DeviceChanged(RemoteError):
    """A probe observed a different owner or runtime, rather than a failed read."""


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
                      stdin=json.dumps(request).encode(), timeout=120, capture=16384)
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
                         'path', 'actual_sha256', 'update_time', 'runtime_pid'}
            or type(response['device_id']) is not int
            or any(response[k] != request[k] for k in ('device_id', 'binding', 'package', 'sha256'))
            or type(response['runtime_pid']) is not int or response['runtime_pid'] <= 0
            or request['runtime_pid'] is not None and response['runtime_pid'] != request['runtime_pid']
            or response['update_time'] is not None and (type(response['update_time']) is not str
                                                       or len(response['update_time']) > 100)):
        raise DeviceChanged('Native APK probe identity changed')
    state, path, actual = response['result'], response['path'], response['actual_sha256']
    if state == 'absent':
        if path is not None or actual is not None or response['update_time'] is not None:
            raise RemoteError('Invalid absent APK response')
    elif state in ('installed', 'mismatch'):
        package = request['package']
        if (type(path) is not str or not path.startswith('/data/app/')
                or ('/' + package + '-') not in path or not path.endswith('/base.apk')
                or '..' in path or any(character.isspace() for character in path)
                or type(actual) is not str or not SHA.fullmatch(actual)
                or (state == 'installed') != (actual == request['sha256'])):
            raise RemoteError('Invalid installed APK response')
    else:
        raise RemoteError('Unknown native APK probe result')
    return response


def retire(jobs, ssh, host_id, device_id, identity, previous, old_apk, new_apk, log):
    if old_apk is None:
        return None
    for index in range(len(DELAYS) + 1):
        log.check()
        try:
            return replace_step(ssh, device_id, identity, old_apk, new_apk)
        except Cancelled:
            raise
        except RemoteError as error:
            if str(error) != PENDING or index == len(DELAYS):
                raise
            binding_for(jobs.storage, host_id, device_id, identity, previous)
            log.write(f'phone-{device_id}: waiting for native APK retirement ({index + 1}/{len(DELAYS)})\n',
                      force=True)
            time.sleep(DELAYS[index])


def install(jobs, ssh, host_id, device_id, identity, previous, old_apk, new_apk,
            parameters, target, log):
    log.check()
    binding = binding_for(jobs.storage, host_id, device_id, identity, previous)
    proof = retire(jobs, ssh, host_id, device_id, identity, previous, old_apk, new_apk, log)
    if binding_for(jobs.storage, host_id, device_id, identity, previous) != binding:
        raise RemoteError('APK device changed during native retirement')
    baseline, request = None, None
    try:
        package = manifest_name(parameters['source'], new_apk['sha256'])
        if type(package) is not str or not PACKAGE.fullmatch(package):
            raise RemoteError('Invalid APK manifest package')
        request = {'device_id': device_id, 'binding': binding, 'package': package,
                   'sha256': new_apk['sha256'], 'runtime_pid': None}
        log.check()
        baseline = probe(ssh, request)
    except Cancelled:
        raise
    except DeviceChanged:
        raise
    except (RemoteError, OSError):
        log.write(f'phone-{device_id}: initial APK readback unavailable; using native installer\n', force=True)

    log.check()
    if binding_for(jobs.storage, host_id, device_id, identity, previous) != binding:
        raise RemoteError('APK device changed before native installation')
    attempt = InstallAttempt(ssh, target)
    try:
        jobs._fleet(attempt, ['run', str(device_id), '--', 'app', 'install', target], log,
                    launcher=FLEET)
        return proof, False
    except Cancelled:
        raise
    except RemoteError as failure:
        if not attempt.timed_out:
            raise
        if baseline is None:
            raise RemoteError('Native APK timeout remains unconfirmed without initial readback') from failure
        request = {**request, 'runtime_pid': baseline['runtime_pid']}
        for delay in DELAYS:
            log.check()
            time.sleep(delay)
            log.check()
            if binding_for(jobs.storage, host_id, device_id, identity, previous) != request['binding']:
                raise RemoteError('APK device changed after native timeout') from failure
            try:
                observed = probe(ssh, request)
            except Cancelled:
                raise
            except DeviceChanged:
                raise
            except (RemoteError, OSError):
                continue
            if (observed['result'] == 'installed'
                    and (baseline['result'] == 'absent' or observed['path'] != baseline['path'])):
                log.write(f'phone-{device_id}: native APK late completion verified by changed installation and SHA-256\n',
                          force=True)
                return proof, False
        raise RemoteError('Native APK timeout remains unconfirmed; automatic replay was not attempted') from failure
