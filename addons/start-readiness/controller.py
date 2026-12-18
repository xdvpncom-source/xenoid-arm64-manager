"""Manual panel Start readiness. Each intent belongs to one run and one device."""
from concurrent.futures import ThreadPoolExecutor
import functools
import logging
import hashlib
import json
import re
import subprocess
import threading
import time

from apks import ApkLibrary
from storage import utc_now


POLL_SECONDS = 12
WAIT_SECONDS = 1800
MESSAGES = {
    "reboot": "در صف راه‌اندازی دوبارهٔ اندروید",
    "busy": "دستگاه مشغول است. پس از آزاد شدن دوباره بررسی می‌شود.",
    "booting": "در حال راه‌اندازی دوبارهٔ اندروید و بررسی آمادگی دستگاه",
    "opening": "در حال باز کردن برنامه برای مجوز VPN",
    "open": "اندروید آماده است. برنامه برای مجوز VPN باز می‌شود.",
    "protected": "پنجرهٔ امنیتی اندروید باز است. آن را در نمایش زندهٔ دستگاه بررسی کنید.",
    "consent": "منتظر مجوز VPN. اگر درخواست ظاهر نشد، در برنامه «اتصال» را بزنید و درخواست اندروید را بررسی کنید.",
    "ready": "اندروید آماده است. درخواست اجرای اسکریپت ارسال می‌شود.",
    "expired": "زمان انتظار برای آماده‌سازی تمام شد. پس از بررسی دستگاه، دوباره شروع کنید.",
    "interrupted": "نتیجهٔ آماده‌سازی قبلی مشخص نیست. برای جلوگیری از ریبوت تکراری، دوباره بررسی و شروع کنید.",
    "pending_maintenance": "بازسازی اندروید هنوز تمام نشده است. ابتدا وضعیت بازسازی را بررسی کنید.",
    "worker_busy": "اجرای قبلی روی دستگاه هنوز متوقف نشده است.",
    "apk_changed": "فایل نصب‌شده با نسخهٔ تخصیص‌یافته یکسان نیست.",
    "unconfirmed": "آماده‌سازی دستگاه تأیید نشد. لاگ اجرا را بررسی کنید.",
}
# Only one reboot per host at a time. The existing dispatch pool bounds total work.
_LOCKS = {}
_LOCK_GUARD = threading.Lock()


def remember(db, assignments):
    for item in assignments:
        db.execute("INSERT INTO panel_start_readiness(run_id,step,created,next_check) VALUES(?,?,?,0)",
                   (item["run_id"], "reboot", 0))
        db.execute("UPDATE device_script_runs SET detail=? WHERE run_id=? AND phase='new'",
                   (MESSAGES["reboot"], item["run_id"]))


@functools.lru_cache(maxsize=32)
def manifest(path, digest, stamp):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    if h.hexdigest() != digest:
        raise RuntimeError("apk_changed")
    result = subprocess.run(["/usr/bin/aapt", "dump", "badging", str(path)], timeout=15,
                            check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    match = re.match(rb"package: name='([a-zA-Z0-9_.]+)' ", result.stdout)
    if not match:
        raise RuntimeError("package_unavailable")
    return match[1].decode("ascii")


def request_for(storage, row, action):
    keys = ("instance_id", "resource_tag")
    binding = {key: row[key] for key in keys}
    binding["container_id"] = row["startup_container_id"]
    host = storage.get_host(row["host_id"])
    matches = [d for d in host["devices"] if d.get("id") == row["device_id"]]
    if (len(matches) != 1 or matches[0].get("status") != "running"
            or any(matches[0].get(k) != v for k, v in binding.items())):
        raise RuntimeError("ownership_changed")
    with storage.connection() as db:
        source = db.execute("SELECT source FROM device_script_versions WHERE script_id=? AND version=?",
                            (row["script_id"], row["version"])).fetchone()
    script = storage.vault.decrypt(source[0])
    vpn = b"ACTIVATE_VPN" in script and b"VPN preflight" in script
    opts = json.loads(row["execution_options"])
    req = dict(action=action, binding=binding, device_id=row["device_id"], run_id=row["run_id"],
               user=opts.get("android_user") or "0", vpn=vpn)
    if row["assigned_apk"]:
        assigned = json.loads(row["assigned_apk"])
        current = storage.installed_apk_binding(row["host_id"], row["device_id"])
        if (not current or current["apk_id"] != assigned["id"] or current["sha256"] != assigned["sha256"]
                or any(current[k] != row[k] for k in keys)):
            raise RuntimeError("apk_changed")
        if vpn:
            apk = storage.get_apk(assigned["id"], private=True)
            path = ApkLibrary(storage).path(apk["blob"])
            st = path.stat()
            pkg = manifest(path, assigned["sha256"], (st.st_ino, st.st_size, st.st_mtime_ns))
            if opts.get("package") not in (None, "", pkg):
                raise RuntimeError("apk_changed")
            req.update(package=pkg, sha256=assigned["sha256"])
    elif vpn:
        raise RuntimeError("package_unavailable")
    return req


def call(ssh, request):
    result = ssh.root(["python3", "-B", "-c", DEVICE_SOURCE],
                      stdin=json.dumps(request).encode(), timeout=360, capture=16384)
    body = json.loads(result.stdout)
    if (result.code or not isinstance(body, dict) or body.get("ok") is not True):
        error = body.get("error") if isinstance(body, dict) else None
        raise RuntimeError(error if isinstance(error, str) and re.fullmatch("[a-z_]{1,60}", error)
                           else "device_not_ready")
    if any(body.get(k) != request[k] for k in ("run_id", "device_id", "binding")):
        raise RuntimeError("ownership_changed")
    return body.get("result")


def inspect_run(db, run_id):
    return db.execute("""SELECT r.*, p.step, p.created, p.next_check
        FROM device_script_runs r JOIN panel_start_readiness p USING(run_id)
        WHERE r.run_id=? AND r.is_current=1 AND r.phase='new' AND r.desired='run'
        AND r.shared_app=1""", (run_id,)).fetchone()


def update(db, row, step, message, event, *, delay=0, failed=False):
    db.execute("UPDATE panel_start_readiness SET step=?,next_check=? WHERE run_id=?",
               (step, int(time.time()) + delay, row["run_id"]))
    if failed or row["detail"] != message:
        db.execute("""UPDATE device_script_runs SET state=?,phase=?,detail=?,updated_at=?
                    WHERE run_id=?""", ("failed" if failed else "queued", "done" if failed else "new",
                                        message, utc_now(), row["run_id"]))
        event(db, row, "error" if failed else "info", message)


def advance(storage, ssh, run_id, action, event):
    with storage.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = inspect_run(db, run_id)
        if not row or row["step"] != action or row["next_check"] > time.time():
            return False
        if not row["created"]:
            db.execute("UPDATE panel_start_readiness SET created=? WHERE run_id=?",
                       (int(time.time()), run_id))
        elif time.time() - row["created"] > WAIT_SECONDS:
            update(db, row, "expired", MESSAGES["expired"], event, failed=True)
            return False
        if action in ("booting", "opening"):
            # A prior controller may have lost the reply. Never resend a mutation.
            update(db, row, "interrupted", MESSAGES["interrupted"], event, failed=True)
            return False
        marker = {"reboot": "booting", "open": "opening", "poll": "poll"}[action]
        if action != "poll":
            update(db, row, marker, MESSAGES[marker], event)
    try:
        req = request_for(storage, row, action)
        with storage.connection() as db:
            check = inspect_run(db, run_id)
            if not check or check["step"] != marker:
                return False
        result = call(ssh, req)
        choices = {"reboot": {"protected_before", "protected_after", "open_next", "ready"},
                   "open": {"protected_after", "ready", "consent"}, "poll": {"consent", "ready"}}
        if (result not in choices[action] | {"busy_before_action"} or
                (action == "reboot" and req["vpn"] and result == "ready")):
            raise RuntimeError("unconfirmed")
        step, label, delay = {
            "busy_before_action": (action, "busy", POLL_SECONDS),
            "protected_before": ("reboot", "protected", POLL_SECONDS),
            "protected_after": ("open", "protected", POLL_SECONDS),
            "open_next": ("open", "open", 0),
            "consent": ("poll", "consent", POLL_SECONDS),
            "ready": ("ready", "ready", 0),
        }[result]
        message = MESSAGES[label]
    except Exception as exc:
        code = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        code = code if re.fullmatch("[a-zA-Z_]{1,60}", code) else "unconfirmed"
        step, delay = "failed", 0
        message = MESSAGES.get(code, MESSAGES["unconfirmed"]) + " (" + code + ")"
    with storage.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        latest = inspect_run(db, run_id)
        if not latest or latest["step"] != marker:
            return False
        update(db, latest, step, message, event, delay=delay, failed=step == "failed")
    return step == "ready"


def before_dispatch(storage, ssh, snapshot, event):
    if snapshot["phase"] != "new" or snapshot["desired"] != "run" or not snapshot["shared_app"]:
        return True
    run_id = snapshot["run_id"]
    with storage.connection() as db:
        record = db.execute("SELECT step,next_check FROM panel_start_readiness WHERE run_id=?",
                            (run_id,)).fetchone()
    if not record or record["step"] == "ready":
        return True
    if record["next_check"] > time.time():
        return False
    if record["step"] != "reboot":
        return advance(storage, ssh, run_id, record["step"], event)
    with _LOCK_GUARD:
        lock = _LOCKS.setdefault(snapshot["host_id"], threading.Lock())
    if not lock.acquire(blocking=False):
        return False
    try:
        return advance(storage, ssh, run_id, "reboot", event)
    finally:
        lock.release()


# The controller keeps polling and can process Stop while Android restarts.
# Bound admission explicitly so no stale work builds up in an executor queue.
_POOL = ThreadPoolExecutor(max_workers=12, thread_name_prefix="android-start")
_PENDING = set()
_REBOOT_HOSTS = set()
_ADMISSION = threading.Lock()


def schedule(storage, ssh, snapshot, event):
    if snapshot["phase"] != "new" or snapshot["desired"] != "run" or not snapshot["shared_app"]:
        return True
    run_id, host = snapshot["run_id"], snapshot["host_id"]
    with storage.connection() as db:
        item = db.execute("SELECT step,next_check FROM panel_start_readiness WHERE run_id=?",
                          (run_id,)).fetchone()
    if not item or item["step"] == "ready":
        return True
    if item["next_check"] > time.time():
        return False
    reboot = item["step"] == "reboot"
    with _ADMISSION:
        if run_id in _PENDING or len(_PENDING) >= 12 or (reboot and host in _REBOOT_HOSTS):
            return False
        _PENDING.add(run_id)
        if reboot:
            _REBOOT_HOSTS.add(host)

    def release():
        with _ADMISSION:
            _PENDING.discard(run_id)
            if reboot:
                _REBOOT_HOSTS.discard(host)

    def prepare():
        try:
            before_dispatch(storage, ssh, snapshot, event)
        except Exception:
            logging.getLogger(__name__).exception("Device preparation could not be recorded")
        finally:
            release()

    try:
        _POOL.submit(prepare)
    except Exception:
        release()
        raise
    return False
