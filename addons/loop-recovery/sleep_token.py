"""Recover a stale display-0 sleep token only between failed iterations.

The controller prepends play.py, which provides _require, _Rejected and _pending.
"""
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import time


sleep_unreadable = "Waiting for readable Android UI: Android UI inspection failed: stock_dump_no_xml"
sleep_failure = "QA attempt failed: RuntimeError: App did not return to an unobstructed foreground window"
sleep_boundary = "Waiting for reported renderer: graphics_boundary_busy"
sleep_cooldown = 3600


def sleep_failed(db, run, iteration):
    events = db.execute("SELECT level,message FROM events WHERE run_id=? AND iteration=? ORDER BY seq",
                        (run, iteration)).fetchall()
    diagnostics = [i for i, (level, msg) in enumerate(events)
                   if level == "output" and msg.startswith("Waiting for readable Android UI: ")]
    failures = [i for i, (level, msg) in enumerate(events)
                if level == "output" and msg.startswith("QA attempt failed:")]
    endings = [i for i, (_, msg) in enumerate(events)
               if msg.startswith((f"Iteration {iteration} failed", f"Iteration {iteration} finished"))]
    return bool(diagnostics and len(failures) == len(endings) == 1
                and diagnostics[-1] < failures[0] < endings[0]
                and events[diagnostics[-1]][1] == sleep_unreadable
                and events[failures[0]][1].startswith(sleep_failure + " | foreground=")
                and events[endings[0]][0] == "error"
                and events[endings[0]][1].startswith(f"Iteration {iteration} failed (retry requested); next attempt in "))


def sleep_claim(folder, container, acquired):
    # The per-device operation lock serializes the cooldown check and claim.
    # Never reuse an ambiguous request, including after a controller restart.
    digest = hashlib.sha256(json.dumps([container, acquired]).encode()).hexdigest()
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        claims = [name for name in os.listdir(directory) if name.startswith(".sleep-token-")]
        name = ".sleep-token-" + digest
        _require(name not in claims, "sleep_already_attempted")
        for previous in claims:
            info = os.stat(previous, dir_fd=directory, follow_symlinks=False)
            _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()
                     and not info.st_mode & 0o077 and time.time() - info.st_mtime >= sleep_cooldown,
                     "sleep_cooldown")
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        os.fsync(directory)
    finally:
        os.close(directory)


def sleep_gate_ok(gate, fd, owner):
    info = os.fstat(fd)
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == owner
             and not info.st_mode & 0o077 and os.path.samestat(info, gate.lstat()), "sleep_gate_changed")


def sleep_wait(db, row, gate, fd, owner):
    run, _, iteration, raw = row
    deadline = time.monotonic() + 310
    sleep_gate_ok(gate, fd, owner)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        raise _Rejected("sleep_gate_busy") from None
    baseline = db.execute("SELECT MAX(seq) FROM events WHERE run_id=?", (run,)).fetchone()[0]
    while time.monotonic() < deadline:
        current = db.execute("SELECT id,state,iteration,config FROM runs WHERE current=1").fetchall()
        _require(current in ([row], [(run, "waiting", iteration, raw)]), "sleep_run_changed")
        if current[0][1] == "waiting":
            latest = db.execute("SELECT seq,iteration,level,message FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1",
                                (run,)).fetchone()
            if latest and latest[0] > baseline and latest[1:] == (iteration, "warning", sleep_boundary):
                sleep_gate_ok(gate, fd, owner)
                _require(sleep_failed(db, run, iteration), "sleep_attempt_changed")
                return latest[0]
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise _Rejected("sleep_boundary_timeout")


sleep_probe = r"""set -eu
test "$(getprop sys.boot_completed)" = 1
dumpsys power | grep -E 'mWakefulness='
dumpsys window displays | grep -E 'mCurrentFocus=|mFocusedApp='
dumpsys activity | grep -E 'mSleeping=|mSleepTokens=|ResumedActivity[:=]|mAodShowing=|mKeyguardGoingAway='
dumpsys window policy | grep -E 'showing=|inputRestricted=|screenState=|mIsShowing=|mInputRestricted=|mSimSecure=|mOccluded=|mShowingLockscreen=|mDreamingLockscreen='
"""


def sleep_sample(active, container, deadline):
    budget = min(18, deadline - time.monotonic())
    _require(budget > 0, "sleep_probe_timeout")
    # Use shell UID in the exact owned container. Broker.adb would recursively
    # acquire the instance lock already held by the caller.
    result = subprocess.run([*active.docker_base_cmd(), "exec", "--user", "2000:2000", container,
                             "/system/bin/sh", "-c", sleep_probe], env=active.docker_env(),
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=budget, check=True)
    _require(not result.stderr and 0 < len(result.stdout) <= 32768, "sleep_probe_ambiguous")
    return result.stdout.decode("utf-8")


def sleep_check(text, *, after=False, closed=False):
    def values(key):
        return re.findall(r"(?<!\S)" + key + r"=(\S+)", text)

    # secure=true describes configuration. Showing and input restriction on
    # both policy sources describe whether a lock is actually present.
    for key in ("showing", "inputRestricted", "mIsShowing", "mInputRestricted"):
        _require(values(key) == ["false"], "sleep_lock_unconfirmed")
    for key in ("mSimSecure", "mOccluded", "mShowingLockscreen", "mDreamingLockscreen",
                "mAodShowing", "mKeyguardGoingAway"):
        _require(all(v == "false" for v in values(key)), "sleep_lock_present")
    _require(values("screenState") == ["SCREEN_STATE_ON"] and values("mWakefulness") == ["Awake"],
             "sleep_power_unconfirmed")
    if after:
        def component(name):
            package, _, activity = name.partition("/")
            return package, package + activity if activity.startswith(".") else activity

        focused = re.findall(r"(?m)^\s*mCurrentFocus=Window\{\S+ u0 ([^\s}]+/[^\s}]+)", text)
        resumed = re.findall(r"(?<!\S)(?:top|m)?ResumedActivity[:=]\s*ActivityRecord\{\S+ u0 ([^\s}]+/[^\s}]+)", text)
        _require(values("mSleeping") == ["false"] and len(values("mCurrentFocus")) == len(focused) == 1
                 and resumed and all(component(name) == component(focused[0]) for name in resumed)
                 and '"keyguard", display 0' not in text, "sleep_focus_unverified")
        return
    _require(values("mSleeping") == ["true"] and values("mCurrentFocus") == ["null"]
             and not re.search(r"topResumedActivity=|mResumedActivity[:=]", text), "sleep_activity_not_stale")
    apps = re.findall(r"(?m)^\s*mFocusedApp=ActivityRecord\{\S+ u0 ([^\s}]+)", text)
    known = len(values("mFocusedApp")) == len(apps) == 1 and re.fullmatch(
        r"com\.android\.launcher3/[\w.]+|com\.android\.permissioncontroller/[\w.]*GrantPermissionsActivity"
        r"|com\.foxivpn\.company/com\.xdvpn\.app\.MainActivity", apps[0])
    _require(known or (closed and values("mFocusedApp") == ["null"]), "sleep_focus_unexpected")
    tokens = re.findall(r"(?m)^\s*mSleepTokens=(.*)$", text)
    token = re.fullmatch(r'\{-?\d+=\{"keyguard", display 0, acquire at (\d+) \((\d+) ms ago\)\}\}',
                         tokens[0].strip()) if len(tokens) == 1 else None
    _require(token and int(token[1]) > 0 and int(token[2]) >= 600000, "sleep_token_not_stale")
    return int(token[1]), int(token[2])


def recover_sleep(h, db, folder, d, row, config, admission):
    try:
        run, state, iteration, raw = row
        if (state != "running" or iteration < 3 or _pending(db)
                or not all(sleep_failed(db, run, i) for i in (iteration - 2, iteration - 1))):
            return "not_applicable"
        _require(json.loads(raw) == config and config["run_id"] == run and config["repeat_count"] == 0
                 and all(config.get(k) is True for k in ("shared_app", "identity_reservations", "verify_apk")),
                 "sleep_run_ineligible")
        import qa_graphics as gfx
        container = config["expected_container_id"]
        _require(re.fullmatch(r"[a-f0-9]{64}", container), "sleep_container_invalid")
        gate = gfx.STATE / (str(d) + ".lock")
        with os.fdopen(os.open(gate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as guard:
            marker = sleep_wait(db, row, gate, guard.fileno(), gfx.OWNER)

            def verify():
                sleep_gate_ok(gate, guard.fileno(), gfx.OWNER)
                current = db.execute("SELECT id,state,iteration,config FROM runs WHERE current=1").fetchall()
                latest = db.execute("SELECT seq,iteration,level,message FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1",
                                    (run,)).fetchone()
                _require(current == [(run, "waiting", iteration, raw)]
                         and latest == (marker, iteration, "warning", sleep_boundary), "sleep_boundary_changed")
                _require(not _pending(db), "sleep_receipt_pending")
                return h.trusted_device(d, config)

            broker = h.Broker(verify(), lambda *args: None, verify=verify, config=config)
            from xenoid import cli
            deadline = time.monotonic() + 300
            with cli.command_timeout(300), broker.owned_manager(deadline=deadline) as active:
                def preflight():
                    verify()
                    owned, _ = active._owned_container_record(timeout=5)
                    _require(owned and owned["Id"] == container and owned["State"]["Running"] is True,
                             "sleep_owner_changed")
                    _require(active._observe_pending_operations() == {"regeneration": None, "convergence": None}
                             and active._pending_proxy_restore is None and not gfx.pending(active, owned, d),
                             "sleep_native_busy")
                    epoch = active._userspace_runtime_epoch(deadline=deadline)
                    _require(epoch, "sleep_epoch_unknown")
                    return epoch

                previous = preflight()
                last_app = db.execute("""SELECT message FROM events WHERE run_id=? AND iteration=? AND level='output'
                    AND (message LIKE 'App closed%' OR message LIKE 'App opened:%')
                    ORDER BY seq DESC LIMIT 1""", (run, iteration)).fetchone()
                closed = last_app == ("App closed",)
                token, age = sleep_check(sleep_sample(active, container, deadline), closed=closed)
                time.sleep(2)
                with admission():
                    _require(preflight() == previous, "sleep_epoch_changed")
                    current, elapsed = sleep_check(sleep_sample(active, container, deadline), closed=closed)
                    _require(current == token and elapsed > age, "sleep_token_changed")
                    _require(preflight() == previous, "sleep_epoch_changed")
                    _require(deadline - time.monotonic() >= 210, "sleep_budget_exhausted")
                    sleep_claim(folder, container, token)
                    result = active.soft_reboot(timeout=180, require_health=True, reset_ssaid=False)
                    _require(result.get("ok") is True, "sleep_restart_failed")
                    epoch = preflight()
                    _require(epoch != previous, "sleep_restart_unverified")
                    health = active.daemon_client(timeout=8).health(timeout=8)
                    _require(health.get("ok") is True, "sleep_unhealthy")
                    sleep_check(sleep_sample(active, container, deadline), after=True)
                    _require(preflight() == epoch, "sleep_epoch_changed")
                    return "recovered"
    except _Rejected:
        raise
    except Exception:
        raise RuntimeError("sleep_recovery_unverified") from None
