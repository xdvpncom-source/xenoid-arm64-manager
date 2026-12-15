"""Isolated installer checks. No system manager or device is contacted."""
import fcntl
import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


MODULE = Path(__file__).resolve().parents[1] / "addons/boot-health/install.py"
spec = importlib.util.spec_from_file_location("test_boot_installer", MODULE)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class InstallerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "source"
        self.units = self.root / "etc/systemd/system"
        self.home = self.root / "opt" / installer.NAME
        self.worker = self.units / installer.SERVICE
        self.timer = self.units / installer.TIMER
        self.link = self.units / "timers.target.wants" / installer.TIMER
        self.script = self.home / "boot_health.py"
        self.backup = self.root / "var/lib/xenoid-boot-health/previous"
        for folder in (self.source, self.home.parent, self.units, self.backup.parent):
            folder.mkdir(mode=0o755, parents=True)
        self.backup.parent.chmod(0o700)
        self.backup.write_bytes(b"keep")
        self.code = b"raise AssertionError('installer must not execute worker')\n"
        (self.source / self.script.name).write_bytes(self.code)
        (self.source / "boot_health.sha256").write_text(hashlib.sha256(self.code).hexdigest() + "\n")
        self.running, self.working, self.loaded = False, False, False
        self.foreign, self.trigger, self.fail = False, False, ""
        self.failed = set()
        self.calls = []
        for p in (patch.object(installer, "SOURCE", self.source),
                  patch.object(subprocess, "Popen", side_effect=AssertionError("real command")),
                  patch.object(subprocess, "run", self.systemd)):
            p.start()
            self.addCleanup(p.stop)

    def systemd(self, args, **kwargs):
        self.assertEqual(args[:2], ["/usr/bin/systemctl", "--no-pager"])
        op = args[2]
        if op == "show":
            is_timer = args[3] == installer.TIMER
            active = self.running if is_timer else self.working
            props = {
                "ActiveState": "failed" if args[3] in self.failed else "active" if active else "inactive",
                "LoadState": "loaded" if self.loaded else "not-found",
                "FragmentPath": str(self.units / args[3]) if self.loaded else "",
                "UnitFileState": ("enabled" if is_timer else "static") if self.loaded else "",
                "DropInPaths": "/run/override.conf" if self.foreign else "",
                "NeedDaemonReload": "no",
            }
            return subprocess.CompletedProcess(args, 0, "\n".join(f"{k}={v}" for k, v in props.items()))
        self.calls.append(args[2:])
        if self.fail == op:
            self.fail = ""
            return subprocess.CompletedProcess(args, 1, "")
        if op == "daemon-reload":
            self.loaded = self.timer.is_file() and self.worker.is_file()
        elif op == "reset-failed":
            self.assertEqual(len(args), 4)
            self.assertFalse(self.working or self.running)
            self.assertTrue(self.worker.exists() and self.timer.exists())
            self.failed.remove(args[3])
        else:
            self.assertIn(op, ("stop", "start"))
            self.assertEqual(args[3:], [installer.TIMER])
            if op == "stop" and self.trigger:
                self.working = True
            self.running = op == "start"
        return subprocess.CompletedProcess(args, 0, "")

    def call(self, action):
        return installer.apply(action, self.root)

    def test_roundtrip(self):
        self.assertFalse(self.call("check")["installed"])
        self.assertFalse(self.home.exists())
        self.assertEqual(self.calls, [])
        self.assertTrue(self.call("install")["changed"])
        self.assertTrue(self.call("status")["installed"])
        self.assertFalse(self.call("install")["changed"])
        self.assertEqual(self.calls, [["daemon-reload"], ["start", installer.TIMER]])
        self.assertEqual(self.script.read_bytes(), self.code)
        self.assertEqual(self.link.resolve(), self.timer)
        self.assertIn("OnActiveSec=3min", self.timer.read_text())
        self.assertIn("OnUnitInactiveSec=3min", self.timer.read_text())
        self.assertIn("boot_health.py --watch", self.worker.read_text())
        self.assertTrue(self.call("rollback")["changed"])
        self.assertFalse(self.call("rollback")["changed"])
        self.assertFalse(any(os.path.lexists(p) for p in (self.home, self.worker, self.timer, self.link)))
        self.assertEqual(self.backup.read_bytes(), b"keep")

    def test_reject_modified_source(self):
        (self.source / self.script.name).write_bytes(b"pass")
        for op in ("check", "install", "status", "rollback"):
            with self.assertRaisesRegex(RuntimeError, "source_digest"):
                self.call(op)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.home.exists())

    def test_refuse_foreign_file_or_override(self):
        self.timer.symlink_to(self.backup)
        with self.assertRaisesRegex(RuntimeError, "unmanaged"):
            self.call("install")
        self.timer.unlink()
        self.foreign = True
        with self.assertRaisesRegex(RuntimeError, "unexpected_unit"):
            self.call("install")
        self.assertEqual(self.calls, [])
        self.assertFalse(self.home.exists())
        self.assertEqual(self.backup.read_bytes(), b"keep")

    def test_refuse_installed_drift(self):
        self.call("install")
        self.calls.clear()
        self.script.write_bytes(b"different")
        for op in ("install", "rollback", "check", "status"):
            with self.assertRaisesRegex(RuntimeError, "modified"):
                self.call(op)
        self.assertEqual(self.calls, [])
        self.assertTrue(self.running)

    def test_version_change_and_return_use_matching_installers(self):
        current = MODULE.parent
        self.assertTrue(self.call("install")["changed"])
        with patch.object(installer, "SOURCE", current):
            for action in ("install", "status", "rollback"):
                with self.assertRaisesRegex(RuntimeError, "modified"):
                    self.call(action)
        self.assertTrue(self.call("rollback")["changed"])
        with patch.object(installer, "SOURCE", current):
            self.assertFalse(self.call("check")["installed"])
            self.assertTrue(self.call("install")["changed"])
            self.assertEqual(self.call("status")["timer"], "active")
            self.assertEqual(self.script.read_bytes(), (current / self.script.name).read_bytes())
            self.assertTrue(self.call("rollback")["changed"])
        self.assertTrue(self.call("install")["changed"])
        self.assertEqual(self.script.read_bytes(), self.code)
        self.assertEqual(self.backup.read_bytes(), b"keep")

    def preserved_files(self):
        return {path: (path.lstat().st_ino, path.lstat().st_ctime_ns,
                       os.readlink(path) if path.is_symlink() else path.read_bytes())
                for path in (self.worker, self.timer, self.link, self.backup)}

    def prepare_upgrade(self):
        self.assertTrue(self.call("install")["changed"])
        self.before_upgrade = self.preserved_files()
        self.new_code = (MODULE.parent / self.script.name).read_bytes()
        self.assertNotEqual(self.code, self.new_code)
        old_digest = hashlib.sha256(self.code).hexdigest()
        self.saved_program = self.home.with_suffix(".history") / old_digest
        patcher = patch.multiple(installer, SOURCE=MODULE.parent, PREVIOUS_SHAS={old_digest})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.calls.clear()

    def test_upgrade_preserves_prior_version_units_and_state_then_restores(self):
        self.prepare_upgrade()
        self.assertTrue(self.call("upgrade")["changed"])
        self.assertEqual(self.script.read_bytes(), self.new_code)
        self.assertEqual(self.preserved_files(), self.before_upgrade)
        self.assertTrue(self.running)
        # A restore must not rely on the original checkout still being available.
        (self.source / self.script.name).write_bytes(b"no longer the old source")
        self.assertEqual(self.saved_program.read_bytes(), self.code)
        self.assertEqual(self.saved_program.parent.stat().st_mode & 0o777, 0o700)
        installed = self.script.stat()
        self.calls.clear()
        self.assertFalse(self.call("upgrade")["changed"])
        self.assertEqual(self.calls, [])
        self.assertTrue(os.path.samestat(installed, self.script.stat()))
        self.assertTrue(self.call("restore")["changed"])
        self.assertEqual(self.script.read_bytes(), self.code)
        self.assertEqual(self.saved_program.read_bytes(), self.code)
        self.assertEqual((self.saved_program.parent / hashlib.sha256(self.new_code).hexdigest()).read_bytes(),
                         self.new_code)
        self.assertEqual(self.preserved_files(), self.before_upgrade)
        self.assertTrue(self.running)

    def test_upgrade_and_restore_refuse_unknown_installed_bytes(self):
        self.prepare_upgrade()
        self.script.write_bytes(b"unrecognized revision")
        for action in ("upgrade", "restore"):
            with self.subTest(action=action), self.assertRaisesRegex(RuntimeError, "modified"):
                self.call(action)
            self.assertEqual(self.script.read_bytes(), b"unrecognized revision")
            self.assertEqual(self.preserved_files(), self.before_upgrade)
            self.assertTrue(self.running)
            self.assertEqual(self.calls, [])

    def test_restore_refuses_tampered_history_before_stopping_timer(self):
        self.prepare_upgrade()
        self.assertTrue(self.call("upgrade")["changed"])
        self.calls.clear()
        self.saved_program.write_bytes(b"stale archive")
        with self.assertRaisesRegex(RuntimeError, "saved_version_changed"):
            self.call("restore")
        self.assertEqual(self.calls, [])
        self.assertTrue(self.running)
        self.assertEqual(self.script.read_bytes(), self.new_code)
        self.assertEqual(self.saved_program.read_bytes(), b"stale archive")
        self.assertEqual(self.preserved_files(), self.before_upgrade)

    def test_upgrade_refuses_worker_that_starts_while_timer_stops(self):
        self.prepare_upgrade()
        self.trigger = True
        with self.assertRaisesRegex(RuntimeError, "busy"):
            self.call("upgrade")
        self.assertTrue(self.working and self.running)
        self.assertEqual(self.script.read_bytes(), self.code)
        self.assertEqual(self.preserved_files(), self.before_upgrade)

    def test_upgrade_and_restore_refuse_busy_worker(self):
        self.prepare_upgrade()
        for action, expected in (("upgrade", self.code), ("restore", self.new_code)):
            self.working = True
            self.calls.clear()
            with self.subTest(action=action), self.assertRaisesRegex(RuntimeError, "busy"):
                self.call(action)
            self.assertEqual(self.calls, [])
            self.assertTrue(self.running)
            self.assertEqual(self.script.read_bytes(), expected)
            self.assertEqual(self.preserved_files(), self.before_upgrade)
            self.working = False
            if action == "upgrade":
                self.assertTrue(self.call(action)["changed"])

    def test_upgrade_failed_timer_start_returns_to_running_previous_version(self):
        self.prepare_upgrade()
        self.fail = "start"
        with self.assertRaisesRegex(RuntimeError, "systemctl"):
            self.call("upgrade")
        self.assertEqual(self.fail, "")
        self.assertEqual(self.script.read_bytes(), self.code)
        self.assertEqual(self.preserved_files(), self.before_upgrade)
        self.assertTrue(self.running)

    def test_refuse_busy_or_racing_worker(self):
        self.call("install")
        self.working = True
        self.calls.clear()
        with self.assertRaisesRegex(RuntimeError, "busy"):
            self.call("rollback")
        self.assertEqual(self.calls, [])
        self.working = False
        self.trigger = True
        with self.assertRaisesRegex(RuntimeError, "busy"):
            self.call("rollback")
        self.assertTrue(self.working and self.running)
        self.assertTrue(self.call("status")["installed"])

    def test_install_failure_reverts(self):
        for op in ("daemon-reload", "start"):
            self.fail = op
            with self.assertRaisesRegex(RuntimeError, "systemctl"):
                self.call("install")
            self.assertFalse(self.call("status")["installed"])
            self.assertFalse(self.running)
            self.assertEqual(self.backup.read_bytes(), b"keep")

    def test_manual_repair_uses_same_lock(self):
        self.call("install")
        self.calls.clear()
        lock = self.backup.parent / "sweep.lock"
        with lock.open("xb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            with self.assertRaisesRegex(RuntimeError, "worker_busy"):
                self.call("rollback")
            self.assertEqual(self.calls, [])
        self.assertTrue(self.call("rollback")["changed"])
        self.assertTrue(lock.is_file())

    def test_rollback_before_first_timer_tick(self):
        self.backup.unlink()
        self.backup.parent.rmdir()
        self.call("install")
        lock = self.backup.parent / "sweep.lock"
        self.assertFalse(lock.exists())
        original = installer.ctl

        def verify_exclusion(*args):
            if args[0] in ("stop", "daemon-reload"):
                with lock.open("r+b") as concurrent:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(concurrent, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return original(*args)

        with patch.object(installer, "ctl", verify_exclusion):
            self.assertTrue(self.call("rollback")["changed"])
        self.assertEqual(lock.stat().st_mode & 0o777, 0o600)
        self.assertEqual(lock.parent.stat().st_mode & 0o777, 0o700)
        with lock.open("r+b") as next_run:
            fcntl.flock(next_run, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_reset_only_owned_failed_units(self):
        self.call("install")
        self.calls.clear()
        self.failed = {installer.SERVICE, "unrelated.service"}
        self.assertTrue(self.call("rollback")["changed"])
        self.assertEqual(self.calls, [["stop", installer.TIMER], ["reset-failed", installer.SERVICE],
                                     ["daemon-reload"]])
        self.assertEqual(self.failed, {"unrelated.service"})
        self.call("install")
        self.running = False
        self.calls.clear()
        self.failed.add(installer.TIMER)
        self.assertTrue(self.call("rollback")["changed"])
        self.assertEqual(self.calls, [["reset-failed", installer.TIMER], ["daemon-reload"]])

    def test_failed_foreign_worker_never_reset(self):
        self.call("install")
        self.foreign = True
        self.failed.add(installer.SERVICE)
        self.calls.clear()
        with self.assertRaisesRegex(RuntimeError, "unexpected_unit"):
            self.call("rollback")
        self.assertEqual(self.calls, [])

    def test_rollback_reload_failure_reverts(self):
        self.call("install")
        self.fail = "daemon-reload"
        with self.assertRaisesRegex(RuntimeError, "systemctl"):
            self.call("rollback")
        self.assertTrue(self.call("status")["installed"])
        self.assertTrue(self.running)


if __name__ == "__main__":
    unittest.main()
