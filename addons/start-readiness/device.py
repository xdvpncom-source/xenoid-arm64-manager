"""Per-device readiness checks for an explicit panel Start. No UI input is sent."""
from contextlib import ExitStack
import inspect
import json
import os
import re
import subprocess
import sys
import time


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def process(guest, action, vpn):
    require(action in ("reboot", "open", "poll"), "unknown_action")
    guest.guard()
    if action == "reboot":
        if guest.protected():
            return "protected_before"
        guest.reboot()
        guest.guard()
    if guest.protected():
        return "consent" if action == "poll" else "protected_after"
    if not vpn:
        return "ready"
    if action != "poll":
        guest.open_app()
    # Read consent only after a launch. Waiting never injects a tap or retries launch.
    guest.guard()
    return "ready" if guest.granted() and not guest.protected() else "consent"


class Android:
    def __init__(self, manager, req):
        self.manager = manager
        self.req = req
        self.binding = req["binding"]
        self.cid = self.binding["container_id"]
        self.pid = None
        self.user = req["user"]

    def android(self, *args, timeout=15):
        p = subprocess.run(["docker", "exec", self.cid, *args], capture_output=True,
                           timeout=timeout)
        require(not p.returncode, "android_unavailable")
        return p.stdout.decode(errors="replace").strip()

    def guard(self):
        m = self.manager
        require(m.context.instance_id == self.binding["instance_id"] and
                m.context.resource_tag == self.binding["resource_tag"], "ownership_changed")
        value, _ = m._owned_container_record(timeout=5)
        require(value and value["Id"] == self.cid and value["State"]["Running"] is True,
                "container_changed")
        pid = value["State"]["Pid"]
        require(type(pid) is int and pid > 0 and self.pid in (None, pid), "container_changed")
        self.pid = pid
        require(not any(os.path.lexists(m.context.state_root / name) for name in
                        ("device-regenerate-v3.json", "device-regenerate-v2.json",
                         "device-regenerate.json", "convergence-v1.json")), "pending_maintenance")
        unit = "xenoid-panel-script@%d.service" % self.req["device_id"]
        service = subprocess.run(["systemctl", "is-active", unit], capture_output=True,
                                 timeout=7, text=True)
        require(service.returncode == 3 and service.stdout.strip() in ("inactive", "failed"),
                "worker_busy")

    def verify_app(self):
        pkg = self.req["package"]
        require(self.android("am", "get-current-user") == self.user, "user_changed")
        path = self.android("pm", "path", "--user", self.user, pkg)
        require(path.startswith("package:/data/app/") and path.endswith("/base.apk")
                and "/" + pkg + "-" in path and len(path.splitlines()) == 1
                and ".." not in path, "package_unavailable")
        digest = self.android("sha256sum", path[8:], timeout=35).split()
        require(digest == [self.req["sha256"], path[8:]], "apk_changed")

    def protected(self):
        top = self.android("dumpsys", "activity", "activities")
        windows = self.android("dumpsys", "window", "windows")
        lines = [line for line in (top + "\n" + windows).splitlines()
                 if any(k in line for k in ("topResumedActivity=", "mResumedActivity:",
                                            "mCurrentFocus=", "mFocusedApp="))]
        require(any("/" in line for line in lines), "unknown_foreground")
        return any(re.search(r"PlayProtect|protectdialogs|vpndialogs|permissioncontroller|"
                             r"packageinstaller|GrantPermissionsActivity|ConfirmDeviceCredential|"
                             r"VerifyApps|[Pp]ackage[Vv]erifier", line, re.I) for line in lines)

    def epoch(self):
        stamp = self.manager._userspace_runtime_epoch(deadline=time.monotonic() + 15)
        require(isinstance(stamp, str) and stamp, "epoch_unavailable")
        return stamp

    def reboot(self):
        # This is the supported Android userspace restart, never device regeneration.
        m = self.manager
        require({"reset_ssaid", "require_health"} <= set(inspect.signature(m.soft_reboot).parameters),
                "unsupported_restart")
        before = self.epoch()
        self.guard()
        require(not self.protected(), "security_prompt")
        result = m.soft_reboot(timeout=180, require_health=True, reset_ssaid=False)
        require(result.get("ok") is True, "restart_unconfirmed")
        self.guard()
        require(self.epoch() != before, "epoch_unchanged")
        for _ in range(20):
            if (self.android("getprop", "sys.boot_completed") == "1"
                    and "package:android" in self.android("pm", "list", "packages",
                                                          "--user", self.user, "android").splitlines()):
                return
            time.sleep(2)
        raise RuntimeError("boot_not_ready")

    def open_app(self):
        self.verify_app()
        pkg = self.req["package"]
        lines = self.android("cmd", "package", "resolve-activity", "--brief", "--user", self.user,
                             "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER",
                             "-p", pkg).splitlines()
        require(lines and re.fullmatch(re.escape(pkg) + r"/[.A-Za-z0-9_$]+", lines[-1]),
                "launcher_unavailable")
        self.guard()
        require(not self.protected(), "security_prompt")
        message = self.android("am", "start", "-W", "--user", self.user, "-a",
                               "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER",
                               "-n", lines[-1], timeout=35)
        require("Status: ok" in message and "Error:" not in message, "launch_unconfirmed")

    def granted(self):
        result = self.android("appops", "get", "--user", self.user,
                              self.req["package"], "ACTIVATE_VPN")
        modes = re.findall(r"^\s*ACTIVATE_VPN\s*:\s*([a-z_]+)(?=\s|;|$)", result, re.I | re.M)
        if modes == ["allow"]:
            self.verify_app()
            return True
        return False


def run(req):
    sys.path.insert(0, "/opt/xenoid-fleet/panel-scripts")
    import script_host as host
    host.adopt_native_environment()
    sys.path.insert(0, str(host.UPSTREAM / "src"))
    from xenoid.config import InstanceError, resolve_instance
    from xenoid.backend import RuntimeManager

    i = req["device_id"]
    require(type(i) is int and i > 0 and re.fullmatch(r"[a-f0-9]{32}", req["run_id"])
            and re.fullmatch(r"[a-f0-9]{64}", req["binding"]["container_id"])
            and re.fullmatch(r"[0-9]+", req["user"]) and type(req["vpn"]) is bool, "bad_target")
    if req["vpn"]:
        require(re.fullmatch(r"[a-zA-Z_][\w]*(?:\.[a-zA-Z_][\w]*)+", req["package"])
                and re.fullmatch("[a-f0-9]{64}", req["sha256"]), "invalid_app")
    context, cfg, lease = resolve_instance("phone-%d" % i, project_root=host.UPSTREAM,
                                           migrate_legacy=False)
    m = RuntimeManager(context, cfg, lease)
    with ExitStack() as locks:
        try:
            locks.enter_context(m.instance_operation_lock(timeout_seconds=5))
        except InstanceError as exc:
            if exc.code != "instance_busy" or str(exc) != "instance operation in progress":
                raise
            # This response is possible only before any Android operation.
            return dict(ok=True, run_id=req["run_id"], device_id=i,
                        binding=req["binding"], result="busy_before_action")
        guest = Android(m, req)
        # Commit reboot and launch separately. The controller checks Stop between them.
        boot_first = req["action"] == "reboot" and req["vpn"]
        result = process(guest, req["action"], req["vpn"] and not boot_first)
        if boot_first and result == "ready":
            result = "open_next"
        guest.guard()
        return dict(ok=True, run_id=req["run_id"], device_id=i, binding=req["binding"], result=result)


if __name__ == "__main__":
    try:
        answer = run(json.load(sys.stdin))
    except Exception as exc:
        reason = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        answer = {"ok": False, "error": reason if re.fullmatch("[a-zA-Z_]{1,60}", reason)
                  else "device_not_ready"}
    print(json.dumps(answer, separators=(",", ":")))
