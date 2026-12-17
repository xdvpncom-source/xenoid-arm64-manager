"""One bounded userspace restart for a confirmed, pre-journal Play Store ANR."""

import hashlib
import json
import os
import time
from datetime import datetime, timezone


class _Rejected(RuntimeError):
    pass


def _require(condition, code):
    if not condition:
        raise _Rejected(code)


def _pending(db):
    return db.execute("""
        SELECT run_id,iteration,operation_key,document FROM regeneration_receipts
        WHERE json_extract(document, '$.status') IS NOT 'committed' LIMIT 2
    """).fetchall()


def _claim(folder, run, iteration):
    key = hashlib.sha256(json.dumps([run, iteration]).encode()).hexdigest()
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fd = os.open(".play-anr-" + key, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
        except FileExistsError:
            raise _Rejected("play_already_attempted") from None
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        os.fsync(directory)
    finally:
        os.close(directory)


def _check_anr(active, deadline):
    service = active.google_services_status(require_runtime=True)
    checks = service["live"]["checks"]
    _require(service.get("error") == "google_services_runtime_not_ready"
             and service.get("provider") == "microg" and service.get("hostReady") is True and service.get("runtimeChecked") is True
             and service["binding"]["state"] == "committed"
             and all(service["runtimeIdentity"][k] is True for k in
                     ("rootfsBootInputMatches", "labelsMatch", "commandMatch"))
             and service["effectiveComponents"]["playStoreSeed"]["enabled"] is True,
             "play_runtime_mismatch")
    _require([k for k, v in checks.items() if v.get("ok") is not True] == ["processStability"]
             and checks["processStability"]["code"] == "google_services_process_unstable",
             "play_other_failure")
    status = active._microg_process_stability(
        service["effectiveComponents"], min(deadline, time.monotonic() + 65),
        gms_process="com.google.android.gms")
    _require(status.get("ok") is False and status.get("code") == "google_services_process_unstable"
             and status.get("detail") == "com.android.vending:ANR", "play_anr_unconfirmed")


def recover(h, db, folder, d, row, config, admission):
    """The caller rechecks worker ownership under operation.lock at admission."""
    try:
        initial = _pending(db)
        if not initial:
            return "not_applicable"
        run, state, iteration, raw = row
        if len(initial) != 1 or initial[0][:2] != (run, iteration):
            return "not_applicable"
        before = json.loads(initial[0][3])
        _require(before.get("status") == "pending" and before.get("native_journal") is None
                 and before.get("last_error") == "regeneration_preparation_image_change_required"
                 and before.get("preparation") is None, "play_receipt_ineligible")
        _require((datetime.now(timezone.utc) - datetime.fromisoformat(before["created_at"])).total_seconds() > 300,
                 "play_receipt_recent")
        _require(state == "running" and config == json.loads(raw)
                 and all(config.get(k) is True for k in ("shared_app", "identity_reservations", "verify_apk")),
                 "play_run_ineligible")

        def verify():
            current = db.execute("SELECT id,state,iteration,config FROM runs WHERE current=1").fetchall()
            _require(current in ([(run, "running", iteration, raw)], [(run, "waiting", iteration, raw)]),
                     "play_run_changed")
            return h.trusted_device(d, config)

        broker = h.Broker(verify(), lambda *args: None, verify=verify, config=config)
        from xenoid import cli
        deadline = time.monotonic() + 396
        with cli.command_timeout(396), broker.owned_manager(deadline=deadline) as active:
            def preflight():
                verify()
                pending = _pending(db)
                _require(len(pending) == 1 and pending[0][:2] == (run, iteration), "play_receipt_changed")
                doc = json.loads(pending[0][3])
                _require(doc.get("status") == "pending"
                         and doc.get("last_error") == "regeneration_preparation_image_change_required"
                         and all(doc.get(k) is None for k in
                                 ("native_journal", "native_completion", "result", "preparation", "completed_at")),
                         "play_receipt_ineligible")
                age = datetime.now(timezone.utc) - datetime.fromisoformat(doc["created_at"])
                _require(age.total_seconds() > 300, "play_receipt_recent")
                _require(broker.regeneration_binding(active) == doc["binding"]
                         and doc["binding"]["container_id"] == config["expected_container_id"],
                         "play_binding_changed")
                _require(active._observe_pending_operations() == {"regeneration": None, "convergence": None}
                         and active._pending_proxy_restore is None, "play_native_busy")
                stable = cli.DeviceIdentityStore(active.context).load()["stable"]
                _require(cli.stable_identity_digest(stable) == doc["before_digest"], "play_identity_changed")
                event = db.execute("""
                    SELECT message FROM events WHERE run_id=? AND iteration=? AND level='output'
                    AND (message LIKE 'App closed%' OR message LIKE 'App opened:%')
                    ORDER BY seq DESC LIMIT 1
                """, (run, iteration)).fetchone()
                _require(event and event[0] == "App closed", "play_app_not_closed")
                return pending[0], broker.regeneration_data_fence(active)

            original = preflight()
            previous = active._userspace_runtime_epoch()
            _require(previous, "play_epoch_unknown")
            _check_anr(active, deadline)
            with admission():
                _require(previous == active._userspace_runtime_epoch() and original == preflight(), "play_state_changed")
                _require(deadline - time.monotonic() >= 180, "play_budget_exhausted")
                # Consume even an ambiguous attempt. Never touch the native journal or the receipt.
                _claim(folder, run, iteration)
                result = active.soft_reboot(timeout=180, reset_ssaid=False, require_health=True)
                _require(result.get("ok") is True, "play_restart_failed")
                epoch = active._userspace_runtime_epoch()
                _require(epoch and previous != epoch, "play_restart_unverified")
                service = active.google_services_status(require_runtime=True)
                _require(service.get("ok") is True and service.get("ready") is True and service.get("error") is None
                         and service.get("runtimeChecked") is True, "play_still_unhealthy")
                _require(epoch == active._userspace_runtime_epoch() and original == preflight(), "play_state_changed")
                return "recovered"
    except _Rejected:
        raise
    except Exception:
        raise RuntimeError("play_recovery_unverified") from None
