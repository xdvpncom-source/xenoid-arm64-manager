"""Embedded in the derived controller owner. Globals come from that owner."""


def release(raw, pin, *, check=False):
    need(sha(raw) == pin, 'release_pin')
    v = json.loads(raw)
    need(v['schema'] == 'dev.xenoid.normal-public-controller-release/v2'
         and v['tag'] == 'rootfs-graphics-addon-v4' and v['target'] == AFTER
         and v['readerSha256'] == READER and v['sdkInputSha256'] == INPUTS, 'release_schema')
    proof = v['actualLoadedControllerProof']
    qualification = v['qualification']
    if v['runtimeQualified'] is True and v['defaultActivation'] is True:
        need(type(qualification) is dict and qualification.get('currentLiveControllerSha256') == AFTER,
             'controller_evidence')
        refs = qualification.get('evidenceDigests')
        need(type(refs) is dict and refs and all(type(k) is str and k and type(d) is str
             and re.fullmatch('[a-f0-9]{64}', d) for k, d in refs.items()), 'qualification_evidence')
        need(type(proof) is dict and set(proof) == {'controllerSha256', 'readerSha256', 'evidenceSha256'}
             and proof['controllerSha256'] == AFTER and proof['readerSha256'] == READER
             and proof['evidenceSha256'] in refs.values(), 'loaded_controller_evidence')
    else:
        need(check and v['runtimeQualified'] is False and v['defaultActivation'] is False
             and qualification is None and proof is None, 'candidate_not_activated')
    return v


def compatible_loaded(controller_root, root, archive, current, owner, observer, service, third):
    """Observe an independently owned, already running target. No public receipt is created."""
    lock = root / '.normal-controller-entry.lock'
    need(os.path.lexists(lock), 'missing_independent_lock')
    _, ref = read(lock, owner, 0)
    need(stat.S_IMODE(ref['full9'][2]) == 0o600, 'independent_lock_mode')
    fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        need(stamp(os.fstat(fd)) == ref['full9'] and read(lock, owner, 0)[1] == ref,
             'independent_lock_changed')
        result = inspect_running(controller_root, root, archive, current, owner, observer, service, third)
        need(stamp(os.fstat(fd)) == ref['full9'] and read(lock, owner, 0)[1] == ref,
             'independent_lock_changed')
        return result
    finally:
        os.close(fd)


def inspect_running(controller_root, root, archive, current, owner, observer, service, third):
    def outside_operation():
        return (not os.path.lexists(archive)
                and not os.path.lexists(Path('/var/lib/xenoid-controller-normal-v4') / AFTER)
                and Path(controller_root).resolve(strict=True) == root)

    def inputs():
        rows = {name: read(root / name, owner) for name in HELPER_NAMES}
        for name, pin in third.PROTECTED.items():
            raw, row = rows[name] if name in rows else read(root / name, owner)
            need(sha(raw) == pin, 'protected_script_input')
            rows[name] = (raw, row)
        incoming = {name: rows[name][0].decode('utf-8') for name in HELPER_NAMES}
        digest = sha(json.dumps(incoming, sort_keys=True, separators=(',', ':')).encode())
        need(digest == INPUTS, 'sdk_helper_content')
        return digest, {name: row for name, (_, row) in rows.items()}

    need(outside_operation(), 'unowned_target')
    before = observer.capture(root, service)
    need(before['unit']['ActiveState'] == 'active' and before['process'], 'independent_source_inactive')
    digest, refs = inputs()
    loaded = observer.loaded(root, service)
    need(loaded['actualFreshRead'] is True and loaded['sourceRef'] == current
         and loaded['process'] == before['process'] and loaded['unit'] == before['unit']
         and loaded['status']['controller'] == 'running' and loaded['status']['active_jobs'] == 0
         and loaded['cache']['sourceRef'] == current and loaded['cache']['sourceSha256'] == AFTER,
         'independent_source_not_loaded')
    after = observer.capture(root, service)
    observer.compare(before, after)
    need(after['process'] == before['process'] and after['unit'] == before['unit']
         and inputs() == (digest, refs) and read(root / 'device_scripts.py', owner)[1] == current
         and outside_operation(), 'independent_source_changed')
    return {'schema': SCHEMA, 'ok': True, 'controllerReady': True, 'reused': True, 'readOnly': True,
            'independentOwner': True, 'ownedRollbackAvailable': False, 'runtimeControlsPerformed': False,
            'loadedProof': loaded, 'readerSha256': READER, 'sourceRef': current,
            'sdkInputSha256': digest, 'sdkHelperCount': len(HELPER_NAMES), 'runtimeQualified': False}
