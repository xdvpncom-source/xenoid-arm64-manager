"""Close a terminal run's assigned orphan app before fresh native idle proof.

Committed evidence supplies private expected values, never a new identity.
Only the original APK-bound app-close action and its private once-claim mutate
state. The caller owns SDK control/native locks and retains fresh live proofs.
"""
import datetime
import os
import stat
import time
import hashlib
import json
from pathlib import Path
import re
import sqlite3

FIELDS = frozenset(('android_id', 'serial', 'imei', 'imeisv', 'boot_id',
                    'bluetooth_address', 'hostname', 'device_name', 'statfs_fsid',
                    'drm_device_unique_id', 'imsi', 'iccid', 'msisdn'))


class RetainedIdentityRefused(RuntimeError):
    pass


def need(condition, reason):
    if not condition:
        raise RetainedIdentityRefused(reason)


def timestamp(value):
    need(isinstance(value, str), 'retained_completed_time_missing')
    try:
        result = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise RetainedIdentityRefused('retained_completed_time_invalid') from None
    need(result.tzinfo is not None, 'retained_completed_time_invalid')
    return result


def expected(h, folder, cfg, identity_state, location_state):
    """Return (expected_values13, build3, private_witness), or refuse.

    h is the exact installed identity_reservations module. Only its original
    read/verify/binding/sidecar functions are used. SQLite uses mode=ro/query_only.
    No observation, ACK, native journal, receipt or identity is created/changed.
    """
    folder = Path(folder)
    number = int(folder.name)
    binding = h._configuration_binding(cfg, number)
    short = {k: binding[k] for k in ('instance_id', 'resource_tag', 'container_id')}
    database = h._recovery_database(folder)
    need(database is not None, 'retained_database_missing')
    path, database_identity = database
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        current = db.execute('SELECT id,config FROM runs WHERE current=1').fetchall()
        need(len(current) == 1 and h._configuration(current[0]) == cfg, 'retained_current_config_changed')
        candidates = []
        for row in db.execute('SELECT run_id,iteration,operation_key,document FROM regeneration_receipts'):
            document = json.loads(row['document'])
            if document.get('binding') != short:
                continue
            need(document.get('status') == 'committed', 'retained_pending_receipt')
            completed = timestamp(document.get('completed_at'))
            candidates.append((completed, dict(row), document))
        need(bool(candidates), 'retained_committed_receipt_missing')
        latest_time = max(x[0] for x in candidates)
        latest = [x for x in candidates if x[0] == latest_time]
        need(len(latest) == 1, 'retained_latest_receipt_ambiguous')
        _, receipt_row, receipt = latest[0]
        old_run = receipt_row['run_id']
        need(isinstance(old_run, str) and re.fullmatch('[a-f0-9]{32}', old_run) is not None,
             'retained_original_run_invalid')
        old = db.execute('SELECT id,config FROM runs WHERE id=?', (old_run,)).fetchall()
        need(len(old) == 1, 'retained_original_config_missing')
        old_cfg = h._configuration(old[0])
        need(h._configuration_binding(old_cfg, number) == binding, 'retained_original_binding_changed')
        need(all(old_cfg.get(k) is True for k in ('shared_app', 'identity_reservations', 'verify_apk')),
             'retained_original_mode_changed')
    need(h._recovery_database(folder) == database, 'retained_database_replaced')
    root = h.run_folder(folder, old_run, False)
    need(root is not None, 'retained_observation_root_missing')
    observation = h.verified(h.read(root / 'observation.json'), 'proof_sha256')
    need(observation.get('schema') == h.OBSERVATION_SCHEMA and observation.get('run_id') == old_run
         and observation.get('binding') == binding, 'retained_observation_binding_changed')
    active, request = h.active_request(root, old_run)
    need(request.get('schema') == h.REQUEST_SCHEMA and request.get('phase') == 'finalize'
         and request.get('binding') == binding and request.get('operation_key') == receipt_row['operation_key'],
         'retained_final_request_changed')
    journal = request.get('native_state')
    target = request.get('target')
    need(isinstance(journal, dict) and journal.get('schema') == 'dev.xenoid.device-regenerate/v3'
         and journal.get('phase') == 'committed' and journal.get('instanceId') == binding['instance_id']
         and (journal.get('before') or {}).get('containerId') == binding['container_id']
         and journal.get('transactionId') == request.get('native_transaction')
         and journal.get('target') == target and request.get('target_sha256') == h.digest(target)
         and receipt.get('native_journal') == journal, 'retained_native_commit_changed')
    context = {'scenario_sha256': hashlib.sha256(old_cfg['source'].encode()).hexdigest(),
               'profile_plan_sha256': h.digest(receipt['profile_plan']) if receipt.get('profile_plan') else None}
    need(request.get('context') == context and receipt.get('identity_reservation_context') == context,
         'retained_source_context_changed')
    owner = h.read((root / active['path']).parent / 'owner.json')
    need(all(owner.get(k) == request.get(k) for k in
             ('binding', 'run_id', 'operation_key', 'native_transaction', 'context'))
         and (root / active['path']).parent.name == hashlib.sha256(receipt_row['operation_key'].encode()).hexdigest(),
         'retained_request_owner_changed')
    ack = h._recovery_ack((root / active['path']).with_suffix('.ack.json'), request)
    need(ack is not None and ack.get('decision') == 'finalized', 'retained_final_ack_missing')
    result = receipt.get('result') or {}
    need(result.get('ok') is True and result.get('phase') == 'committed'
         and result.get('runtimeOnly') is True and result.get('containerRecreated') is False
         and result.get('stable_digest_after') == target.get('stableDigest'), 'retained_receipt_result_changed')
    checkpoint = receipt.get('native_completion')
    if checkpoint is not None:
        need(checkpoint.get('schema') == 'dev.xenoid.native-post-google-checkpoint/v1'
             and checkpoint.get('stable_digest') == target.get('stableDigest')
             and checkpoint.get('boot_id') == target.get('bootId'), 'retained_native_checkpoint_changed')
    need(isinstance(identity_state, dict) and identity_state.get('schema') == 'dev.xenoid.device-identity/v1'
         and identity_state.get('instanceId') == binding['instance_id']
         and identity_state.get('pending') is None and identity_state.get('pendingStable') is None
         and identity_state.get('stable') == target.get('stable')
         and h.digest(identity_state.get('stable')) == target.get('stableDigest'), 'retained_native_stable_changed')
    boot = identity_state.get('active') or {}
    epoch = hashlib.sha256(b'xenoid-device-epoch/v1\0' + binding['container_id'].encode('ascii')).hexdigest()
    need(boot.get('phase') == 'applied' and boot.get('containerEpoch') == epoch
         and boot.get('bootId') == target.get('bootId'), 'retained_native_boot_changed')
    need(isinstance(location_state, dict) and location_state.get('pending') is None
         and isinstance(location_state.get('active'), dict), 'retained_location_inactive')
    loc = location_state['active']; entry = location_state.get('profiles', {}).get(loc.get('country'))
    need(isinstance(entry, dict) and entry.get('simEpoch') == location_state.get('simEpoch') == loc.get('simEpoch')
         and entry.get('profileDigest') == loc.get('profileDigest'), 'retained_location_state_changed')
    sidecar = h.location_sidecar({'simEpoch': location_state['simEpoch'], 'country': loc['country'],
                                'profile': entry['profile'], 'profileDigest': entry['profileDigest']}, target)
    need(h.location_sidecar(request.get('location_sidecar'), target) == sidecar,
         'retained_location_target_changed')
    values = h.values_from_target(target, sidecar)
    need(set(values) == FIELDS and all(isinstance(v, str) and v for v in values.values())
         and request.get('values') == values == observation.get('values'), 'retained_values13_changed')
    build = observation.get('build')
    need(isinstance(build, dict) and set(build) == {'model', 'device', 'fingerprint'}
         and all(isinstance(v, str) and v for v in build.values()), 'retained_build_missing')
    witness = {'schema': 'xenoid.retained-runtime-identity-evidence/v1',
               'binding_sha256': h.digest(binding), 'expected_values_sha256': h.digest(values),
               'build_sha256': h.digest(build), 'original_run_sha256': hashlib.sha256(old_run.encode()).hexdigest(),
               'original_config_sha256': h.digest(old_cfg), 'receipt_iteration': receipt_row['iteration'],
               'receipt_completed_at': receipt['completed_at'], 'receipt_sha256': h.digest(receipt),
               'request_sha256': request['request_sha256'], 'observation_sha256': observation['proof_sha256'],
               'final_ack_sha256': h.digest(ack), 'native_identity_sha256': h.digest(identity_state),
               'location_state_sha256': h.digest(location_state), 'sidecar_sha256': h.digest(sidecar)}
    witness['evidence_sha256'] = h.digest(witness)
    return dict(values), dict(build), witness


WORKFLOW = 'b74af34aabae15ce56a9223788972b2db7258db28d0fbdae058a52e5de731c2a'
NATIVE_PINS = {
    'backend.py': '3f9947a6626a2e84a8f4638776c851c3dce5763fcfa3a629f8234edf1ee53483',
    'config.py': '875f68f7bc8a5f1a6b0c41c85dd88d2f9a12fe59aa32fd538f18a7303bd19137',
    'operation_lock.py': '8e1704d7ee8f13be0c8d3e1f2bfa05493541a7e64e2f14b447e4f60db38e02a1',
    'device_identity.py': '8ee80ae5fa03382e14642f8aa824b4687debe666c1ceb9f52e7a7422a12d7a0c',
    'location.py': '965f7b82daa22001084b22e81066453a7fcce03d24f39cb607bba6992efec34f',
    'daemon_client.py': '234fc3412a1ffb145d18df3a35e4429c9bf9537126fbcc55e12e6fcc34a17c80',
}


def native_pins(project):
    for name, pin in NATIVE_PINS.items():
        path = Path(project) / 'src/xenoid' / name
        info = path.lstat()
        need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
             and not info.st_mode & 0o022 and hashlib.sha256(path.read_bytes()).hexdigest() == pin,
             'orphan_native_source_changed')


def native_state(manager):
    from xenoid.device_identity import DeviceIdentityStore
    from xenoid.location import LocationStateStore
    return DeviceIdentityStore(manager.context).load(), LocationStateStore(
        manager.context.state_root, manager.cfg.network_dns_servers).load()


def runtime(manager, identity, config):
    owned, _ = manager._owned_container_record(timeout=5)
    need(owned and owned['Id'] == config['expected_container_id'] and owned['State']['Running'] is True
         and not owned['State'].get('Paused') and not owned['State'].get('Restarting'), 'orphan_runtime_changed')
    need(manager._container_matches_lease(owned, image_identity={'ok': True}), 'orphan_runtime_spec_changed')
    return {'cid': owned['Id'], 'image': owned['Image'], 'started': owned['State']['StartedAt'],
            'physical': identity.process_binding(owned), 'config': identity.digest(owned['Config']),
            'hostconfig': identity.digest(owned['HostConfig']), 'mounts': identity.digest(owned['Mounts'])}


def package_uid(broker):
    package = broker.verify_test_app()
    need(broker.adb(['shell', 'am', 'get-current-user'], timeout=10) == '0', 'orphan_android_user_changed')
    text = broker.adb(['shell', 'pm', 'list', 'packages', '--user', '0', '-U', package], timeout=15)
    match = re.fullmatch(r'package:' + re.escape(package) + r' uid:([0-9]+)', text)
    need(match and 10000 <= int(match[1]) < 99000, 'orphan_package_uid_unverified')
    return package, int(match[1])


def app_processes(owner, package, uid):
    init = Path('/proc') / str(owner['physical']['pid'])
    namespace = os.readlink(init / 'ns/pid')
    result = []
    for path in Path('/proc').iterdir():
        if not path.name.isdecimal():
            continue
        try:
            if os.readlink(path / 'ns/pid') != namespace:
                continue
            status = (path / 'status').read_text()
            uids = re.search(r'(?m)^Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$', status)
            need(uids is not None, 'orphan_process_uid_unverified')
            argv = (path / 'cmdline').read_bytes().split(b'\0')[0]
            named = argv == package.encode() or argv.startswith((package + ':').encode())
            if int(uids[1]) != uid and not named:
                continue
            need(all(int(uids[i]) == uid for i in range(1, 5)), 'orphan_app_uid_changed')
            groups = (path / 'cgroup').read_text()
            need(any('docker-' + owner['cid'] + '.scope' in line.split(':', 2)[-1].split('/')
                     or owner['cid'] in line.split(':', 2)[-1].split('/') for line in groups.splitlines()),
                 'orphan_app_cgroup_changed')
            fields = (path / 'stat').read_text().rpartition(')')[2].split()
            result.append({'pid': int(path.name), 'start': int(fields[19]), 'main': argv == package.encode(),
                           'cgroup_sha': hashlib.sha256(groups.encode()).hexdigest()})
        except (FileNotFoundError, ProcessLookupError):
            continue
    return sorted(result, key=lambda value: value['pid'])


def claim_path(folder, run):
    return Path(folder) / ('.native-terminal-app-close-' + hashlib.sha256(run.encode()).hexdigest() + '.json')


def close_once(identity, path, document, close, prove):
    # A timeout may already have delivered am force-stop. Never replay that
    # action. Later passes can still perform the ordinary read-only idle proof.
    need(not os.path.lexists(path), 'orphan_close_already_attempted')
    identity.write_once(path, document)
    close()
    prove()


def cleanup(h, identity, db, folder, d, row, config, manager, verify):
    """Close only this failed run's verified APK; return expected identity.

    Caller holds the SDK control and native instance EX locks. No source,
    receipt, GEN, ACK, identity, APK, app data or loop file is changed. Cached
    evidence is admission only; the caller retains both fresh live readbacks.
    """
    need(row[1] == 'failed' and hashlib.sha256(config['source'].encode()).hexdigest() == WORKFLOW
         and config.get('run_id') == row[0] and config.get('repeat_count') == 0
         and all(config.get(key) is True for key in ('verify_apk', 'identity_reservations', 'shared_app'))
         and config.get('android_user') in (None, 0), 'orphan_assignment_changed')
    from xenoid.util import command_timeout
    deadline = time.monotonic() + 240
    guarded = {'owner': None, 'states': None}

    def checked():
        native_pins(h.UPSTREAM)
        identity._terminal_worker(folder)
        verify()
        if guarded['owner'] is not None:
            need(runtime(manager, identity, config) == guarded['owner'], 'orphan_runtime_changed')
        if guarded['states'] is not None:
            need(native_state(manager) == guarded['states'], 'orphan_native_state_changed')
        need(time.monotonic() < deadline, 'orphan_cleanup_deadline')
        return manager

    # This is an administrative cleanup budget, never a stored execution-setting
    # change. Original Broker adb() otherwise treats command_timeout=0 as an
    # unbounded subprocess even inside the native command timeout context.
    seconds = config.get('command_timeout', 0)
    broker_config = {**config, 'command_timeout': min(seconds, 45) if seconds else 45}
    broker = h.Broker(checked(), lambda *args: None, verify=checked, config=broker_config)
    with command_timeout(240), broker.owned_manager(deadline=deadline) as active:
        checked()
        owner = runtime(active, identity, config)
        guarded['owner'] = owner
        package, uid = package_uid(broker)
        processes = app_processes(owner, package, uid)
        claim = claim_path(folder, row[0])
        if not processes and not os.path.lexists(claim):
            return None
        states = native_state(active)
        guarded['states'] = states
        values, build, evidence = expected(identity, folder, config, *states)
        binding = {'run_sha256': hashlib.sha256(row[0].encode()).hexdigest(),
                   'source_sha256': WORKFLOW, 'config_sha256': identity.digest(config),
                   'apk': config['assigned_apk'], 'owner': owner, 'expected_sha256': identity.digest((values, build))}

        def recheck():
            checked()
            need(runtime(active, identity, config) == owner and native_state(active) == states
                 and expected(identity, folder, config, *states) == (values, build, evidence), 'orphan_evidence_changed')

        def prove():
            stop_deadline = min(deadline, time.monotonic() + 20)
            while app_processes(owner, package, uid):
                need(time.monotonic() < stop_deadline, 'orphan_app_processes_remain')
                time.sleep(.5)
            recheck()
            broker.app_cache.clear(); broker.resolved_app = None
            need(package_uid(broker) == (package, uid), 'orphan_apk_or_uid_changed')
            need(identity.observe(active) == (values, build), 'orphan_identity_readback_changed')
            recheck()
            need(not app_processes(owner, package, uid), 'orphan_app_restarted')

        recheck()
        if os.path.lexists(claim):
            previous = identity.read(claim)
            need(previous.get('schema') == 'xenoid.terminal-app-close-one-attempt/v1'
                 and all(previous.get(key) == binding[key] for key in ('run_sha256', 'source_sha256')),
                 'orphan_claim_changed')
            if 'config_sha256' in previous:
                need(all(previous.get(key) == value for key, value in binding.items()), 'orphan_claim_changed')
            need(not processes, 'orphan_close_already_attempted')
            prove()
            return values, build
        need(processes and sum(item['main'] for item in processes) == 1, 'orphan_main_process_ambiguous')
        need(app_processes(owner, package, uid) == processes, 'orphan_app_process_changed')
        close_once(identity, claim, {'schema': 'xenoid.terminal-app-close-one-attempt/v1', **binding},
                   lambda: need(broker.app_test_action('app-close', []) is True, 'orphan_app_close_failed'), prove)
        return values, build
