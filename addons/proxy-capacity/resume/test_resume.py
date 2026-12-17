"""Offline tests for resuming a fresh, still quarantined proxy bootstrap."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, sentinel


make_executor = runpy.run_path(str(Path(__file__).with_name('resume.py')))['make_executor']
IID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
TAG = '112233445566'


class CheckpointError(Exception):
    pass


class Base:
    def _recover_proxy_bootstrap_checkpoint(self, state, observation):
        return self.original(state, observation)


class PendingBootstrap(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.directory = root / IID
        self.directory.mkdir(mode=0o700)
        self.owner = dict(instanceId=IID, resourceTag=TAG, phase='quarantine',
                          appliedGeneration=None)
        self.block = dict(instanceId=IID, runtimeEpoch='earlier-runtime')
        self.write('engine-ownership.json', self.owner)
        self.write('mustBlock', self.block)
        intent = dict(instanceId=IID, phase='pending', enabled=True,
                      sourcePath='/opt/xenoid-fleet/proxy-default/source.conf',
                      appliedGeneration=None)
        self.state = dict(instanceId=IID, operationId='test-operation', oldContainerId=None,
                          newContainerId='a' * 64, proxyQuarantined=True,
                          proxyGeneration=None, proxyEnabled=None, proxyBootstrap=intent,
                          completed=['container_created', 'runtime_started', 'control_ready'])
        self.observation = {'components': {'proxy': {'generation': 0}}}
        self.status = dict(ok=True, instanceId=IID, stateReadable=True, configured=False,
                           enabled=False, generation=0, runtimeEpoch='current-runtime')
        self.runtime = dict(ok=True, instanceId=IID, runtimeEpoch='current-runtime')
        self.client = SimpleNamespace(proxy_status=Mock(return_value=self.status),
                                      bootstrap_status=Mock(return_value=self.runtime))
        self.bootstrap = SimpleNamespace(validate_intent=Mock(side_effect=deepcopy),
                                         read_source=Mock(return_value='synthetic-source'))
        executor = make_executor(Base, CheckpointError, self.bootstrap, IID, root)
        self.executor = executor()
        self.executor.manager = SimpleNamespace(
            context=SimpleNamespace(instance_id=IID, resource_tag=TAG),
            _proxy_bootstrap_binding=Mock(return_value=None),
            daemon_client=Mock(return_value=self.client))
        self.executor.original = Mock(return_value=sentinel.delegated)
        self.executor.journal = SimpleNamespace(load=Mock(return_value=deepcopy(self.state)))

    def write(self, name, data):
        path = self.directory / name
        path.write_text(json.dumps(data), encoding='utf-8')
        path.chmod(0o600)

    def recover(self):
        return self.executor._recover_proxy_bootstrap_checkpoint(self.state, self.observation)

    def assert_rejected(self):
        before = deepcopy(self.state)
        with self.assertRaises(CheckpointError):
            self.recover()
        self.assertEqual(self.state, before)
        self.executor.original.assert_not_called()

    def before_control(self):
        cid = self.state['newContainerId']
        self.state.update(phase='container_created', completed=['container_created'])
        self.executor.journal.load.return_value = deepcopy(self.state)
        self.status.update(runtimeEpoch='')
        self.runtime.update(ok=False, state='transport_ready', generation=0, instanceId='', runtimeEpoch='')
        self.row = dict(Id=cid, State=dict(Running=True, Pid=44, StartedAt='sample'))
        mgr = self.executor.manager
        mgr._owned_container_record = Mock(return_value=(self.row, None))
        mgr._container_matches_lease = Mock(return_value=True)
        mgr.wait_daemon_transport = Mock(return_value={'ok': True, 'transportReady': True})
        return mgr

    def test_uninitialized_daemon_needs_verified_transport_and_second_read(self):
        mgr = self.before_control()
        self.assertEqual(self.recover(), self.state)
        self.assertEqual(self.client.proxy_status.call_count, 2)
        self.assertEqual(self.client.bootstrap_status.call_count, 2)
        mgr.wait_daemon_transport.assert_called_once_with(
            timeout=25, allow_activity_launch=False, expected_container_id=self.row['Id'])

    def test_rejects_transport_rebind(self):
        mgr = self.before_control()
        other = deepcopy(self.row)
        other['State']['Pid'] += 1
        mgr._owned_container_record.side_effect = [(self.row, None), (other, None)]
        self.assert_rejected()

    def test_rejects_unconfirmed_listener(self):
        mgr = self.before_control()
        mgr.wait_daemon_transport.return_value = {'ok': False}
        self.assert_rejected()

    def test_rejects_generation_change_during_proof(self):
        self.before_control()
        self.client.proxy_status.side_effect = [self.status, dict(self.status, generation=1)]
        self.assert_rejected()

    def test_rejects_transport_only_after_control(self):
        self.before_control()
        self.state['completed'].append('control_ready')
        self.executor.journal.load.return_value = deepcopy(self.state)
        self.assert_rejected()

    def test_confirmed_zero_keeps_pending_intent_and_existing_block(self):
        before = deepcopy(self.state)
        self.assertEqual(self.recover(), before)
        self.assertEqual(self.state, before)
        self.executor.original.assert_not_called()
        self.bootstrap.validate_intent.assert_called_with(before['proxyBootstrap'])
        self.bootstrap.read_source.assert_called_with(before['proxyBootstrap'])
        self.executor.manager._proxy_bootstrap_binding.assert_called_with(
            before, before['proxyBootstrap'])
        self.assertTrue(self.client.proxy_status.called)
        self.assertTrue(self.client.bootstrap_status.called)
        self.assertTrue(self.executor.journal.load.called)
        for name, value in [('mustBlock', self.block), ('engine-ownership.json', self.owner)]:
            self.assertEqual(json.loads((self.directory / name).read_text()), value)

    def test_rejects_unexpected_daemon_status(self):
        for key, value in [('ok', False), ('instanceId', 'different'), ('stateReadable', False),
                           ('configured', True), ('enabled', True), ('generation', 1),
                           ('generation', False), ('runtimeEpoch', ''), ('runtimeEpoch', 'stale')]:
            with self.subTest(key=key, value=value):
                self.client.proxy_status.return_value = {**self.status, key: value}
                self.assert_rejected()

    def test_rejects_changed_or_missing_journal(self):
        for replacement in [None, dict(self.state, operationId='changed'),
                            dict(self.state, proxyQuarantined=False)]:
            with self.subTest(journal=replacement):
                self.executor.journal.load.return_value = replacement
                self.assert_rejected()

    def test_rejects_source_mismatch(self):
        self.bootstrap.read_source.side_effect = ValueError('source changed')
        self.assert_rejected()

    def test_rejects_runtime_binding_failure(self):
        self.executor.manager._proxy_bootstrap_binding.side_effect = ValueError('lease changed')
        self.assert_rejected()

    def test_rejects_unproven_quarantine(self):
        for key, value in [('instanceId', 'different'), ('resourceTag', 'different'),
                           ('phase', 'applied'), ('appliedGeneration', 1)]:
            with self.subTest(key=key):
                self.write('engine-ownership.json', {**self.owner, key: value})
                self.assert_rejected()
        self.write('engine-ownership.json', self.owner)
        self.write('mustBlock', dict(self.block, instanceId='different'))
        self.assert_rejected()
        (self.directory / 'mustBlock').unlink()
        self.assert_rejected()

    def test_delegates_other_checkpoints_to_native_executor(self):
        for generation, overrides in [(1, {}), (None, {}), (0, {'proxyGeneration': 0}),
                                      (0, {'proxyBootstrap': None})]:
            with self.subTest(generation=generation, overrides=overrides):
                state = dict(self.state, **overrides)
                observation = {'components': {'proxy': {'generation': generation}}}
                result = self.executor._recover_proxy_bootstrap_checkpoint(state, observation)
                self.assertIs(result, sentinel.delegated)
                self.executor.original.assert_called_with(state, observation)
        self.bootstrap.read_source.assert_not_called()
        self.executor.manager.daemon_client.assert_not_called()


if __name__ == '__main__':
    unittest.main()
