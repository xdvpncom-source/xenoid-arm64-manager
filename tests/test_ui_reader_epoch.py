"""Deterministic epoch deadlines without a device or wall-clock sleeps."""
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qa"))
import qa_ui_reader as ui


class ReaderEpochTests(unittest.TestCase):
    def setUp(self):
        manager = Mock()
        manager.context.instance_id = 'id'
        manager.context.resource_tag = 'tag'
        self.owned = manager._owned_container_record
        self.owned.return_value = ({'Id': 'a' * 64, 'Image': 'image', 'State': {'Running': True, 'Pid': 44}}, None)
        self.probe = manager._userspace_runtime_epoch
        self.reader = ui.PersistentUiReader(manager, 'a' * 64, None, None, threading.Event(), defer_start=True)
        self.reader.binding = {'pid': 44, 'pid_start': 8, 'image': 'image', 'instance': 'id',
                               'tag': 'tag', 'epoch': 'previous'}
        self.now = 100
        proc = patch.object(ui, 'proc_record', return_value={'starttime': 8})
        self.proc = proc.start()
        self.addCleanup(proc.stop)
        clock = patch.object(ui.time, 'monotonic', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def expire(self, *, deadline):
        self.now = deadline
        return None

    def test_slow_native_probe_gets_one_longer_attempt_without_replaying_ui_read(self):
        def probe(*, deadline):
            if self.probe.call_count == 2:
                return self.expire(deadline=deadline)
            return 'previous'
        self.probe.side_effect = probe
        self.reader.pipe = Mock()
        self.reader.pipe.request.return_value = b'<hierarchy/>'
        self.reader._helper = Mock()
        self.assertEqual(self.reader.read(self.reader.manager, False, None), '<hierarchy/>')
        self.reader.pipe.request.assert_called_once_with(False, None)
        self.assertEqual(self.probe.call_args_list, [call(deadline=102), call(deadline=102), call(deadline=107)])
        self.assertEqual(self.owned.call_count, 3)

    def test_budget_is_bounded_even_for_unlimited_callers(self):
        for limit, deadlines in ((None, [102, 107]), (103, [102, 103]), (101, [101])):
            with self.subTest(limit=limit):
                self.now = 100
                self.reader.deadline = limit
                self.probe.reset_mock()
                self.probe.side_effect = self.expire
                with self.assertRaisesRegex(ui.EpochTimeout, '^ui_reader_epoch_unreadable$'):
                    self.reader._verify()
                self.assertEqual(self.probe.call_args_list, [call(deadline=t) for t in deadlines])

    def test_sustained_slow_probes_get_a_longer_first_budget_without_caching_epoch(self):
        budgets = []
        def loaded_host(*, deadline):
            budgets.append(deadline - self.now)
            if self.now + 3.1 >= deadline:
                return self.expire(deadline=deadline)
            self.now += 3.1
            return 'previous'
        self.probe.side_effect = loaded_host
        self.reader._verify()
        self.reader._verify()
        self.reader.deadline = self.now + 1
        with self.assertRaises(ui.EpochTimeout):
            self.reader._verify()
        self.assertEqual(budgets, [2, 5, 5, 1])

    def test_immediate_invalid_evidence_is_never_retried(self):
        self.probe.return_value = None
        with self.assertRaisesRegex(ui.UiReaderError, 'epoch_unreadable') as failure:
            self.reader._verify()
        self.assertNotIsInstance(failure.exception, ui.EpochTimeout)
        self.probe.assert_called_once_with(deadline=102)

    def test_changed_container_start_time_prevents_second_probe(self):
        self.proc.side_effect = [{'starttime': 8}, {'starttime': 9}]
        self.probe.side_effect = self.expire
        with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
            self.reader._verify()
        self.probe.assert_called_once_with(deadline=102)

    def test_changed_epoch_is_never_replaced_with_last_known_value(self):
        def changed(*, deadline):
            if self.probe.call_count == 1:
                return self.expire(deadline=deadline)
            return 'new'
        self.probe.side_effect = changed
        with self.assertRaisesRegex(ui.UiReaderError, 'runtime_changed'):
            self.reader._verify()

    def test_stop_during_probe_prevents_retry(self):
        def stop(*, deadline):
            self.reader.stopping.set()
            return self.expire(deadline=deadline)
        self.probe.side_effect = stop
        with self.assertRaisesRegex(ui.UiReaderError, 'stopping'):
            self.reader._verify()
        self.probe.assert_called_once_with(deadline=102)
