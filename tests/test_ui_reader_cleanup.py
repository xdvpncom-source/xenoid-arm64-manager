"""Offline checks for process ownership and admission to the stock reader."""
import errno
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qa"))
import qa_ui_reader as ui


class ReaderTests(unittest.TestCase):
    def setUp(self):
        r = self.reader = ui.PersistentUiReader(Mock(), "a" * 64, None, None,
                                                threading.Event(), defer_start=True)
        r.pidns = "pid:[100]"
        r.guest_uid = 2000
        r.private_identity = (1, 2, 102000)
        r._verify = Mock()
        self.identity = dict(pid=4, uid=2000, starttime=555)
        self.helper = dict(pid=99, pidns=r.pidns, nspid=4, uid=102000, starttime=555,
                           state="S", cmdline=[ui.MAIN_CLASS.encode(), r.private.encode()])
        signals = patch.object(ui.os, "kill", side_effect=AssertionError("unexpected signal"))
        signals.start()
        self.addCleanup(signals.stop)

    def test_namespace_only_excludes_foreign_candidates_full_record_still_required(self):
        r = self.reader
        paths = [Path("/proc") / str(pid) for pid in range(1, 101)]
        # 98 changes namespace during observation. 100 has a different start time.
        recs = {98: dict(self.helper, pid=98, pidns="pid:[200]"), 99: self.helper,
                100: dict(self.helper, pid=100, starttime=666)}
        links = ["pid:[200]"] * 97 + [r.pidns] * 3
        with patch.object(ui.Path, "iterdir", return_value=iter(paths)), \
                patch.object(ui.os, "readlink", side_effect=links), \
                patch.object(ui, "proc_record", side_effect=recs.__getitem__) as read:
            self.assertEqual(r._helper(self.identity, required=True), self.helper)
            self.assertEqual(read.call_args_list, [call(98), call(99), call(100)])

    def test_inconclusive_prefilter_does_not_hide_an_owned_process(self):
        with patch.object(ui.Path, "iterdir", return_value=iter([Path("/proc/99")])), \
                patch.object(ui.os, "readlink", side_effect=PermissionError), \
                patch.object(ui, "proc_record", return_value=self.helper):
            self.assertEqual(self.reader._helper(self.identity, required=True), self.helper)

    def test_unreadable_known_pid_keeps_cleanup_pending_until_verified_gone(self):
        r = self.reader
        r.directory = MagicMock()
        r.directory.__truediv__.return_value.exists.return_value = False
        r.directory.iterdir.return_value = []
        r.directory.with_name.return_value.exists.return_value = False
        r._private_ok = Mock(return_value=True)
        r._mark_cancelled = Mock()
        r.host_helper = self.helper["pid"]
        r.cleanup_targets[r.host_helper] = dict(self.helper, kind="helper")
        with patch.object(ui, "proc_record", side_effect=PermissionError):
            with self.assertRaisesRegex(ui.UiReaderError, "cleanup_unconfirmed"):
                r.close(force=True)
            self.assertIsNotNone(r.private_identity)
            r.directory.rename.assert_not_called()
        with patch.object(ui, "proc_record", side_effect=FileNotFoundError):
            r.close(force=True)
            self.assertIsNone(r.private_identity)

    def test_transient_cleanup_resamples_the_full_identity_once(self):
        r = self.reader
        compiler = dict(self.helper, kind="compiler", cmdline=[b"dex2oat"])
        busy = OSError(errno.EAGAIN, "busy")
        for after in (busy, ValueError(), dict(compiler, uid=2)):
            with self.subTest(after=after), patch.object(ui, "proc_record", side_effect=[busy, after]) as read:
                with self.assertRaises(ui.UiReaderError):
                    r._live_cleanup_target(compiler)
                self.assertEqual(read.call_count, 2)
        with patch.object(ui, "proc_record", side_effect=[busy, compiler]) as read:
            self.assertEqual(r._live_cleanup_target(compiler), compiler)
            self.assertEqual(read.call_count, 2)
        r.host_helper = self.helper["pid"]
        with patch.object(ui, "proc_record", side_effect=busy) as read:
            with self.assertRaisesRegex(ui.UiReaderError, "process_unverified"):
                r._helper(self.identity, required=True)
            read.assert_called_once_with(r.host_helper)

    def owned_directory(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        r = self.reader
        r.directory = Path(temporary.name) / "reader"
        r.directory.mkdir(mode=0o700)
        info = r.directory.lstat()
        r.private_identity = info.st_dev, info.st_ino, info.st_uid
        r._helper = Mock(return_value=None)
        for name in ("server.jar", "process.tmp", "ui--123456789012345.xml", "cancelled"):
            (r.directory / name).touch()
        return r.directory

    def test_temporary_entry_removed_while_listing_rechecks_entire_directory(self):
        r = self.reader
        directory = self.owned_directory()
        target = directory / "ui--123456789012345.xml"
        original = Path.lstat
        def race(path):
            if path == target:
                target.unlink()
            return original(path)
        with patch.object(Path, "lstat", race), patch.object(ui.time, "sleep") as sleep:
            r.close(force=True)
        self.assertEqual(r._verify.call_args_list, [call(cleanup=True)] * 2)
        sleep.assert_called_once()
        self.assertFalse(directory.exists())
        self.assertIsNone(r.private_identity)

    def test_interrupted_unlink_keeps_same_retired_inode_and_never_touches_replacement(self):
        r = self.reader
        directory = self.owned_directory()
        original = Path.unlink
        retired = []
        def interrupt(path):
            if not retired:
                retired.append(path.parent)
                directory.mkdir(mode=0o700)
                (directory / "owner").write_text("different")
                raise OSError(errno.EIO, "temporary")
            return original(path)
        with patch.object(Path, "unlink", interrupt), patch.object(ui.time, "sleep"):
            r.close()
        self.assertEqual(r.directory, retired[0])
        self.assertFalse(retired[0].exists())
        self.assertEqual((directory / "owner").read_text(), "different")
        self.assertEqual(r._verify.call_count, 2)

    def test_late_unknown_entry_blocks_retirement_after_directory_race(self):
        r = self.reader
        self.owned_directory()
        original = Path.rmdir
        def race(path):
            (path / "unknown").write_text("keep")
            return original(path)
        with patch.object(Path, "rmdir", race), patch.object(ui.time, "sleep") as sleep:
            with self.assertRaisesRegex(ui.UiReaderError, "^ui_reader_cleanup_unconfirmed$") as caught:
                r.close()
        self.assertEqual(caught.exception.cleanup_reason, "ui_reader_unknown_cleanup_entry")
        self.assertEqual(caught.exception.cleanup_attempts, 2)
        self.assertEqual((r.directory / "unknown").read_text(), "keep")
        self.assertIsNotNone(r.private_identity)
        sleep.assert_called_once()

    def test_member_replaced_after_rename_is_never_unlinked_or_retried(self):
        r = self.reader
        directory = self.owned_directory()
        outside = directory.parent / "outside"
        outside.write_text("untouched")
        original = Path.rename
        def race(path, retired):
            original(path, retired)
            member = retired / "server.jar"
            member.unlink()
            member.symlink_to(outside)
        with patch.object(Path, "rename", race), patch.object(ui.time, "sleep") as sleep, \
                self.assertRaises(ui.UiReaderError) as caught:
            r.close()
        self.assertEqual(caught.exception.cleanup_reason, "ui_reader_cleanup_entry_changed")
        self.assertTrue((r.directory / "server.jar").is_symlink())
        self.assertEqual(outside.read_text(), "untouched")
        sleep.assert_not_called()

    def test_io_retry_requires_fresh_runtime_proof(self):
        r = self.reader
        directory = self.owned_directory()
        r._mark_cancelled = Mock(side_effect=OSError(errno.EAGAIN, "temporary"))
        r._verify.side_effect = [None, ui.UiReaderError("ui_reader_runtime_changed")]
        with patch.object(ui.time, "sleep") as sleep, self.assertRaises(ui.UiReaderError) as caught:
            r.close()
        self.assertEqual(caught.exception.cleanup_reason, "ui_reader_runtime_changed")
        self.assertEqual(caught.exception.cleanup_attempts, 2)
        self.assertEqual(r._verify.call_count, 2)
        r._mark_cancelled.assert_called_once()
        self.assertTrue(directory.exists())
        sleep.assert_called_once()

    def test_cleanup_diagnostic_does_not_export_paths_and_access_denied_is_fatal(self):
        r = self.reader
        directory = self.owned_directory()
        r._verify.side_effect = PermissionError(errno.EACCES, "sensitive", "/private/fake")
        with patch.object(ui.time, "sleep") as sleep, self.assertRaises(ui.UiReaderError) as caught:
            r.close()
        self.assertEqual(caught.exception.cleanup_reason, "EACCES")
        self.assertEqual(caught.exception.cleanup_attempts, 1)
        self.assertEqual(str(caught.exception), "ui_reader_cleanup_unconfirmed")
        self.assertTrue(directory.exists())
        sleep.assert_not_called()
        r._verify.assert_called_once_with(cleanup=True)

    def test_untyped_owner_check_failure_never_falls_through_to_second_sweep(self):
        r = self.reader
        directory = self.owned_directory()
        r._verify.side_effect = [RuntimeError("unconfirmed owner"), None]
        with self.assertRaises(ui.UiReaderError) as caught:
            r.close()
        self.assertEqual(caught.exception.cleanup_reason, "ui_reader_runtime_unverified")
        self.assertTrue(directory.exists())
        r._verify.assert_called_once_with(cleanup=True)

    def test_expired_retry_does_not_use_stale_binding_or_wait_on_container_lookup(self):
        r = self.reader
        directory = self.owned_directory()
        r._verify = ui.PersistentUiReader._verify.__get__(r)
        r.deadline = 1  # An earlier user request already expired.
        now = [100]
        def lookup(timeout):
            if now[0] == 100:
                self.assertEqual(timeout, 5)
                now[0] += .1
                raise OSError(errno.EAGAIN, "transient")
            self.assertLessEqual(timeout, ui._CLEANUP_RETRY_SECONDS)
            now[0] += 5
            raise TimeoutError("ui_reader_timeout")
        r.manager._owned_container_record.side_effect = lookup
        with patch.object(ui.time, "monotonic", side_effect=lambda: now[0]), \
                patch.object(ui.time, "sleep"), self.assertRaises(ui.UiReaderError) as caught:
            r.close()
        self.assertEqual(caught.exception.cleanup_reason, "cleanup_timeout")
        self.assertEqual(caught.exception.cleanup_attempts, 2)
        self.assertTrue(directory.exists())
        r._helper.assert_not_called()

    def test_transient_errors_have_finite_attempt_and_elapsed_limits(self):
        r = self.reader
        directory = self.owned_directory()
        r._verify.side_effect = OSError(errno.ESTALE, "temporary")
        with patch.object(ui.time, "sleep") as sleep, self.assertRaises(ui.UiReaderError) as caught:
            r.close()
        self.assertEqual(caught.exception.cleanup_reason, "ESTALE")
        self.assertEqual(caught.exception.cleanup_attempts, 3)
        self.assertEqual(sleep.call_count, 2)
        r._verify.reset_mock()
        now = [100]
        def oversleep(_):
            now[0] += 10
        with patch.object(ui.time, "monotonic", side_effect=lambda: now[0]), \
                patch.object(ui.time, "sleep", side_effect=oversleep), self.assertRaises(ui.UiReaderError):
            r.close()
        r._verify.assert_called_once_with(cleanup=True)
        self.assertTrue(directory.exists())
        self.assertIsNone(r._cleanup_deadline)

    def test_esrch_after_verification_requires_terminal_reobservation(self):
        r = self.reader
        expected = dict(self.helper, kind="helper")
        for result in (ProcessLookupError, dict(self.helper, state="Z"), dict(self.helper, starttime=777)):
            with self.subTest(result=result), patch.object(ui, "proc_record", side_effect=[result]) as read, \
                    patch.object(ui.os, "kill", side_effect=ProcessLookupError) as kill:
                r._signal_target(expected, signal.SIGSTOP)
                kill.assert_called_once_with(expected["pid"], signal.SIGSTOP)
                read.assert_called_once_with(expected["pid"])
        for result, exc in ((self.helper, ProcessLookupError), (PermissionError, ui.UiReaderError),
                            (dict(self.helper, uid=2), ui.UiReaderError)):
            with self.subTest(result=result), patch.object(ui, "proc_record", side_effect=[result]), \
                    patch.object(ui.os, "kill", side_effect=ProcessLookupError) as kill, self.assertRaises(exc):
                r._signal_target(expected, signal.SIGTERM)
            kill.assert_called_once()

    def test_empty_argv_during_exit_never_authorizes_a_signal(self):
        r = self.reader
        expected = dict(self.helper, kind="helper")
        empty = dict(self.helper, cmdline=[b""])
        with patch.object(ui.time, "sleep"), patch.object(ui, "proc_record", side_effect=[
                empty, empty, dict(empty, state="Z")]):
            self.assertIsNone(r._live_cleanup_target(expected))
        for result in (self.helper, dict(empty, uid=777), dict(self.helper, cmdline=[b"changed"])):
            with self.subTest(result=result), patch.object(ui.time, "sleep"), \
                    patch.object(ui, "proc_record", side_effect=[empty, result]), \
                    self.assertRaises(ui.UiReaderError):
                r._live_cleanup_target(expected)
        with patch.object(ui.time, "sleep"), patch.object(ui, "proc_record", return_value=empty) as read, \
                self.assertRaises(ui.UiReaderError):
            r._live_cleanup_target(expected)
        self.assertEqual(read.call_count, 4)

    def test_transport_timeout_keeps_guest_pending_until_submitter_exit(self):
        r = self.reader
        directory = self.owned_directory()
        with patch.object(ui.subprocess, "Popen"), patch.object(ui.threading, "Thread"), \
                patch.object(ui.PipeProcess, "_reply", return_value=(0, 0, b"READY\t4\t2000\t555")):
            pipe = r.pipe = ui.PipeProcess([], None, r.stopping, Mock())
        pipe.process.poll.return_value = None
        pipe.process.wait.side_effect = subprocess.TimeoutExpired("private", 1)
        with self.assertRaises(ui.UiReaderError) as caught:
            r.close(force=True)
        self.assertEqual(caught.exception.cleanup_reason, "transport_timeout")
        pipe.cleanup.assert_not_called()
        self.assertTrue(pipe.cleanup_pending)
        self.assertTrue(directory.exists())
        pipe.process.poll.return_value = 0
        r.close(force=True)
        pipe.cleanup.assert_called_once_with(pipe.identity)
        self.assertFalse(pipe.cleanup_pending)
        self.assertFalse(directory.exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux procfs")
    def test_linux_real_exit_during_signal_window(self):
        with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as child:
            expected = dict(ui.proc_record(child.pid), kind="compiler")
            child.communicate(b"done\n", timeout=5)
            with patch.object(ui.os, "kill", side_effect=ProcessLookupError):
                self.reader._signal_target(expected, signal.SIGTERM)

    def test_short_offer_never_writes_or_restarts_and_next_read_rechecks_identity(self):
        r = self.reader
        r.started = True
        r._helper = Mock()
        r.close = Mock()
        with patch.object(ui.subprocess, "Popen"), patch.object(ui.threading, "Thread"), \
                patch.object(ui.PipeProcess, "_reply", side_effect=[
                    (0, 0, b"READY\t4\t2000\t555"), (1, 0, b"<hierarchy/>")]), \
                patch.object(ui.time, "monotonic", return_value=104.9):
            r.pipe = ui.PipeProcess([], None, r.stopping, r._terminate,
                                    navigation_idle_seconds=ui.NAVIGATION_IDLE_SECONDS)
            for deadline in (105, 104.9, 104):
                with self.assertRaisesRegex(TimeoutError, "^ui_reader_timeout$"):
                    r.navigation(r.manager, 0, deadline)
            r.pipe.process.stdin.write.assert_not_called()
            self.assertEqual(r.pipe.sequence, 0)
            r.close.assert_not_called()
            self.assertEqual(r.read(r.manager, False, 120), "<hierarchy/>")
        self.assertEqual(r._verify.call_count, 5)
        self.assertEqual(r._helper.call_count, 5)
        self.assertEqual(r.pipe.sequence, 1)

    def test_short_offer_never_masks_identity_failure(self):
        r = self.reader
        r.started = True
        r.pipe = Mock(closed=False)
        r._verify.side_effect = ui.UiReaderError("ui_reader_runtime_changed")
        r.close = Mock()
        with patch.object(ui.time, "monotonic", return_value=104.9):
            with self.assertRaisesRegex(ui.UiReaderError, "runtime_changed"):
                r.navigation(r.manager, 0, 105)
        r.pipe.navigation.assert_not_called()
        r.close.assert_called_once_with(force=True)

    def test_consumed_late_frame_is_never_returned_and_next_request_is_independent(self):
        for status in (0, 1):
            with self.subTest(status=status):
                r = self.reader
                r.started = True
                r._helper, r._verify, r.close = Mock(), Mock(), Mock()
                now = [100.0]
                def replies(deadline, **kwargs):
                    if deadline is None:
                        return 0, 0, b"READY\t4\t2000\t555"
                    if now[0] == 100:
                        self.assertEqual(deadline, 105 + ui.NAVIGATION_DRAIN_SECONDS)
                        now[0] = 105.2
                        return 1, status, b'{"schema":"xenoid.nav-node-proof/v1"}'
                    self.assertEqual(deadline, 120)
                    return 2, 0, b"<hierarchy/>"
                with patch.object(ui.subprocess, "Popen"), patch.object(ui.threading, "Thread"), \
                        patch.object(ui.PipeProcess, "_reply", side_effect=replies), \
                        patch.object(ui.time, "monotonic", side_effect=lambda: now[0]):
                    r.pipe = ui.PipeProcess([], None, r.stopping, r._terminate,
                                            navigation_idle_seconds=ui.NAVIGATION_IDLE_SECONDS)
                    with self.assertRaisesRegex(TimeoutError, "^ui_reader_timeout$"):
                        r.navigation(r.manager, 0, 105)
                    r.close.assert_not_called()
                    self.assertEqual(r.read(r.manager, True, 120), "<hierarchy/>")
                    self.assertEqual(r._verify.call_count, 3)
                    self.assertEqual(r._helper.call_count, 3)
                    self.assertEqual(r.pipe.sequence, 2)

    def test_out_of_sequence_or_incomplete_late_frame_still_closes(self):
        for failure in (TimeoutError("ui_reader_timeout"), (2, 0, b"mismatched"), (1, 2, b"rejected")):
            with self.subTest(failure=failure), patch.object(ui.subprocess, "Popen"), \
                    patch.object(ui.threading, "Thread"), patch.object(ui.PipeProcess, "_reply", side_effect=[
                    (0, 0, b"READY\t4\t2000\t555"), failure]), patch.object(ui.time, "monotonic", return_value=100):
                pipe = ui.PipeProcess([], None, self.reader.stopping, Mock(),
                                      navigation_idle_seconds=ui.NAVIGATION_IDLE_SECONDS)
                with patch.object(pipe, "close") as close:
                    with self.assertRaises((ui.UiReaderError, TimeoutError)):
                        pipe.navigation(0, 105)
                    close.assert_called_once_with(force=True)
