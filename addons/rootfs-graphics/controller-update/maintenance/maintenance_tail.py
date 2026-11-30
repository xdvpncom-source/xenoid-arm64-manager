"""Read-only disposition of an authenticated historical finalize request.

Only a private, reviewed owned-cold-boot ledger transition can authorize this
case. No acknowledgement, receipt completion, identity allocation or database
write occurs here. All new reserve/finalize requests use the original owner.
"""
import hashlib
import json
import math
import re

SCHEMA = 'dev.xenoid.owned-cold-boot-readback/v1'
SHA = re.compile(r'[a-f0-9]{64}')


def need(value, code):
    if not value:
        raise ValueError('historical_finalize_' + code)


def raw(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(raw(value)).hexdigest()


def binding_for_row(row):
    return {'host_id': row['host_id'], 'device_id': row['device_id'],
            'instance_id': row['instance_id'], 'resource_tag': row['resource_tag'],
            'container_id': row['startup_container_id'] or row['identity_container_id']}


def maintenance_edge(ledger, before, after, validate_values):
    """Validate one recorded maintenance edge, not its operation prefix alone."""
    proof = json.loads(after[7])
    fields = {'kind', 'schema', 'approvalSha256', 'freshOwnerProofSha256', 'lineage', 'sha256'}
    need(isinstance(proof, dict) and set(proof) == fields and proof['kind'] == 'owned_cold_boot_readback'
         and proof['schema'] == SCHEMA and all(isinstance(proof[k], str) and SHA.fullmatch(proof[k])
             for k in ('approvalSha256', 'freshOwnerProofSha256', 'sha256')), 'maintenance_proof_invalid')
    material = {k: proof[k] for k in ('approvalSha256', 'freshOwnerProofSha256', 'lineage')}
    need(proof['sha256'] == digest(material) and after[9] == after[7]
         and after[1] == 'owned-cold-boot:' + proof['approvalSha256'] and after[6] == before[1]
         and before[0] == after[0] and before[5] == 'retired', 'maintenance_edge_changed')
    old_binding, new_binding = json.loads(before[2]), json.loads(after[2])
    need(set(old_binding) == set(new_binding) == {'host_id', 'device_id', 'instance_id', 'resource_tag', 'container_id'}
         and old_binding['container_id'] != new_binding['container_id']
         and all(old_binding[k] == new_binding[k] for k in old_binding if k != 'container_id'), 'maintenance_owner_changed')
    lineage = proof['lineage']
    need(isinstance(lineage, dict) and set(lineage) == {'path', 'archiveManifestSha256'}, 'maintenance_lineage_invalid')
    path, archives = lineage['path'], lineage['archiveManifestSha256']
    need(isinstance(path, list) and 2 <= len(path) <= 32 and len(set(path)) == len(path)
         and all(isinstance(cid, str) and SHA.fullmatch(cid) for cid in path)
         and old_binding['container_id'] in path and path[-1] == new_binding['container_id']
         and path.index(old_binding['container_id']) < len(path) - 1
         and isinstance(archives, list) and 1 <= len(archives) <= 12
         and all(isinstance(pin, str) and SHA.fullmatch(pin) for pin in archives), 'maintenance_lineage_invalid')
    old = validate_values(json.loads(ledger.storage.vault.decrypt(before[3])))
    new = validate_values(json.loads(ledger.storage.vault.decrypt(after[3])))
    need(before[4] == digest(old) and after[4] == digest(new)
         and {key for key in old if old[key] != new[key]} == {'boot_id'}, 'maintenance_values_changed')
    return old_binding, new_binding, old, new


def historical_finalize(storage, row, item):
    """Return True only for a proven old finalized tail below a current head.

    Returning False preserves the original owner path byte-for-byte. In
    particular, a reserved newer generation or any new request is unaffected.
    An apparent historical edge with invalid evidence raises, failing closed.
    """
    request = item.get('identity_request')
    if not isinstance(request, dict) or request.get('phase') != 'finalize' or item.get('identity_recovery') is not None:
        return False
    from device_profiles import NativeIdentityLedger, native_identity_values, values_from_native_target, UNIQUE_NATIVE_FIELDS
    ledger = NativeIdentityLedger(storage)
    binding = ledger._binding(binding_for_row(row))
    with storage.connection() as db:
        db.execute('BEGIN')
        head = ledger._head_by_owner(db, binding['instance_id'])
        if head is None:
            return False
        try:
            head_proof = json.loads(head[7])
        except (TypeError, ValueError):
            return False
        if not isinstance(head_proof, dict) or head_proof.get('kind') != 'owned_cold_boot_readback':
            return False
        transaction = request.get('native_transaction')
        old = db.execute('SELECT * FROM native_identity_generations WHERE owner=? AND operation=?',
                         (binding['instance_id'], transaction)).fetchone()
        if old is None or old[5] != 'retired':
            return False
        need(head[5] == 'current' and head[2] == ledger._raw(binding).decode(), 'current_head_binding_changed')
        ledger._current(db, binding)
        current = db.execute('SELECT * FROM device_script_runs WHERE run_id=?', (row['run_id'],)).fetchone()
        keys = ('host_id', 'device_id', 'instance_id', 'resource_tag', 'script_id', 'version',
                'startup_container_id', 'identity_container_id', 'is_current', 'phase')
        need(current is not None and current['is_current'] == 1 and current['phase'] in {'tracking', 'draining'}
             and all(current[k] == row[k] for k in keys), 'controller_owner_changed')
        need(item.get('run_id') == row['run_id'] and item.get('device_id') == row['device_id']
             and request.get('run_id') == row['run_id'], 'run_changed')
        # No mutation is in flight for this owner. Another owner's valid
        # reservation does not weaken or block this historical proof.
        need(not db.execute("SELECT 1 FROM native_identity_generations WHERE owner=? AND phase='reserved'",
                            (binding['instance_id'],)).fetchone(), 'reserved_generation_present')
        chain = []
        later = head
        for _ in range(12):
            previous = db.execute('SELECT * FROM native_identity_generations WHERE owner=? AND operation=?',
                                  (binding['instance_id'], later[6])).fetchone()
            need(previous is not None, 'maintenance_predecessor_missing')
            maintenance_edge(ledger, previous, later, native_identity_values)
            chain.append((previous, later))
            if previous[1] == old[1]:
                break
            later = previous
        else:
            need(False, 'maintenance_chain_limit')
        need(chain[-1][0][1] == old[1], 'not_historical_ancestor')
        old_binding = json.loads(old[2])
        short = {k: v for k, v in old_binding.items() if k != 'host_id'}
        expected = {'schema', 'binding', 'run_id', 'operation_key', 'attempt', 'native_transaction',
                    'phase', 'native_before', 'before_values', 'target', 'target_sha256', 'context',
                    'location_sidecar', 'values', 'native_state', 'request_sha256'}
        need(set(request) == expected and request.get('schema') == 'dev.xenoid.native-identity-request/v1'
             and request['binding'] == short and type(request['attempt']) is int and request['attempt'] >= 0
             and isinstance(transaction, str) and re.fullmatch(r'[a-f0-9]{32}', transaction)
             and isinstance(request['operation_key'], str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', request['operation_key'])
             and request['request_sha256'] == digest({k: v for k, v in request.items() if k != 'request_sha256'})
             and json.loads(old[7]) == {'kind': 'committed_native_readback', 'sha256': request['request_sha256']},
             'old_finalized_request_changed')
        values = native_identity_values(json.loads(storage.vault.decrypt(old[3])))
        target, before, context, location = (request[k] for k in ('target', 'native_before', 'context', 'location_sidecar'))
        need(values == native_identity_values(request['values']) == values_from_native_target(target, location)
             and old[4] == digest(values) and request['target_sha256'] == digest(target), 'old_target_changed')
        stable_before = native_identity_values(request['before_values'])
        stable = {'androidId': stable_before['android_id'], **{k: stable_before[k] for k in ('serial', 'imei', 'imeisv')}}
        need(before.get('containerId') == old_binding['container_id'] and before.get('stableDigest') == digest(stable), 'old_before_changed')
        reservation = {'target_sha256': digest(target), 'before_sha256': digest(before),
                       'context_sha256': digest(context), 'location_sha256': digest(location)}
        need(json.loads(old[8]) == reservation and isinstance(context, dict)
             and set(context) == {'scenario_sha256', 'profile_plan_sha256'}, 'old_context_changed')
        revision = db.execute('SELECT source FROM device_script_versions WHERE script_id=? AND version=?',
                              (row['script_id'], row['version'])).fetchone()
        need(revision is not None and context['scenario_sha256'] == hashlib.sha256(storage.vault.decrypt(revision[0])).hexdigest(), 'old_source_changed')
        native = request['native_state']
        need(isinstance(native, dict) and native.get('schema') == 'dev.xenoid.device-regenerate/v3'
             and native.get('phase') == 'committed' and native.get('transactionId') == old[1]
             and native.get('instanceId') == binding['instance_id'] and native.get('target') == target
             and native.get('before') == before, 'old_native_commit_changed')
        new_values = native_identity_values(json.loads(storage.vault.decrypt(head[3])))
        for field in UNIQUE_NATIVE_FIELDS:
            claim = db.execute('SELECT owner,operation FROM native_identity_claims WHERE field=? AND digest=?',
                               (field, ledger._hash(field, new_values[field]))).fetchone()
            need(claim is not None and tuple(claim) == (binding['instance_id'], head[1]), 'current_claim_changed')
        for previous, _ in chain:
            old_values = native_identity_values(json.loads(storage.vault.decrypt(previous[3])))
            claim = db.execute('SELECT owner,operation FROM native_identity_claims WHERE field=? AND digest=?',
                               ('boot_id', ledger._hash('boot_id', old_values['boot_id']))).fetchone()
            need(claim is not None and tuple(claim) == (binding['instance_id'], previous[1]), 'historical_boot_claim_changed')
        observed = db.execute('SELECT binding,values_blob,proof FROM native_identity_observations WHERE owner=?',
                              (binding['instance_id'],)).fetchone()
        need(observed is not None and observed[0] == ledger._raw(binding).decode()
             and native_identity_values(json.loads(storage.vault.decrypt(observed[1]))) == new_values
             and ledger._proof(json.loads(observed[2]), 'native_readback'), 'current_owner_observation_missing')
        observation = item.get('identity_observation')
        if observation is not None:
            from qa_fresh6a import defaults
            need(isinstance(observation, dict) and set(observation) == {'schema', 'binding', 'run_id', 'values', 'build', 'captured_at', 'proof_sha256'}
                 and observation['schema'] == 'dev.xenoid.native-identity-observation/v1'
                 and observation['binding'] == short and observation['run_id'] == row['run_id']
                 and type(observation['captured_at']) in (int, float)
                 and math.isfinite(observation['captured_at']) and observation['captured_at'] > 0
                 and observation['proof_sha256'] == digest({k: v for k, v in observation.items() if k != 'proof_sha256'})
                 and native_identity_values(observation['values']) == values
                 and observation['build'] == {k: defaults()['build'][k] for k in ('model', 'device', 'fingerprint')}, 'stale_observation_not_authentic')
    return True
