"""Offline checks for process ownership and admission to the stock reader."""
import errno
from pathlib import Path
import sys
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
