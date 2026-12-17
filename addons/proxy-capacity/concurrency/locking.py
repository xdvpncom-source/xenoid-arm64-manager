def _wait_flock(fd, mode, deadline):
    if deadline is None:
        fcntl.flock(fd, mode)
        return
    # IPC runs on the main thread of its own dedicated engine process.
    # A blocking flock queues with CLI callers. Do not spend a fresh 20 s
    # on each step. No timer is active during validation or the operation.
    def expired(_signum, _frame):
        raise Error("engine_busy")
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise Error("engine_busy")
    old_handler = signal.signal(signal.SIGALRM, expired)
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Error("engine_busy")
        signal.setitimer(signal.ITIMER_REAL, remaining)
        fcntl.flock(fd, mode)
    finally:
        try:
            signal.setitimer(signal.ITIMER_REAL, 0)
        finally:
            signal.signal(signal.SIGALRM, old_handler)

def _steady_reader(m, ledger):
    # This is only an eligibility check. The original, full ownership
    # validation still runs after acquisition, with create=False for readers.
    return (ledger.get("phase") == "applied"
            and all(ledger.get(k) == m[k] for k in (
                "instanceId", "resourceTag", "runtimeEpoch", "manifestDigest"))
            and ledger.get("manifestGeneration") == m["generation"]
            and ledger.get("leaseDigest") == lease_digest(m)
            and isinstance(ledger.get("resources"), list)
            and all(isinstance(r, dict) and r.get("scope") != "epoch-temporary"
                    for r in ledger["resources"]))

def request_lock(m, method, *, timeout=20):
    deadline = None if timeout is None else time.monotonic() + timeout
    mkdir(LOCK.parent, 0o755)
    flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW
    # Serialize admission so a queued writer blocks later readers while
    # existing readers finish. The existing lock protects all operations.
    gate = os.open(LOCK.with_name(LOCK.name + ".queue"), flags, 0o600)
    fd = -1
    try:
        _wait_flock(gate, fcntl.LOCK_EX, deadline)
        fd = os.open(LOCK, flags, 0o600)
        if method in ("status", "liveness"):
            _wait_flock(fd, fcntl.LOCK_SH, deadline)
            secure_parents(owner_path(m))
            if owner_path(m).exists():
                ledger = read_json(owner_path(m), "ownership_invalid")
                if _steady_reader(m, ledger):
                    return fd, True
            # OFF validation can install baseline rules. A new owner,
            # epoch recovery, or a generation transition can write state.
            fcntl.flock(fd, fcntl.LOCK_UN)
        _wait_flock(fd, fcntl.LOCK_EX, deadline)
        return fd, False
    except BaseException:
        if fd >= 0:
            os.close(fd)
        raise
    finally:
        os.close(gate)

def locked_owner(m, create, shared):
    ledger = owner(m, create and not shared)
    if shared and not _steady_reader(m, ledger):
        raise Error("ownership_mismatch")
    return ledger
