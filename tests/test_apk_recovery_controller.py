"""Exercise the deployment decisions with no Android, HTTP or SSH access."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "addons" / "apk-recovery"


class RemoteError(Exception):
    pass


class Cancelled(RemoteError):
    pass


def load(name):
    spec = importlib.util.spec_from_file_location("apk_recovery_" + name, SOURCE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with patch.dict(sys.modules, {"remote": SimpleNamespace(RemoteError=RemoteError, Cancelled=Cancelled),
                              "apk_replacement": SimpleNamespace(replace_step=Mock()),
                              "apks": SimpleNamespace(ApkLibrary=Mock())}):
    ctl = load("controller")
ctl.DEVICE_SOURCE = "stub"
patcher = load("patch")
device = load("device")


class Jobs(unittest.TestCase):
    def setUp(self):
        self.target = "/tmp/xenoid-fleet-apk.0123456789/package.apk"
        self.ssh, self.log, self.jobs = Mock(), Mock(), Mock()
        self.prev = {"apk_id": 1, "sha256": "a" * 64}
        self.old = {"sha256": self.prev["sha256"], "size": 20}
        self.new = {"sha256": "b" * 64, "size": 25}
        self.identity = {"instance_id": "uuid", "container_id": "b" * 64, "resource_tag": "tag"}
        self.storage = self.jobs.storage
        self.storage.get_apk.return_value = dict(self.prev, blob="local")
        self.storage.installed_apk_binding.return_value = self.prev
        self.proof = {"ok": True, "previous_package": "org.example.approved", "user": 0}
        self.prepare = self.replace("replace_step", return_value=self.proof)
        self.idle = self.replace("idle", return_value=True)
        self.names = self.replace("manifest_name", return_value="org.example.approved")
        self.remote = self.replace("verify_or_install", return_value="installed")

    def replace(self, name, **kwargs):
        p = patch.object(ctl, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def install(self):
        return ctl.install(self.jobs, self.ssh, 41, 5, self.identity, self.prev, self.old,
                           self.new, {"source": "file.apk"}, self.target, self.log)

    def test_normal_path_preserves_retirement_proof(self):
        self.assertEqual(self.install(), (self.proof, False))
        self.jobs._fleet.assert_called_once()
        self.remote.assert_not_called()
        self.names.assert_not_called()

    def test_known_missing_old_apk_uses_file_before_rootd(self):
        self.proof["previous_package"] = None
        self.assertEqual(self.install(), (self.proof, True))
        req = self.remote.call_args.args[1]
        self.assertEqual((req["mode"], req["target"], req["binding"]),
                         ("fresh", self.target, self.identity))
        self.jobs._fleet.assert_not_called()

    def test_only_exact_regeneration_failure_eligible(self):
        self.prepare.side_effect = RemoteError(ctl.PENDING)
        self.assertEqual(self.install(), (None, True))
        self.assertEqual(self.remote.call_args.args[1]["mode"], "pending")
        self.jobs._fleet.assert_not_called()
        for other in (Cancelled(ctl.PENDING), RemoteError("ownership changed"),
                      RemoteError(ctl.PENDING + "_unexpected")):
            self.prepare.side_effect = other
            with self.assertRaises(type(other)):
                self.install()
        self.remote.assert_called_once()

    def test_binding_or_live_worker_blocks_write(self):
        self.prepare.side_effect = RemoteError(ctl.PENDING)
        self.idle.return_value = False
        with self.assertRaisesRegex(RemoteError, "idle"):
            self.install()
        self.idle.return_value = True
        self.storage.installed_apk_binding.side_effect = [self.prev, None]
        with self.assertRaisesRegex(RemoteError, "binding"):
            self.install()
        self.remote.assert_not_called()

    def test_cancel_or_changed_binding_after_check_never_acknowledges(self):
        self.prepare.side_effect = RemoteError(ctl.PENDING)
        self.storage.installed_apk_binding.side_effect = [self.prev, self.prev, None]
        with self.assertRaisesRegex(RemoteError, "binding"):
            self.install()
        self.remote.assert_called_once()
        self.storage.bind_installed_apk.assert_not_called()

    def test_timeout_must_be_structured_and_bound_to_this_upload(self):
        def fail(connection, *_args, **_kw):
            connection.root()
            raise RemoteError("status 1")
        self.jobs._fleet.side_effect = fail
        timeout = {"source": self.target, "ok": False, "errorCode": "rootd_command_timeout",
                   "error": "rootd_command_timeout"}
        for output in (b"rootd_command_timeout", b"[]", json.dumps(dict(timeout, ok=True)),
                       json.dumps(dict(timeout, source="other")), json.dumps(dict(timeout, error="error"))):
            self.ssh.root.return_value = SimpleNamespace(code=1, stdout=output)
            with self.assertRaisesRegex(RemoteError, "status 1"):
                self.install()
        self.remote.assert_not_called()
        self.ssh.root.return_value = SimpleNamespace(code=1, stdout=json.dumps(timeout).encode())
        self.install()
        self.assertEqual(self.remote.call_args.args[1]["mode"], "timeout")


class Evidence(unittest.TestCase):
    def test_verify_rejects_bad_response(self):
        request = dict(device_id=5, package="org.example.app", sha256="a" * 64, binding={"x": 1})
        response = dict(request, ok=True, result="already_installed")
        ssh = Mock()
        for value in (None, dict(response, device_id=1), dict(response, binding={}),
                      dict(response, ok=False), dict(response, sha256="b" * 64), dict(response, result="ok")):
            ssh.root.return_value = SimpleNamespace(code=0, stdout=json.dumps(value))
            with self.assertRaises(RemoteError):
                ctl.verify_or_install(ssh, request)
        ssh.root.return_value = SimpleNamespace(code=0, stdout=json.dumps(response))
        self.assertEqual(ctl.verify_or_install(ssh, request), "already_installed")

    def test_sha_and_package_metadata(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ctl.subprocess, "run") as run:
            source = Path(folder) / "name.apk"
            source.write_bytes(b"test")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            with self.assertRaises(RemoteError):
                ctl.manifest_name(source, "b" * 64)
            run.assert_not_called()
            for data in (b"", b"package: name='a;b' versionCode='1'"):
                run.return_value.stdout = data
                with self.assertRaises(RemoteError):
                    ctl.manifest_name(source, digest)
            run.return_value.stdout = b"package: name='org.example.app' versionCode='1'"
            self.assertEqual(ctl.manifest_name(source, digest), "org.example.app")

    def test_scope_and_module_pin(self):
        name = "panel_apk_recovery_" + "b" * 64
        base = patcher.IMPORT + patcher.CALL
        with self.assertRaises(RuntimeError):
            patcher.patch_jobs(base, name)
        with patch.object(patcher, "BASELINE", hashlib.sha256(base).hexdigest()):
            with self.assertRaises(RuntimeError):
                patcher.patch_jobs(base, "unknown")
            result = patcher.patch_jobs(base, name)
            self.assertIn(name.encode(), result)
            self.assertIn(patcher.HOOK, result)

    def test_pending_upgrade_requires_verified_original(self):
        guest = Mock()
        guest.packages.return_value = {"org.example.app": "/base.apk"}
        request = dict(mode="pending", package="org.example.app", old_package="org.example.app",
                       sha256="b" * 64, old_sha256="a" * 64)
        guest.active.return_value = False
        guest.hash.return_value = "c" * 64
        with self.assertRaisesRegex(RuntimeError, "other_package_version"):
            device.recover(guest, request)
        guest.install.assert_not_called()
        guest.hash.side_effect = ["a" * 64, "a" * 64, "b" * 64]
        self.assertEqual(device.recover(guest, request), "installed")
        guest.install.assert_called_once()


class Transport(unittest.TestCase):
    def setUp(self):
        self.target = "org.example.qa"
        self.sha = "a" * 64
        self.temp = "/data/local/tmp/xenoid-recovery.ABCde12345"
        self.guest = object.__new__(device.Guest)
        self.guest.req = dict(package=self.target, old_package=self.target, mode="fresh",
                              sha256=self.sha, size=1, old_sha256="b" * 64)
        self.guest.cid = "c" * 64
        self.guest.guard = Mock()

    def test_guest_requires_complete_android_listing(self):
        for listing in ("", "garbage", "package:/data/app/x/base.apk=org.example.qa",
                        "package:/framework.apk=android\npackage:/framework.apk=android"):
            self.guest.android = Mock(side_effect=["1", "0", "Users:\n UserInfo{0:Owner:c13} running",
                                                  listing])
            with self.assertRaises(RuntimeError):
                self.guest.packages()
        self.guest.android = Mock(side_effect=["1", "0", "Users:\n UserInfo{0:Owner:c13} running",
                                              "package:/framework.apk=android"])
        self.assertEqual(self.guest.packages(), {"android": "/framework.apk"})

    def test_live_session_detection_and_unknown_state(self):
        self.guest.android = Mock(side_effect=["Active install sessions:\nFinalized install sessions:",
                                              "Active install sessions:\n  Active Session 4:\nFinalized install sessions:",
                                              "unavailable"])
        self.assertFalse(self.guest.active())
        self.assertTrue(self.guest.active())
        with self.assertRaises(RuntimeError):
            self.guest.active()

    def test_destroyed_sessions_do_not_mask_concurrent_install(self):
        old = "Active Session 123:\n isStaged=false mDestroyed=true params.isStaged=false\n"
        new = "Active Session 456:\n isStaged=false mDestroyed=false\n"
        for text, busy in ((old, False), (new, True), (old + new, True),
                           (old.replace("isStaged=false", "isStaged=true"), True)):
            self.guest.android = Mock(return_value="Active install sessions:\n" + text
                                      + "Finalized install sessions:\n")
            self.assertEqual(self.guest.active(), busy)

    def stage(self, mode, old_installed, digest, failure=None):
        self.guest.req["mode"] = mode
        self.guest.packages = Mock(return_value={self.target: "/base.apk"} if old_installed else {})
        self.guest.hash = Mock(side_effect=[digest, "b" * 64])
        self.guest.active = Mock(return_value=False)
        self.calls = []

        def android(*command, **kwargs):
            self.calls.append(command)
            if command[0] == "mktemp":
                return self.temp
            if command[0] == "pm":
                if failure:
                    raise failure
                return "Success"

        self.guest.android = android
        with tempfile.TemporaryDirectory() as folder, patch.object(device, "STAGE") as stage, \
                patch.object(device.subprocess, "Popen") as process:
            stage.fullmatch.return_value = True
            path = Path(folder) / "copy.apk"
            path.write_bytes(b"x")
            self.guest.req["target"] = str(path)
            process.return_value.__enter__.return_value.wait.return_value = 0
            self.guest.install()

    def test_scoped_temp_and_fresh_install(self):
        self.stage("fresh", False, self.sha)
        self.assertEqual(self.calls[1], ("pm", "install", "-R", "-i", "com.android.vending", "--user", "0", self.temp))
        self.assertEqual(self.calls[-1], ("rm", "-f", self.temp))
        self.stage("pending", True, self.sha)
        self.assertEqual(self.calls[1], ("pm", "install", "-r", "-i", "com.android.vending", "--user", "0", self.temp))

    def test_no_replace_after_unexpected_package_or_bad_transfer(self):
        for installed, digest in [(True, self.sha), (False, "c" * 64)]:
            with self.assertRaises(RuntimeError):
                self.stage("fresh", installed, digest)
            self.assertEqual([cmd[0] for cmd in self.calls], ["mktemp", "rm"])

    def test_timeout_removes_only_the_unique_staging_file(self):
        with self.assertRaises(TimeoutError):
            self.stage("fresh", False, self.sha, failure=device.subprocess.TimeoutExpired("pm", 120))
        self.assertEqual(self.calls[-1], ("rm", "-f", self.temp))
        self.assertEqual(len([s for s in self.calls if s[0] == "pm"]), 1)


if __name__ == "__main__":
    unittest.main()
