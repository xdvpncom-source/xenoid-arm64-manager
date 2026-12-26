"""Short-lived, locked APK verification and fresh-install helper for the fleet controller."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import time


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def recover(guest, request, sleep=time.sleep):
    """Issue at most one install. Only a readback counts as success."""
    target, old = request["package"], request["old_package"]
    mode = request["mode"]
    require(mode in ("fresh", "pending", "timeout", "verify"), "invalid_mode")

    def confirmed():
        guest.guard()
        packages = guest.packages()
        require(not old or old == target or old not in packages, "previous_package_present")
        if target not in packages:
            return False
        path = packages[target]
        require(path, "retained_package")
        actual = guest.hash(path)
        if (mode == "pending" and old == target and actual == request.get("old_sha256")
                and actual and actual != request["sha256"]):
            return False
        require(actual == request["sha256"], "other_package_version")
        guest.verify_installer(target)
        guest.guard()
        return True

    if confirmed():
        return "already_installed"
    require(mode != "verify", "not_installed")
    # A timeout can precede the Android commit. Give pending sessions time to settle.
    if mode == "timeout" or guest.active():
        for delay in (1, 2, 4, 8):
            sleep(delay)
            if confirmed():
                return "already_installed"
    require(not guest.active(), "installer_busy")
    if confirmed():
        return "already_installed"
    guest.guard()
    try:
        guest.install()
    except TimeoutError:
        # Never resend an uncertain write, even if the command lost its response.
        pass
    for wait in (0, 1, 2, 4):
        if wait:
            sleep(wait)
        if confirmed():
            return "installed"
    raise RuntimeError("install_unconfirmed")


PACKAGE = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)*")
STAGE = re.compile(r"/tmp/xenoid-fleet-apk\.[a-zA-Z0-9]{10}/package\.apk")
TEMP = re.compile(r"/data/local/tmp/xenoid-recovery\.[a-zA-Z0-9]{10}")
INSTALLER = "com.android.vending"


class Guest:
    def __init__(self, manager, req):
        self.m = manager
        self.req = req
        self.binding = req["binding"]
        self.cid = self.binding["container_id"]
        self.pid = None
        self.root = manager.context.state_root
        self.initial = self.journal()

    def journal(self):
        for name in ("convergence-v1.json", "device-regenerate.json", "device-regenerate-v2.json"):
            require(not os.path.lexists(self.root / name), "other_maintenance")
        path = self.root / "device-regenerate-v3.json"
        if not os.path.lexists(path):
            return None
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_size < 4 * 1024**2, "invalid_journal")
        raw = path.read_bytes()
        data = json.loads(raw)
        require(data.get("schema") == "dev.xenoid.device-regenerate/v3"
                and data.get("instanceId") == self.binding["instance_id"]
                and data.get("phase") in ("storage_identity_committed", "verified"),
                "maintenance_not_quiescent")
        return info.st_ino, info.st_mtime_ns, hashlib.sha256(raw).digest()

    def guard(self):
        ctx = self.m.context
        require(ctx.instance_id == self.binding["instance_id"] and
                ctx.resource_tag == self.binding["resource_tag"], "instance_changed")
        value, _ = self.m._owned_container_record(timeout=5)
        require(value and value["Id"] == self.cid and value["State"]["Running"] is True,
                "container_changed")
        pid = value["State"]["Pid"]
        require(type(pid) is int and pid > 0 and self.pid in (None, pid), "runtime_changed")
        self.pid = pid
        unit = "xenoid-panel-script@%d.service" % self.req["device_id"]
        status = subprocess.run(["systemctl", "is-active", unit], capture_output=True,
                                text=True, timeout=6)
        require(status.returncode == 3 and status.stdout.strip() in ("inactive", "failed"),
                "worker_not_idle")
        require(self.journal() == self.initial, "maintenance_changed")
        if self.initial:
            self.terminal_worker()

    def terminal_worker(self):
        path = Path("/var/lib/xenoid-panel-scripts") / str(self.req["device_id"]) / "runs.db"
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=3)
        try:
            rows = db.execute("SELECT state, config FROM runs WHERE current=1").fetchall()
        finally:
            db.close()
        require(len(rows) == 1 and rows[0][0] in ("stopped", "completed", "failed"),
                "worker_not_terminal")
        cfg = json.loads(rows[0][1])
        require(cfg.get("expected_container_id") == self.cid and
                cfg.get("resource_tag") == self.binding["resource_tag"], "worker_changed")

    def android(self, *args, timeout=15):
        result = subprocess.run(["docker", "exec", self.cid, *args],
                                capture_output=True, timeout=timeout)
        require(not result.returncode, "android_command_failed")
        return result.stdout.decode().strip()

    def packages(self):
        require(self.android("getprop", "sys.boot_completed") == "1"
                and self.android("am", "get-current-user") == "0", "android_not_ready")
        users = self.android("pm", "list", "users").splitlines()
        require(len(users) == 2 and users[0] == "Users:" and
                re.fullmatch(r"\s*UserInfo\{0:.*\} running", users[1]), "unsupported_users")
        listing = self.android("pm", "list", "packages", "-f", "-u", "--user", "0")
        packages = {}
        for line in listing.splitlines():
            path, sep, package = line.removeprefix("package:").rpartition("=")
            require(line.startswith("package:") and sep and PACKAGE.fullmatch(package)
                    and package not in packages, "invalid_package_listing")
            packages[package] = path if path.startswith("/") else None
        require(packages.get("android"), "incomplete_package_listing")
        name = self.req["package"]
        if name in packages:
            expected = packages[name]
            require(expected and expected.startswith("/data/app/") and
                    ("/" + name + "-") in expected and expected.endswith("/base.apk")
                    and ".." not in expected and
                    self.android("pm", "path", "--user", "0", name) == "package:" + expected,
                    "ambiguous_package")
        return packages

    def hash(self, path):
        output = self.android("sha256sum", path, timeout=45).split()
        require(len(output) == 2 and output[1] == path, "invalid_digest")
        return output[0]

    def verify_installer(self, package):
        listing = self.android("pm", "list", "packages", "-i", "--user", "0", package)
        # The package filter is a substring search. Accept exactly one record
        # for the requested package, never a similarly named application.
        records = [fields for line in listing.splitlines()
                   if (fields := line.split()) and fields[0] == "package:" + package]
        require(records == [["package:" + package, "installer=" + INSTALLER]],
                "installer_mismatch")

    def active(self):
        listing = self.android("dumpsys", "package", "installs")
        _, sep, tail = listing.partition("Active install sessions:")
        active, end, _ = tail.partition("Finalized install sessions:")
        require(sep and end, "unknown_installer_state")
        if not active.strip():
            return False
        # Android can retain abandoned sessions in the active section until
        # its pending callbacks drain. Unknown session formats remain busy.
        parts = re.split(r"(?m)^[ \t]*Active Session [0-9]+:[ \t]*$", active)
        if len(parts) < 2 or parts[0].strip():
            return True
        return any(re.findall(r"\bmDestroyed=(\w+)", item) != ["true"]
                   or set(re.findall(r"\bisStaged=(\w+)", item)) != {"false"}
                   for item in parts[1:])

    def install(self):
        # The panel already verified its upload. Stream from a single open fd and
        # independently verify the guest copy before invoking PackageManager.
        path = self.req["target"]
        require(STAGE.fullmatch(path), "invalid_upload")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_size == self.req["size"] > 0,
                    "invalid_upload_size")
            temp = self.android("mktemp", "/data/local/tmp/xenoid-recovery.XXXXXXXXXX")
            require(TEMP.fullmatch(temp), "invalid_temporary_path")
            try:
                # stdin is a host file, never passed to the guest shell as code.
                with subprocess.Popen(["docker", "exec", "-i", self.cid, "sh", "-c",
                                       'cat > "$1" && chmod 644 "$1"', "sh", temp],
                                      stdin=stream, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL) as writer:
                    try:
                        require(writer.wait(timeout=90) == 0, "guest_transfer_failed")
                    except subprocess.TimeoutExpired:
                        writer.kill()
                        raise
                require(self.hash(temp) == self.req["sha256"], "guest_digest_mismatch")
                self.guard()
                require(not self.active(), "installer_busy")
                packages = self.packages()
                name, old = self.req["package"], self.req["old_package"]
                flag = "-R"
                if name in packages:
                    require(self.req["mode"] == "pending" and old == name and packages[name]
                            and self.hash(packages[name]) == self.req.get("old_sha256"),
                            "package_appeared")
                    flag = "-r"  # Android enforces signature and version checks.
                else:
                    require(old not in packages, "previous_package_appeared")
                self.guard()
                try:
                    output = self.android("pm", "install", flag, "-i", INSTALLER,
                                          "--user", "0", temp, timeout=120)
                except subprocess.TimeoutExpired as exc:
                    raise TimeoutError("pm_timeout") from exc
                require(output == "Success", "package_manager_failed")
            finally:
                self.android("rm", "-f", temp)


def run(req):
    sys.path.insert(0, "/opt/xenoid-fleet/panel-scripts")
    import script_host as host
    host.adopt_native_environment()
    sys.path.insert(0, str(host.UPSTREAM / "src"))
    from xenoid.config import resolve_instance
    from xenoid.backend import RuntimeManager

    i = req["device_id"]
    require(type(i) is int and i > 0 and PACKAGE.fullmatch(req["package"])
            and (req["old_package"] is None or PACKAGE.fullmatch(req["old_package"]))
            and re.fullmatch("[0-9a-f]{64}", req["sha256"])
            and re.fullmatch("[0-9a-f]{64}", req["binding"]["container_id"]), "invalid_request")
    context, cfg, lease = resolve_instance("phone-%d" % i, project_root=host.UPSTREAM,
                                           migrate_legacy=False)
    m = RuntimeManager(context, cfg, lease)
    with m.instance_operation_lock(timeout_seconds=15):
        guest = Guest(m, req)
        if guest.initial:
            guest.guard()
            if time.time() - guest.initial[1] / 1e9 < 240:
                time.sleep(5)
                guest.guard()
        result = recover(guest, req)
        return {key: req[key] for key in ("device_id", "binding", "sha256", "package")} | {
            "result": result, "ok": True}


if __name__ == "__main__":
    try:
        answer = run(json.load(sys.stdin))
    except Exception as exc:
        reason = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        answer = {"ok": False, "error": reason if re.fullmatch("[a-zA-Z0-9_]{1,70}", reason)
                  else "device_check_failed"}
    print(json.dumps(answer, separators=(",", ":")))
