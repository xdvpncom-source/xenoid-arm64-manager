"""One fresh, bounded userspace proof per warm reader verification."""
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'qa'))
import qa_ui_reader as ui

CID = 'a' * 64
BOOT = '01234567-89ab-cdef-0123-456789abcdef'
# RuntimeManager._userspace_runtime_epoch for CID, pid 123, start 456 and BOOT.
NATIVE = '564ba1b2abd939a092e830814f3852a626a954ffa38954d5bac08c20f9a288bc'


def stat(pid=123, start=456):
    return f'{pid} (system_server) S ' + ('0 ' * 18) + f'{start} 123 0'


def evidence(pid='123', before=stat(), boot=BOOT, after=stat()):
    return '\n'.join((pid, before, boot, after))


class BatchProofTests(unittest.TestCase):
    def setUp(self):
        mgr = Mock()
        self.reader = ui.PersistentUiReader(mgr, CID, None, None, threading.Event(), defer_start=True)
        self.owned = mgr._owned_container_record
        self.owned.return_value = ({'Id': CID, 'State': {'Pid': 44, 'Running': True}, 'Image': 'img'}, None)
        self.native = mgr._userspace_runtime_epoch
        self.native.return_value = NATIVE
        self.batch = mgr._rootd_output
        self.batch.return_value = evidence()
        mgr._proc_start_time.side_effect = lambda row: int(row.rsplit(')', 1)[1].split()[19])
        self.now = 100
        for stub in (patch.object(ui, 'proc_record', return_value={'starttime': 9}),
                     patch.object(ui.time, 'monotonic', side_effect=lambda: self.now)):
            stub.start()
            self.addCleanup(stub.stop)
        self.reader.binding = self.reader._binding()
        self.native.assert_called_once_with(deadline=102)
        self.batch.assert_not_called()

    def test_native_parity_before_and_after_a_read_with_no_epoch_cache(self):
        self.reader.pipe = Mock()
        self.reader.pipe.request.return_value = b'<hierarchy/>'
        self.reader._helper = Mock()
        self.assertEqual(self.reader.read(self.reader.manager, False, 101), '<hierarchy/>')
        self.reader.pipe.request.assert_called_once_with(False, 101)
        self.assertEqual(self.batch.call_count, 2)
        for args, kwargs in self.batch.call_args_list:
            self.assertEqual(args[0], ['sh', '-c', ui._EPOCH_COMMAND])
            self.assertEqual(kwargs['deadline'], 101)
        self.assertEqual(self.owned.call_count, 3)
        self.reader._verify(cleanup=True)
        self.assertEqual(self.batch.call_count, 2)
        self.assertEqual(self.native.call_count, 1)

    def test_missing_ambiguous_changed_or_invalid_data_never_falls_back(self):
        for bad in (None, '', '123\n' + stat(), evidence(pid='123 456'), evidence(before=stat(124)),
                    evidence(after=stat(124)), evidence(after=stat(start=457)), evidence(boot='bad'),
                    evidence(boot=BOOT.upper()), evidence() + '\nextra', evidence(before=stat() + '0' * 4097)):
            with self.subTest(data=str(bad)[:70]):
                self.batch.return_value = bad
                with self.assertRaisesRegex(ui.UiReaderError, 'epoch_unreadable'):
                    self.reader._verify()
        self.assertEqual(self.native.call_count, 1)

    def test_changed_runtime_is_rejected_even_with_coherent_reads(self):
        for changed in (evidence('124', stat(124), BOOT, stat(124)),
                        evidence(before=stat(start=457), after=stat(start=457)), evidence(boot='f' * 8 + BOOT[8:])):
            self.batch.return_value = changed
            with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
                self.reader._verify()

    def test_wrong_owner_and_stop_prevent_guest_command(self):
        self.owned.return_value[0]['Id'] = 'b' * 64
        with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
            self.reader._verify()
        self.reader.stopping.set()
        with self.assertRaisesRegex(ui.UiReaderError, 'stopping'):
            self.reader._verify()
        self.batch.assert_not_called()

    def test_late_result_cannot_extend_original_deadline_or_trigger_retry(self):
        self.reader.deadline = 100.1
        def expire(command, *, deadline, limit):
            self.assertEqual(deadline, self.reader.deadline)
            self.now = deadline
            return evidence()
        self.batch.side_effect = expire
        with self.assertRaises(ui.EpochTimeout):
            self.reader._verify()
        self.assertEqual(self.batch.call_count, 1)
        self.assertEqual(self.native.call_count, 1)

    def test_shell_fails_if_pid_changes_during_collection(self):
        # Shell functions simulate guest commands without reading host /proc.
        stub = """pidof() { if test -e sampled; then echo 124; else touch sampled; echo 123; fi; }
cat() { echo fixture; }
"""
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(['sh', '-c', stub + ui._EPOCH_COMMAND], cwd=tmp, capture_output=True, timeout=3)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b'')
