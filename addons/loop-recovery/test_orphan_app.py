"""Terminal cleanup admission/once-only tests; no real guest or SDK action."""
from contextlib import contextmanager, nullcontext
import hashlib
import inspect
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import controller
import host
import orphan_app as orphan


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.row = ('a' * 32, 'failed', 7, 'unchanged')
        self.cfg = {'source': 'fixture', 'run_id': self.row[0], 'repeat_count': 0,
                    'verify_apk': True, 'identity_reservations': True, 'shared_app': True,
                    'expected_container_id': 'b' * 64, 'assigned_apk': {'id': 6, 'sha256': 'c' * 64},
                    'command_timeout': 0}
        self.owner = {'cid': 'b' * 64, 'physical': {'pid': 321, 'start': 12}}
        self.states = ({'identity': 'unchanged'}, {'location': 'unchanged'})
        self.expected = ({'android_id': 'same'}, {'fingerprint': 'same'}, {'receipt': 'genuine'})
        self.alive = True; self.closed = []; self.verified = 0
        self.identity = SimpleNamespace(_terminal_worker=Mock(), digest=digest,
            observe=Mock(return_value=self.expected[:2]), write_once=self.write_once,
            read=lambda p: json.loads(p.read_text()))
        self.manager = Mock()
        self.broker = SimpleNamespace(app_cache={}, resolved_app='fixture',
            owned_manager=lambda **kw: nullcontext(self.manager),
            app_test_action=Mock(side_effect=self.close))
        self.h = SimpleNamespace(UPSTREAM=Path('/fixture'), Broker=Mock(return_value=self.broker))
        patches = [patch.object(orphan, 'WORKFLOW', hashlib.sha256(b'fixture').hexdigest()),
                   patch.object(orphan, 'native_pins'), patch.object(orphan, 'runtime', return_value=self.owner),
                   patch.object(orphan, 'native_state', return_value=self.states),
                   patch.object(orphan, 'expected', return_value=self.expected),
                   patch.object(orphan, 'package_uid', return_value=('fixture.package', 10099)),
                   patch.object(orphan, 'app_processes', side_effect=lambda *a: [{'main': True}] if self.alive else []),
                   patch.dict(sys.modules, {'xenoid.util': SimpleNamespace(command_timeout=lambda *a: nullcontext())})]
        self.patches = [p.start() for p in patches]
        for p in reversed(patches): self.addCleanup(p.stop)

    def write_once(self, path, value):
        with path.open('x') as stream: json.dump(value, stream)

    def verify(self):
        self.verified += 1

    def close(self, action, args):
        path = orphan.claim_path(self.folder, self.row[0])
        self.assertTrue(path.is_file())  # The claim precedes the only mutation.
        self.closed.append((action, args)); self.alive = False
        return True

    def run_cleanup(self):
        return orphan.cleanup(self.h, self.identity, None, self.folder, 1, self.row,
                              self.cfg, self.manager, self.verify)

    def test_exact_original_close_once_then_actual_proof_and_no_stored_setting_change(self):
        before = dict(self.cfg)
        self.assertEqual(self.run_cleanup(), self.expected[:2])
        self.assertEqual(self.closed, [('app-close', [])])
        self.assertGreater(self.verified, 1)
        self.identity.observe.assert_called_once_with(self.manager)
        self.assertEqual(self.cfg, before)
        self.assertEqual(self.h.Broker.call_args.kwargs['config']['command_timeout'], 45)

    def test_no_orphan_needs_no_claim_or_cached_identity_or_mutation(self):
        self.alive = False
        self.assertIsNone(self.run_cleanup())
        self.assertFalse(orphan.claim_path(self.folder, self.row[0]).exists())
        self.patches[3].assert_not_called(); self.broker.app_test_action.assert_not_called()

    def test_failed_or_ambiguous_close_consumes_attempt_without_replay(self):
        self.broker.app_test_action.side_effect = TimeoutError
        with self.assertRaises(TimeoutError): self.run_cleanup()
        self.assertTrue(orphan.claim_path(self.folder, self.row[0]).is_file())
        with self.assertRaisesRegex(orphan.RetainedIdentityRefused, 'orphan_close_already_attempted'):
            self.run_cleanup()
        self.broker.app_test_action.assert_called_once()

    def test_delivered_ambiguous_close_can_later_complete_read_only_proofs(self):
        self.run_cleanup(); self.closed.clear()
        self.assertEqual(self.run_cleanup(), self.expected[:2])
        self.assertEqual(self.closed, [])
        self.broker.app_test_action.assert_called_once()

    def test_incomplete_or_changed_cached_evidence_prevents_claim_and_close(self):
        self.patches[3].side_effect = orphan.RetainedIdentityRefused('retained_final_ack_missing')
        with self.assertRaises(orphan.RetainedIdentityRefused): self.run_cleanup()
        self.broker.app_test_action.assert_not_called()
        self.assertFalse(orphan.claim_path(self.folder, self.row[0]).exists())

    def test_assignment_or_pending_native_change_prevents_close(self):
        def changed(): raise host.Blocked('native_pending')
        self.verify = changed
        with self.assertRaisesRegex(host.Blocked, 'native_pending'): self.run_cleanup()
        self.broker.app_test_action.assert_not_called()

    def test_apk_failure_prevents_claim_and_close(self):
        self.patches[4].side_effect = RuntimeError('APK mismatch')
        with self.assertRaises(RuntimeError): self.run_cleanup()
        self.broker.app_test_action.assert_not_called()
        self.assertFalse(orphan.claim_path(self.folder, self.row[0]).exists())

    def test_changed_actual_identity_after_close_cannot_be_eligible(self):
        self.identity.observe.return_value = ({'android_id': 'changed'}, self.expected[1])
        with self.assertRaisesRegex(orphan.RetainedIdentityRefused, 'orphan_identity_readback_changed'):
            self.run_cleanup()
        self.assertEqual(self.closed, [('app-close', [])])

    def test_unrelated_source_or_user_never_reaches_broker(self):
        for delta in ({'source': 'different'}, {'android_user': 10}, {'shared_app': False}):
            original = self.cfg; self.cfg = {**original, **delta}
            try:
                with self.assertRaises(orphan.RetainedIdentityRefused): self.run_cleanup()
                self.h.Broker.assert_not_called()
            finally: self.cfg = original


class Integration(unittest.TestCase):
    def test_transport_inspection_is_read_only_by_default(self):
        self.assertIs(inspect.signature(controller.inspect).parameters['cleanup_orphan_app'].default, False)
        self.assertIs(inspect.signature(host.prove_idle).parameters['cleanup_enabled'].default, False)

    def test_preview_never_opts_in_but_normal_controller_does(self):
        @contextmanager
        def fake_connection(*args): yield Mock()
        class FakeStorage:
            connection = staticmethod(fake_connection)
            def _key(self): return b'fixture-key'
        state = MagicMock(); state.stat.return_value.st_uid = 999
        storage = SimpleNamespace(Storage=FakeStorage, Fernet=lambda key: object())
        ds = SimpleNamespace(DeviceScripts=type('DeviceScripts', (), {}))
        with patch.object(controller, 'STATE', state), patch.object(controller.os, 'geteuid', return_value=999), \
                patch.object(controller.compatibility, 'validate_panel'), patch.object(sys, 'path', list(sys.path)), \
                patch.dict(sys.modules, storage=storage, device_scripts=ds, remote=SimpleNamespace()), \
                patch.object(controller, 'candidates', return_value=[{'host_id': 1, 'device_id': 2}]), \
                patch.object(controller, 'inspect', return_value='not_applicable') as inspect_run, \
                patch('builtins.print'):
            for preview in (True, False):
                controller.main(preview=preview)
                self.assertIs(inspect_run.call_args.kwargs['cleanup_orphan_app'], not preview)

    def test_disabled_unknown_source_or_other_terminal_error_never_loads_helper(self):
        cfg = {'source': 'fixture'}
        args = (None, None, None, None, 1, None, cfg)
        with patch.object(host, 'ORPHAN_WORKFLOW', hashlib.sha256(b'fixture').hexdigest()):
            for enabled, detail, source in ((False, host.LOCATION, 'fixture'),
                                             (True, host.READBACK, 'fixture'),
                                             (True, host.LOCATION, 'unknown')):
                cfg['source'] = source
                self.assertIsNone(host.cleanup_orphan(*args, detail, None, Mock(), enabled))

    def test_partial_idle_fences_run_before_helper_admission(self):
        verify = Mock(side_effect=host.Blocked('receipt_pending'))
        cfg = {'source': 'fixture'}
        with patch.object(host, 'ORPHAN_WORKFLOW', hashlib.sha256(b'fixture').hexdigest()):
            with self.assertRaisesRegex(host.Blocked, 'receipt_pending'):
                host.cleanup_orphan(None, None, None, None, 1, None, cfg, host.LOCATION, None, verify, True)
        verify.assert_called_once()

    def test_helper_pin_covers_exact_published_source(self):
        source = Path(orphan.__file__).read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), host.ORPHAN_SOURCE_SHA)

    def test_original_two_actual_readbacks_still_required(self):
        db = sqlite3.connect(':memory:'); self.addCleanup(db.close)
        db.execute('CREATE TABLE runs(id,state,iteration,config,current)')
        db.execute('CREATE TABLE regeneration_receipts(document)')
        db.execute('CREATE TABLE events(seq INTEGER PRIMARY KEY,run_id,iteration,level,message)')
        row = ('run', 'failed', 8, '{}')
        db.execute('INSERT INTO runs VALUES (?,?,?,?,1)', row)
        db.executemany('INSERT INTO events(run_id,iteration,level,message) VALUES (?,?,?,?)',
                       [('run',8,'info','Iteration 8 started'), ('run',8,'error',host.LOCATION)])
        manager = Mock(); manager.instance_operation_lock.return_value = nullcontext()
        manager._observe_pending_operations.return_value = {'regeneration':None,'convergence':None}
        manager._pending_proxy_restore = None
        manager._owned_container_record.return_value = ({'Id':'cid','State':{'Running':True}}, None)
        ident = SimpleNamespace(_terminal_worker=Mock(), process_binding=Mock(return_value='physical'),
                                 run_folder=Mock(return_value=None), observe=Mock(side_effect=['proof','changed']))
        h = SimpleNamespace(trusted_device=Mock(return_value=manager))
        with patch.dict(sys.modules, qa_resource_runtime=SimpleNamespace(pending_profile=lambda *a:False)), \
                patch.object(host, 'cleanup_orphan', return_value=None), patch.object(host.time,'sleep'):
            with self.assertRaisesRegex(host.Blocked, 'unstable_readback'):
                host.prove_idle(h, ident, db, Path('/fixture'), 1, row, {'expected_container_id':'cid'}, host.LOCATION)
        self.assertEqual(ident.observe.call_count, 2)


if __name__ == '__main__': unittest.main()
