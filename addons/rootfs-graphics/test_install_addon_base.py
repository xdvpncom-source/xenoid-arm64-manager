"""Local archive/transaction tests. No root, Docker, systemd or remote operations."""
from __future__ import annotations

import copy
from contextlib import contextmanager
import importlib.util
import io
import os
import json
from pathlib import Path
from types import SimpleNamespace
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(os.environ.get("XENOID_ADDON_TEST_ROOT", Path(__file__).resolve().parent)).resolve()
spec = importlib.util.spec_from_file_location("install_addon", ROOT / "install-addon.py")
addon = importlib.util.module_from_spec(spec)
spec.loader.exec_module(addon)


def write(path, value, mode=0o644):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_bytes(value)
    path.chmod(mode)


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def row(path, raw, mode=0o644):
    return {"path": path, "bytes": len(raw), "sha256": addon.sha(raw), "mode": f"0{mode:o}",
            "before_sha256": [None]}


def archive(root):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                info = tarfile.TarInfo(path.relative_to(root).as_posix())
                raw = path.read_bytes()
                info.size, info.mode = len(raw), path.stat().st_mode & 0o777
                tar.addfile(info, io.BytesIO(raw))
    return out.getvalue()


def fixture(root):
    package = root / "input"
    source, payload = package / "source", package / "payload"
    body = {"schema": "dev.xenoid.rootfs-graphics-patch/v1", "baseImageIds": [],
            "files": [row("vendor/lib64/test.so", b"graphics", 0o644)]}
    body["id"] = addon.sha(json_bytes(body))
    graphics = json_bytes(body)
    write(source / "nativebundle/source/data/graphics/rootfs-patch.json", graphics)
    write(payload / "manifest.json", graphics)
    write(payload / "payload/vendor/lib64/test.so", b"graphics")
    qa, memory, rollback = b"# pinned addon\n", b"# pinned host memory addon\n", b"# pinned rollback\n"
    qa_row, rollback_row = row("manager-qa/qa_graphics.py", qa), row("rollback-instance.py", rollback, 0o755)
    memory_row = row("manager-qa/qa_host_memory.py", memory)
    native = {"schema": "dev.xenoid.fleet.native-source-bundle/v1", "upstream_revision": addon.UPSTREAM,
              "files": [row("data/graphics/rootfs-patch.json", graphics)],
              "rootfs_graphics_addon": qa_row, "rootfs_graphics_host_memory_addon": memory_row,
              "rootfs_graphics_rollback": rollback_row}
    native_bytes = json_bytes(native)
    locations = (ROOT / "nativebundle/apply.py", ROOT / "source/nativebundle/apply.py",
                 ROOT / "source/nativebundle/apply.py")
    applier_path = next((path for path in locations if path.is_file()), None)
    assert applier_path is not None, "Place tests beside the addon source or its extracted source directory."
    applier = applier_path.read_bytes()
    assert addon.sha(applier) == addon.APPLIER
    installer = b"# Fake installer is never executed by these tests.\n"
    distribution = {"schema": "dev.xenoid.rootfs-graphics-source-distribution/v1",
                    "upstreamRevision": addon.UPSTREAM, "sourceBaseTree": "a" * 40,
                    "nativeManifestSha256": addon.sha(native_bytes), "nativeApplySha256": addon.APPLIER,
                    "installerSha256": addon.sha(installer), "graphicsPatchId": body["id"],
                    "addon": qa_row, "hostMemoryAddon": memory_row, "rollback": rollback_row}
    for path, raw, mode in (("nativebundle/apply.py", applier, 0o755),
                            ("nativebundle/manifest.json", native_bytes, 0o644),
                            ("install-source.py", installer, 0o755),
                            ("distribution.json", json_bytes(distribution), 0o644),
                            ("README.en.md", b"English\n", 0o644), ("README.fa.md", b"Persian\n", 0o644),
                            (qa_row["path"], qa, 0o644), (memory_row["path"], memory, 0o644),
                            (rollback_row["path"], rollback, 0o755)):
        write(source / path, raw, mode)
    source_raw, payload_raw = archive(source), archive(payload)
    source_path, payload_path = root / addon.SOURCE, root / addon.PAYLOAD
    write(source_path, source_raw)
    write(payload_path, payload_raw)
    metadata = {"schema": "dev.xenoid.graphics-publication-files/v1", "sourceBaseTree": "a" * 40,
                "nativeManifestSha256": addon.sha(native_bytes), "files": [
                    {"path": addon.SOURCE, "bytes": len(source_raw), "sha256": addon.sha(source_raw)},
                    {"path": addon.PAYLOAD, "bytes": len(payload_raw), "sha256": addon.sha(payload_raw)}]}
    metadata_path = root / "publication-files.json"
    write(metadata_path, json_bytes(metadata))
    return package, metadata, metadata_path, source_path, payload_path


class FakeHost:
    def __init__(self, *, fail=False):
        self.states = {addon.TIMERS[0]: "active", addon.TIMERS[1]: "active",
                       addon.SERVICES[0]: "activating", addon.SERVICES[1]: "deactivating",
                       "xenoid-panel-script@1.service": "active", "xenoid-panel-script@6.service": "inactive"}
        self.calls, self.installed, self.fail = [], False, fail

    def prerequisite(self):
        return None

    def installer(self, package, metadata, *, check):
        self.calls.append(("installer", check))
        if not check:
            if self.fail:
                raise addon.Error("graphics_addon_source_install_failed_retry_same_command")
            self.installed = True
        return {"ok": True, "runtimeCommandsExecuted": False, "changes": int(not self.installed),
                "addonChanges": int(not self.installed), "hostMemoryAddonChanges": int(not self.installed),
                "payloadChanges": int(not self.installed)}

    def units(self):
        return copy.deepcopy(self.states)

    def overlay_matches(self, package, metadata):
        return getattr(self, "overlay_registered", False)

    def register_overlay(self, package, metadata):
        self.overlay_registered = True
        return {"ok": True}

    @contextmanager
    def deployment_lock(self):
        yield

    @contextmanager
    def drain(self, units):
        yield {"completedWorkers": set()}

    def control(self, action, names):
        self.calls.append((action, tuple(names)))
        if action == "start" and any(name in addon.SERVICES for name in names):
            raise addon.Error("preexisting_oneshot_failed")
        for name in names:
            self.states[name] = "active" if action == "start" else "inactive"


class DrainHost(FakeHost):
    def __init__(self, mode):
        super().__init__()
        self.mode, self.elapsed, self.reads, self.held, self.released = mode, 0.0, 0, False, False

    @contextmanager
    def hold_worker_gates(self, names, deadline):
        self.held = True
        try:
            yield
        finally:
            self.held, self.released = False, True

    def worker_snapshot(self, name):
        if name.endswith("@6.service"):
            return {"active": False, "trusted": False, "pending": self.mode == "inactive-pending",
                    "runState": "failed", "runIdentity": None, "processIdentity": None,
                    "eventSequence": 1, "boundarySequence": 0}
        self.reads += 1
        waiting = self.mode in {"waiting", "old-boundary"} and self.reads > 2
        return {"active": True, "trusted": self.mode != "untrusted", "pending": self.mode == "pending",
                "runState": "waiting" if waiting else "running", "runIdentity": ("run", "config"),
                "processIdentity": (2 if self.mode == "changed" and self.reads > 1 else 1, 10),
                "eventSequence": 1, "boundarySequence": 2 if waiting and self.mode == "waiting" else 0}

    def advance(self, interval):
        self.elapsed += interval

    def drain(self, units):
        return addon.drain_readers(self, units, timeout=1, clock=lambda: self.elapsed, sleep=self.advance)

    def control(self, action, names):
        assert self.held, "gates must remain held through source installation and service restoration"
        return super().control(action, names)


def safety_cases():
    class Tests(unittest.TestCase):
        def test_embedded_overlay_registers_both_helpers_and_preserves_exact_pins(self):
            with tempfile.TemporaryDirectory() as directory:
                import os
                root = Path(directory); base = root / "panel-scripts"; base.mkdir()
                payloads = {name:("# approved " + name + "\n").encode() for name in addon.OVERLAY_NAMES}
                manifest = {"schema":"dev.xenoid.fleet.native-source-bundle/v1"}
                for name,key in addon.OVERLAY_NAMES.items():
                    raw = payloads[name]; write(base/name, raw)
                    manifest[key] = {"path":"manager-qa/"+name,"sha256":addon.sha(raw),"bytes":len(raw),
                                     "mode":"0644","before_sha256":["a"*64]}
                raw = json_bytes(manifest)
                addon.overlay_register(base, raw, payloads, owner=os.geteuid())
                chosen = addon.overlay_select(base, {name:value.decode() for name,value in payloads.items()}, owner=os.geteuid())
                self.assertEqual(set(chosen), set(payloads))

        def test_worker_cgroup_accepts_owned_template_slice_only(self):
            name = "xenoid-panel-script@1.service"
            self.assertTrue(addon.worker_cgroup_matches("/system.slice/" + name, name))
            self.assertTrue(addon.worker_cgroup_matches("/system.slice/system-xenoid.slice/" + name, name))
            self.assertFalse(addon.worker_cgroup_matches("/user.slice/" + name, name))
            self.assertFalse(addon.worker_cgroup_matches("/system.slice/../" + name, name))
            self.assertFalse(addon.worker_cgroup_matches("/system.slice/xenoid-panel-script@2.service", name))

        def test_missing_worker_database_does_not_hide_native_pending_transaction(self):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                upstream = root / "upstream"
                config = upstream / ".xenoid/instances/phone-1/config.json"
                write(config, json_bytes({"instance_id": "12345678-0000-4000-8000-000000000001"}))
                host = addon.Host(upstream, root / "qa_graphics.py")
                reply = SimpleNamespace(returncode=0, stdout="Type=simple\nActiveState=inactive\nSubState=dead\nMainPID=0\nControlPID=0\n")
                with patch.object(addon, "WORKER_STATE", root / "no-database"), \
                        patch.object(addon.subprocess, "run", return_value=reply), \
                        patch.object(addon.os.path, "lexists", side_effect=lambda path: str(path).endswith("device-regenerate-v3.json")):
                    state = host.worker_snapshot("xenoid-panel-script@1.service")
                self.assertFalse(state["active"])
                self.assertTrue(state["pending"])
                self.assertFalse((root / "no-database").exists())

        def test_current_iteration_drains_before_any_stop(self):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve(); package, metadata, *_ = fixture(root)
                host = DrainHost("waiting")
                result = addon.install(package, metadata, root / "state", host)
                self.assertTrue(result["ok"])
                self.assertGreater(host.reads, 2)
                self.assertTrue(host.released)
                self.assertIn(("stop", addon.TIMERS), host.calls)

        def test_running_or_pending_drain_timeout_never_stops_or_installs(self):
            for mode in ("running", "pending", "old-boundary"):
                with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory).resolve(); package, metadata, *_ = fixture(root)
                    host = DrainHost(mode)
                    with self.assertRaisesRegex(addon.Error, "workers_not_quiescent"):
                        addon.install(package, metadata, root / "state", host)
                    self.assertEqual(host.calls, [("installer", True)])
                    self.assertFalse((root / "state/active-install.json").exists())
                    self.assertTrue(host.released)

        def test_inactive_pending_or_changed_worker_is_refused_without_stop(self):
            for mode in ("inactive-pending", "changed", "untrusted"):
                with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory).resolve(); package, metadata, *_ = fixture(root)
                    host = DrainHost(mode)
                    with self.assertRaises(addon.Error):
                        addon.install(package, metadata, root / "state", host)
                    self.assertEqual(host.calls, [("installer", True)])
                    self.assertTrue(host.released)

        def test_inner_installer_targets_both_pinned_manager_files(self):
            host = addon.Host(Path('/opt/xenoid-fleet/upstream'), addon.GRAPHICS_ADDON)
            answer = {"ok": True, "runtimeCommandsExecuted": False, "addonSelected": True,
                      "hostMemoryAddonSelected": True, **{name: 0 for name in addon.CHANGE_FIELDS}}
            with patch.object(addon.subprocess, 'run', return_value=type('Result', (),
                              {'returncode': 0, 'stdout': json.dumps(answer)})()) as run:
                self.assertEqual(host.installer(Path('/package'), {'nativeManifestSha256': 'a'*64}, check=True), answer)
                command = run.call_args.args[0]
                self.assertEqual(command[command.index('--manager-addon-target')+1], str(addon.GRAPHICS_ADDON))
                self.assertEqual(command[command.index('--manager-host-memory-target')+1], str(addon.HOST_MEMORY_ADDON))
                self.assertIn('--check', command)
            del answer['hostMemoryAddonChanges']
            with patch.object(addon.subprocess, 'run', return_value=type('Result', (),
                              {'returncode': 0, 'stdout': json.dumps(answer)})()):
                with self.assertRaisesRegex(addon.Error, 'source_result_invalid'):
                    host.installer(Path('/package'), {'nativeManifestSha256': 'a'*64}, check=True)

        def test_host_memory_only_change_is_not_skipped(self):
            with tempfile.TemporaryDirectory() as directory:
                root=Path(directory).resolve();package, metadata, *_=fixture(root)
                host=FakeHost();original=host.installer
                def memory_only(package, metadata, *, check):
                    value=original(package, metadata, check=check)
                    value.update(changes=0, addonChanges=0, payloadChanges=0)
                    return value
                host.installer=memory_only
                result=addon.install(package, metadata, root/'state', host)
                self.assertTrue(result['ok']);self.assertNotIn('reused',result)
                self.assertIn(('stop',addon.TIMERS),host.calls)

        def test_preflight_failure_precedes_service_or_install_mutation(self):
            with tempfile.TemporaryDirectory() as directory:
                root=Path(directory).resolve();package, metadata, *_=fixture(root)
                host=FakeHost()
                def refused(package, metadata, *, check):
                    self.assertTrue(check)
                    raise addon.Error('graphics_addon_source_check_failed')
                host.installer=refused
                with self.assertRaisesRegex(addon.Error,'source_check_failed'):
                    addon.install(package, metadata, root/'state', host)
                self.assertEqual(host.calls,[])
                self.assertFalse((root/'state/active-install.json').exists())

        def test_changed_host_memory_package_rejected_before_services(self):
            with tempfile.TemporaryDirectory() as directory:
                root=Path(directory).resolve();package, metadata, *_=fixture(root)
                (package/'source/manager-qa/qa_host_memory.py').write_bytes(b'changed')
                host=FakeHost()
                with self.assertRaisesRegex(addon.Error,'package_file_mismatch'):
                    addon.install(package,metadata,root/'state',host)
                self.assertEqual(host.calls,[])

        def test_check_does_not_create_state_or_control_services(self):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                _, _, mp, sp, pp = fixture(root)
                state, host = root / "never-created", FakeHost()
                arguments = ["install-addon.py", "--release-metadata", str(mp),
                             "--release-metadata-sha256", addon.sha(mp.read_bytes()),
                             "--source-archive", str(sp), "--payload-archive", str(pp),
                             "--state-root", str(state), "--check"]
                with patch.object(addon.sys, "argv", arguments), patch.object(addon, "Host", return_value=host), \
                        patch.object(addon.sys, "stdout", io.StringIO()):
                    addon.main()
                self.assertFalse(state.exists())
                self.assertEqual(host.calls, [("installer", True)])

        def test_pin_and_complete_package(self):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                _, metadata, mp, sp, pp = fixture(root)
                result, compressed = addon.release_inputs(mp, addon.sha(mp.read_bytes()), sp, pp)
                stage = root / "stage"
                stage.mkdir()
                addon.extract(compressed[addon.SOURCE], stage / "source", maximum=32 * 1024 * 1024)
                addon.extract(compressed[addon.PAYLOAD], stage / "payload", maximum=192 * 1024 * 1024)
                self.assertEqual(addon.validate_package(stage, result)["nativeManifestSha256"], metadata["nativeManifestSha256"])
                sp.write_bytes(sp.read_bytes() + b"tamper")
                with self.assertRaisesRegex(addon.Error, "archive_pin_mismatch"):
                    addon.release_inputs(mp, addon.sha(mp.read_bytes()), sp, pp)

        def test_reject_escape_links_and_oversized_member(self):
            for name, kind, size in (("../escape", tarfile.REGTYPE, 1),
                                     ("link", tarfile.SYMTYPE, 0), ("large", tarfile.REGTYPE, 2)):
                with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                    raw = io.BytesIO()
                    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
                        member = tarfile.TarInfo(name)
                        member.type, member.mode, member.size = kind, 0o644, size
                        member.linkname = "/tmp/forbidden"
                        tar.addfile(member, io.BytesIO(b"xx"[:size]))
                    with self.assertRaises(addon.Error):
                        addon.extract(raw.getvalue(), Path(directory) / "target", maximum=1)
                    self.assertFalse((Path(directory) / "escape").exists())

        def test_services_repetition_and_device_state_untouched(self):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                package, metadata, *_ = fixture(root)
                state = root / "state"
                device = root / "unrelated-instance/graphics-patch-disabled.json"
                write(device, b"original-disabled-marker\n", 0o600)
                before = (device.stat().st_ino, device.read_bytes())
                host = FakeHost()
                self.assertTrue(addon.install(package, metadata, state, host)["ok"])
                self.assertEqual(host.calls[1], ("stop", addon.TIMERS))
                self.assertIn(addon.SERVICES[0], host.calls[2][1])
                self.assertEqual(host.states["xenoid-panel-script@6.service"], "inactive")
                self.assertEqual(host.states[addon.SERVICES[0]], "inactive")
                self.assertEqual(host.states[addon.SERVICES[1]], "inactive")
                self.assertFalse((state / "active-install.json").exists())
                count = len(host.calls)
                self.assertTrue(addon.install(package, metadata, state, host)["reused"])
                self.assertEqual(host.calls[count:], [("installer", True)])
                self.assertEqual(before, (device.stat().st_ino, device.read_bytes()))

        def test_interrupted_install_keeps_readers_stopped_and_retry_restores(self):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                package, metadata, *_ = fixture(root)
                state, host = root / "state", FakeHost(fail=True)
                with self.assertRaisesRegex(addon.Error, "source_install_failed"):
                    addon.install(package, metadata, state, host)
                self.assertTrue((state / "active-install.json").exists())
                self.assertTrue(all(status == "inactive" for status in host.states.values()))
                host.fail = False
                self.assertTrue(addon.install(package, metadata, state, host)["ok"])
                self.assertEqual(host.states["xenoid-panel-script@1.service"], "active")
                self.assertEqual(host.states[addon.SERVICES[0]], "inactive")
                self.assertEqual(host.states[addon.SERVICES[1]], "inactive")
                self.assertFalse((state / "active-install.json").exists())

        def test_legacy_recovery_does_not_restart_failing_oneshot(self):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                package, metadata, *_ = fixture(root)
                state, host = root / "state", FakeHost(fail=True)
                with self.assertRaises(addon.Error):
                    addon.install(package, metadata, state, host)
                progress = state / "active-install.json"
                record = json.loads(progress.read_bytes())
                record["restore"].append(addon.SERVICES[0])
                write(progress, json_bytes(record), 0o600)
                host.fail = False
                self.assertTrue(addon.install(package, metadata, state, host)["ok"])
                self.assertEqual(host.states[addon.SERVICES[0]], "inactive")
                self.assertEqual(host.states[addon.TIMERS[0]], "active")
                self.assertEqual(host.states["xenoid-panel-script@1.service"], "active")
                self.assertFalse(progress.exists())

        def test_corrupt_retained_package_is_refused_before_services(self):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                package, metadata, *_ = fixture(root)
                state, host = root / "state", FakeHost()
                result = addon.install(package, metadata, state, host)
                retained = Path(result["package"])
                (retained / "payload/payload/vendor/lib64/test.so").write_bytes(b"wrong")
                calls = len(host.calls)
                with self.assertRaises(addon.Error):
                    addon.install(package, metadata, state, host)
                self.assertEqual(len(host.calls), calls)

    return Tests


if __name__ == "__main__":
    unittest.main()
