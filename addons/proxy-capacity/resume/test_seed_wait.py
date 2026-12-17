"""Offline tests for observing a delayed stop during fresh seed replacement."""
from copy import deepcopy
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call


make_manager = runpy.run_path(str(Path(__file__).with_name('seed_wait.py')))['make_manager']
IID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
CID = '1' * 64
OTHER = '2' * 64


class NativeManager:
    def _quiesce_container_safely(self, container, *, expected_container_id=None):
        return self.quiesce(container, expected_container_id=expected_container_id)


def record(running, **changes):
    state = dict(Running=running, Status='running' if running else 'exited',
                 OOMKilled=False, Error='', Restarting=False, Pid=123 if running else 0,
                 StartedAt='2026-01-02T03:04:05.000000000Z')
    return dict(Id=CID, State={**state, **changes}, RestartCount=0)


class SeedWait(unittest.TestCase):
    def setUp(self):
        self.seed = record(True)
        self.stopped = record(False)
        self.failure = dict(ok=False, error='container_stop_failed', containerId=CID,
                            proxyQuarantine={'ok': True}, sync={'ok': True}, stop={'ok': False})
        self.success = dict(ok=True, containerId=CID, alreadyStopped=True, preserved=True,
                            proxyQuarantine={'ok': True})
        self.state = dict(instanceId=IID, operationId='initial-operation',
                          oldContainerId=None, newContainerId=None, seedContainerId=CID,
                          phase='seed_initialized', proxyBootstrap=dict(phase='pending', instanceId=IID))
        self.load = Mock(side_effect=lambda: deepcopy(self.state))
        journal = SimpleNamespace(for_manager=Mock(return_value=SimpleNamespace(load=self.load)))
        self.sleep = Mock()
        cls = make_manager(NativeManager, journal, IID, attempts=3, sleep=self.sleep)
        self.manager = cls()
        self.manager.context = SimpleNamespace(instance_id=IID)
        self.manager._container_has_lease_owner = Mock(return_value=True)
        self.manager._container_matches_lease = Mock(return_value=True)
        self.inspect = self.manager._owned_container_record = Mock(return_value=(self.stopped, None))
        self.native = self.manager.quiesce = Mock(side_effect=[self.failure, self.success])

    def run_stop(self, expected=CID):
        return self.manager._quiesce_container_safely(self.seed, expected_container_id=expected)

    def assert_blocked(self, expected=CID):
        first = deepcopy(self.failure)
        self.assertEqual(self.run_stop(expected), first)
        self.assertEqual(self.failure, first)
        self.native.assert_called_once_with(self.seed, expected_container_id=expected)
        self.assertLessEqual(self.inspect.call_count, 3)

    def test_running_then_exited_needs_native_confirmation(self):
        self.inspect.side_effect = [(record(True), None), (self.stopped, None)]
        self.assertEqual(self.run_stop(), self.success)
        self.assertEqual(self.inspect.call_args_list, [call(timeout=8), call(timeout=8)])
        self.assertEqual(self.native.call_args_list, [
            call(self.seed, expected_container_id=CID),
            call(self.stopped, expected_container_id=CID)])
        self.assertIs(self.native.call_args_list[1].args[0], self.stopped)
        self.assertTrue(self.sleep.called)
        self.assertGreaterEqual(self.load.call_count, 2)

    def test_earlier_seed_phase_can_already_be_stopped(self):
        self.state['phase'] = 'seed_runtime_started'
        self.assertEqual(self.run_stop(), self.success)
        self.inspect.assert_called_once_with(timeout=8)
        self.assertEqual(self.native.call_count, 2)

    def test_native_confirmation_failure_cannot_turn_into_success(self):
        self.native.side_effect = [self.failure, dict(ok=False, error='ownership_changed')]
        self.assertEqual(self.run_stop(), self.failure)
        self.assertEqual(self.native.call_count, 2)

    def test_wait_is_bounded_and_never_issues_another_stop_while_running(self):
        self.inspect.return_value = (record(True), None)
        self.assert_blocked()
        self.assertEqual(self.inspect.call_count, 3)
        self.assertLessEqual(self.sleep.call_count, 3)

    def test_unrelated_native_results_passthrough(self):
        for result in [self.success, dict(self.failure, error='sync_failed'),
                       dict(self.failure, sync={'ok': False}),
                       dict(self.failure, proxyQuarantine={'ok': False}),
                       dict(self.failure, containerId=OTHER)]:
            with self.subTest(result=result):
                self.native.reset_mock()
                self.native.side_effect = [result]
                self.assertEqual(self.run_stop(), result)
                self.native.assert_called_once_with(self.seed, expected_container_id=CID)
                self.inspect.assert_not_called()
                self.sleep.assert_not_called()

    def test_expected_id_is_required(self):
        for expected in [None, OTHER]:
            with self.subTest(expected=expected):
                self.native.reset_mock()
                self.native.side_effect = [self.failure]
                self.assert_blocked(expected)
                self.inspect.assert_not_called()

    def test_context_mismatch(self):
        self.manager.context.instance_id = 'another-instance'
        self.assert_blocked()
        self.inspect.assert_not_called()

    def test_journal_must_prove_fresh_seed(self):
        for change in [dict(instanceId='other'), dict(operationId=None),
                       dict(oldContainerId=OTHER), dict(newContainerId=OTHER),
                       dict(seedContainerId=OTHER), dict(phase='container_created'),
                       dict(proxyBootstrap=None),
                       dict(proxyBootstrap=dict(instanceId=IID, phase='applied')),
                       dict(proxyBootstrap=dict(instanceId='other', phase='pending'))]:
            with self.subTest(change=change):
                self.native.reset_mock()
                self.native.side_effect = [self.failure]
                self.load.side_effect = lambda: dict(self.state, **change)
                self.assert_blocked()
                self.inspect.assert_not_called()

    def test_operation_replaced_during_observation(self):
        def replaced(timeout):
            self.state['operationId'] = 'new-operation'
            return self.stopped, None
        self.inspect.side_effect = replaced
        self.assert_blocked()
        self.assertTrue(self.inspect.called)

    def test_failed_or_missing_readback_does_not_confirm_stop(self):
        self.inspect.return_value = (None, 'not found')
        self.assert_blocked()

    def test_observation_error_does_not_confirm_stop(self):
        self.inspect.side_effect = TimeoutError('inspect timeout')
        self.assert_blocked()

    def test_stopped_container_must_still_match_lease_and_owner(self):
        for method in [self.manager._container_has_lease_owner, self.manager._container_matches_lease]:
            with self.subTest(method=method):
                self.native.reset_mock()
                self.native.side_effect = [self.failure]
                self.inspect.reset_mock()
                method.return_value = False
                self.assert_blocked()
                method.return_value = True

    def test_rejects_replaced_restarted_or_abnormal_container(self):
        for bad in [dict(self.stopped, Id=OTHER), dict(self.stopped, RestartCount=1),
                    record(False, OOMKilled=True), record(False, Error='runtime failure'),
                    record(False, Restarting=True), record(False, Status='dead'),
                    record(False, Pid=123), record(False, StartedAt='2026-01-03T03:04:05Z')]:
            with self.subTest(bad=bad):
                self.native.reset_mock()
                self.native.side_effect = [self.failure]
                self.inspect.reset_mock()
                self.inspect.return_value = bad, None
                self.assert_blocked()


if __name__ == '__main__':
    unittest.main()
