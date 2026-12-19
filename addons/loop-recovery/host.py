"""One panel-requested health check. Executed over the panel's pinned SSH transport."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time

SCRIPTS = Path("/opt/xenoid-fleet/panel-scripts")
LOCATION = "identity_location_epoch_unverified"
READER = "ui_reader_cleanup_unconfirmed"
READBACK = "identity_readback_failed"
REQUEST_CLEANUP = "Device request cleanup did not finish before shutdown"
ORPHAN_WORKFLOW = "b74af34aabae15ce56a9223788972b2db7258db28d0fbdae058a52e5de731c2a"
ORPHAN_SOURCE_SHA = "6b16ad3d0ee0a44a1dc6dc25caa16cff87f5cdbc35e027765d708a324df22e66"
APP_DEADLINE = ("output", "QA attempt failed: app deadline reached after 300s")
READER_WAIT = ("warning", "Waiting for native ownership before UI reader cleanup")
PINS = {
    "script_host.py": ("73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356",
                       "e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f"),
    "qa_ui_reader.py": ("e88c59ad3555aaadb28c061e2eb8d486c3ba3a4d5a108a3a4842eb5dba07354e",),
    "identity_reservations.py": ("23df019e4699d8687401858bf38f4629794637bcc84fb46697f1f6c8d71e7bf3",
                                 "dbb5349342a3a886bfe4528c565f1f210195815961f13b2d1a301bd8a95d3f8e"),
}


class Blocked(Exception):
    pass


def require(value, reason):
    if not value:
        raise Blocked(reason)


def check_event(db, row, detail):
    run, state, iteration, _ = row
    events = db.execute("SELECT level,message FROM events WHERE run_id=? AND iteration=? ORDER BY seq DESC LIMIT 3",
                        (run, iteration)).fetchall()
    require(state == "failed" and events and events[0] == ("error", detail), "different_failure")
    if detail in (LOCATION, READBACK):
        require(events[1:] == [("info", f"Iteration {iteration} started")], "app_work_possible")
        if detail == READBACK:
            # Only the pre-app failure immediately following a timed-out attempt.
            # The worker may log ownership waits while draining the UI reader.
            require(iteration >= 2, "not_retry_exit")
            prior = db.execute("""SELECT level,message FROM events WHERE run_id=? AND iteration=?
                               ORDER BY seq DESC LIMIT 16""", (run, iteration - 1)).fetchall()
            retry = ("error", f"Iteration {iteration - 1} failed (retry requested); next attempt in 0s")
            require(prior and prior[0] == retry, "not_retry_exit")
            first = next((event for event in prior[1:] if event != READER_WAIT), None)
            require(first == APP_DEADLINE, "not_retry_exit")
    else:
        require(detail in (READER, REQUEST_CLEANUP) and events[1:2] == [APP_DEADLINE], "not_retry_exit")


def consent_blocked(db, row, message, detail):
    """Require the exact preflight failure from this pinned run, before app work."""
    run, state, iteration, _ = row
    if not message or state not in ("running", "failed"):
        return False
    if state == "running":
        if iteration < 3 or detail:
            return False
        first, last = iteration - 2, iteration
    else:
        # A location failure can mask an earlier failed preflight.
        if iteration < 2 or detail != LOCATION:
            return False
        first = last = iteration - 1
    rows = db.execute("""SELECT iteration,level,message FROM events WHERE run_id=?
        AND iteration BETWEEN ? AND ? ORDER BY seq DESC LIMIT 48""", (run, first, last)).fetchall()
    for i in range(first, last + 1):
        events = [(level, text) for n, level, text in rows if n == i]
        if i != iteration:
            if not events or events.pop(0) != ("error", f"Iteration {i} failed (retry requested); next attempt in 0s"):
                return False
        if events[:2] != [("output", "Retry requested after 15s. This attempt is not successful"),
                          ("output", message)]:
            return False
    if state == "running":
        fresh = db.execute("""SELECT (julianday('now') - julianday(time)) * 86400, message
            FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1""", (run,)).fetchone()
        if not fresh or fresh[0] is None or not 0 <= fresh[0] < 12 or fresh[1] != events[0][1]:
            return False
    return True


def check_readers(manager, owned):
    # No signal or deletion is authorized here. Even an unknown or half-started
    # shell referencing a reader workspace must block a replacement.
    import qa_ui_reader as ui
    probe = ui.PersistentUiReader(manager, owned["Id"], None, None, threading.Event(), defer_start=True)
    pid = owned["State"]["Pid"]
    probe.pidns = os.readlink(f"/proc/{pid}/ns/pid")
    require(re.fullmatch(r"pid:\[[0-9]+\]", probe.pidns), "bad_namespace")
    probe._cleanup_deadline = time.monotonic() + 10
    for process in probe._guest_processes(cleanup=True):
        require(not any(ui.MAIN_CLASS.encode() in arg or b"/data/local/tmp/xenoid-ui-reader-" in arg
                        for arg in process["cmdline"]), "reader_live")


def cleanup_orphan(h, identity, db, folder, d, row, config, detail, manager, verify, enabled):
    # Pending receipts/journals are rejected by verify before loading this
    # optional helper. Original pre-owner/native GEN handoffs never enter it.
    if not enabled or detail != LOCATION or hashlib.sha256(config['source'].encode()).hexdigest() != ORPHAN_WORKFLOW:
        return None
    verify()
    require(hashlib.sha256(ORPHAN_SOURCE.encode()).hexdigest() == ORPHAN_SOURCE_SHA, 'orphan_helper_changed')
    module = {'__name__': '_terminal_orphan_app'}
    exec(compile(ORPHAN_SOURCE, '<terminal-orphan-app>', 'exec'), module)
    try:
        return module['cleanup'](h, identity, db, folder, d, row, config, manager, verify)
    except module['RetainedIdentityRefused'] as error:
        raise Blocked(str(error)) from None


def prove_idle(h, identity, db, folder, d, row, config, detail, *, cleanup_enabled=False):
    from qa_resource_runtime import pending_profile
    check_event(db, row, detail)
    identity._terminal_worker(folder)
    manager = h.trusted_device(d, config)
    with manager.instance_operation_lock(timeout_seconds=8):
        def ownership():
            require(db.execute("SELECT id,state,iteration,config FROM runs WHERE current=1").fetchall() == [row],
                    "run_changed")
            require(not db.execute("SELECT 1 FROM regeneration_receipts WHERE json_extract(document, '$.status') IS NOT 'committed'").fetchone(),
                    "receipt_pending")
            require(manager._observe_pending_operations() == {"regeneration": None, "convergence": None}
                    and manager._pending_proxy_restore is None, "native_pending")
            owned, _ = manager._owned_container_record(timeout=5)
            require(owned and owned["Id"] == config["expected_container_id"] and owned["State"]["Running"] is True
                    and not pending_profile(manager, owned), "owner_changed")
            bound = identity.process_binding(owned)
            root = identity.run_folder(folder, row[0])
            if root and os.path.lexists(root / "active.json"):
                active, req = identity.active_request(root, row[0])
                ack = identity._recovery_ack((root / active["path"]).with_suffix(".ack.json"), req)
                require(ack and ack["decision"] == "finalized", "reservation_pending")
            if detail in (READER, REQUEST_CLEANUP, READBACK):
                check_readers(manager, owned)
            return bound

        expected = cleanup_orphan(h, identity, db, folder, d, row, config, detail,
                                  manager, ownership, cleanup_enabled)

        def witness():
            bound = ownership()
            # Authenticated live read with exact stored digest, epoch, radio
            # payload and process proofs. Do not copy or synthesize an observation.
            observed = identity.observe(manager)
            require(expected is None or observed == expected, 'orphan_live_identity_changed')
            return bound, observed

        first = witness()
        time.sleep(1)
        require(first == witness(), "unstable_readback")
        identity._terminal_worker(folder)
    return "eligible"


def guarded_recover(h, db, folder, d, row, config, admission):
    handler = recover if _pending(db) else recover_sleep
    return handler(h, db, folder, d, row, config, admission)


def inspect_one(target, repair):
    for name, expected in PINS.items():
        path = SCRIPTS / name
        require(not path.is_symlink() and path.stat().st_uid == 0 and not path.stat().st_mode & 0o022
                and hashlib.sha256(path.read_bytes()).hexdigest() in expected, "helper_changed")
    sys.path.insert(0, str(SCRIPTS))
    import script_host as h
    import identity_reservations as identity
    os.chdir(h.UPSTREAM)
    os.environ["XENOID_PROJECT"] = str(h.UPSTREAM)
    h.adopt_native_environment()
    d = target["device_id"]
    require(type(d) is int and d > 0, "invalid_device")
    folder = h.STATE / str(d)
    identity.directory(folder)
    with (folder / "operation.lock").open("rb") as lock, contextlib.closing(
            sqlite3.connect("file:" + str(folder / "runs.db") + "?mode=ro", uri=True, timeout=5)) as db:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rows = db.execute("SELECT id,state,iteration,config FROM runs WHERE current=1").fetchall()
        require(len(rows) == 1, "no_unique_run")
        row = rows[0]
        config = json.loads(row[3])
        require(row[:3] == (target["run_id"], target["state"], target["iteration"])
                and all(config[k] == target[k] for k in ("instance_id", "resource_tag", "run_id", "script_id", "version"))
                and config["expected_container_id"] == target["container_id"] and config["repeat_count"] == 0
                and all(config[k] is True for k in ("verify_apk", "identity_reservations", "shared_app"))
                and hashlib.sha256(config["source"].encode()).hexdigest() == target["source_sha"], "assignment_changed")
        if row[1] == "failed":
            check_event(db, row, target["detail"])
        if consent_blocked(db, row, target.get("legacy_consent"), target["detail"]):
            require(db.execute("SELECT id,state,iteration,config FROM runs WHERE current=1").fetchall() == [row],
                    "run_changed")
            return "consent_required"
        if target.get("consent_only"):
            return "deferred consent_changed"
        if row[1] == "running":
            worker = identity._recovery_worker(folder)
            # Let the normal stop path take operation.lock during the slow
            # read-only probes. Reacquire nonblocking for the restart only.
            fcntl.flock(lock, fcntl.LOCK_UN)

            @contextlib.contextmanager
            def admission():
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                require(worker == identity._recovery_worker(folder), "worker_changed")
                yield

            return repair(h, db, folder, d, row, config, admission)
        return prove_idle(h, identity, db, folder, d, row, config, target["detail"],
                          cleanup_enabled=target.get('cleanup_orphan_app') is True)
