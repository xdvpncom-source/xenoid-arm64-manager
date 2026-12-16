"""Offline controller tests using the real worker source and a scripted SSH peer."""
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

DIR = Path(__file__).resolve().parents[1] / 'addons/prebuilt'
spec = importlib.util.spec_from_file_location('prebuilt_client', DIR / 'panel.py')
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)
SOURCE = (DIR / 'seed.py').read_bytes()
PACK = b'synthetic compressed data'
TOOL = b'synthetic cargo-ndk'


def reply(doc):
    return SimpleNamespace(code=0, stdout=json.dumps(doc).encode(), stderr=b'')


def failure(message):
    return SimpleNamespace(code=1, stdout=b'', stderr=json.dumps({'reason': message}).encode())


class Client(unittest.TestCase):
    def setUp(self):
        self.ssh, self.log = Mock(), Mock()
        assets = {('graphics.py', panel.GRAPHICS): b'graphics', ('seed.py', panel.CLIENT): SOURCE,
                  ('central.pack', panel.PACK): PACK, ('cargo-ndk', panel.CARGO): TOOL}
        files = patch.object(panel, 'asset', side_effect=lambda name, pin: assets[name, pin])
        self.asset = files.start()
        self.addCleanup(files.stop)
        self.prepare_services = panel.prepare_services
        services = patch.object(panel, 'prepare_services')
        self.services = services.start()
        self.addCleanup(services.stop)
        source, self.manifests = panel.worker()
        self.assertEqual(source.encode(), SOURCE)
        self.asset.reset_mock()

    def receipt(self, mode, **extra):
        data = dict(ok=True, mode=mode, manifest=self.manifests[0], targets=26,
                    files=35, compiled=0, writes=61 if mode in ('seed', 'trial') else 0)
        if mode == 'trial':
            data.update(secondWrites=0, rejectedSourceChange=True, rejectedCorruptPackage=True)
        data.update(extra)
        return data

    def rpc(self, action, data=None):
        return call(['/bin/bash', '-e', '-c', panel.RUNNER, 'prebuilt', SOURCE.decode(), action],
                    stdin=data, timeout=1800 if action == 'services' else 360, capture=4096)

    def test_controller_pins_and_worker_mismatch(self):
        self.assertEqual(hashlib.sha256(SOURCE).hexdigest(), panel.CLIENT)
        self.assertEqual(len(set(self.manifests)), 8)
        panel.verify_assets()
        self.assertEqual(self.asset.call_args_list, [
            call('graphics.py', panel.GRAPHICS), call('seed.py', panel.CLIENT),
            call('central.pack', panel.PACK), call('cargo-ndk', panel.CARGO)])
        with patch.object(panel, 'asset', return_value=SOURCE.replace(panel.PACK.encode(), b'0' * 64)):
            with self.assertRaisesRegex(RuntimeError, 'mismatched_worker'):
                panel.prepare(self.ssh, self.log)
        self.ssh.root.assert_not_called()

    def test_empty_host_gets_one_binary_transfer_after_probe(self):
        data = self.receipt('seed', writes=45)
        self.ssh.root.side_effect = [reply(dict(ok=True, mode='empty')), reply(data)]
        self.assertEqual(panel.prepare(self.ssh, self.log), data)
        self.assertEqual(self.ssh.root.call_args_list, [self.rpc('probe'), self.rpc('seed', PACK)])
        self.assertEqual(self.asset.call_args_list,
                         [call('seed.py', panel.CLIENT), call('central.pack', panel.PACK)])
        self.services.assert_called_once_with(self.ssh, self.log)

    def test_cached_accepts_each_pinned_manifest_without_binary_transfer(self):
        for manifest in self.manifests:
            self.ssh.reset_mock()
            self.asset.reset_mock()
            self.services.reset_mock()
            data = self.receipt('cached', manifest=manifest)
            self.ssh.root.return_value = reply(data)
            self.assertEqual(panel.prepare(self.ssh, self.log), data)
            self.assertEqual(self.ssh.root.call_args_list, [self.rpc('probe')])
            self.asset.assert_called_once_with('seed.py', panel.CLIENT)
            self.services.assert_called_once_with(self.ssh, self.log)

    def test_existing_and_audit_have_no_followup_or_binary_transfer(self):
        self.ssh.root.return_value = reply(dict(ok=True, mode='existing'))
        self.assertEqual(panel.prepare(self.ssh, self.log)['mode'], 'existing')
        self.log.write.assert_not_called()
        self.ssh.root.return_value = reply(self.receipt('audit'))
        self.assertEqual(panel.prepare(self.ssh, self.log, audit=True)['mode'], 'audit')
        self.assertEqual(self.ssh.root.call_args_list, [self.rpc('probe'), self.rpc('audit')])
        self.assertEqual(self.asset.call_args_list, [call('seed.py', panel.CLIENT)] * 2)
        self.services.assert_not_called()

    def test_trial_requires_corruption_source_and_idempotence_checks(self):
        data = self.receipt('trial')
        self.ssh.root.return_value = reply(data)
        self.assertEqual(panel.prepare(self.ssh, self.log, trial=True), data)
        self.assertEqual(self.ssh.root.call_args_list, [self.rpc('trial', PACK)])
        for field in ('secondWrites', 'rejectedSourceChange', 'rejectedCorruptPackage'):
            self.ssh.root.return_value = reply({k: v for k, v in data.items() if k != field})
            with self.assertRaisesRegex(RuntimeError, 'prebuilt_trial'):
                panel.prepare(self.ssh, self.log, trial=True)
        self.services.assert_not_called()

    def test_invalid_cached_receipts_stop_before_transfer(self):
        for change in (dict(mode='seed'), dict(manifest='0' * 64), dict(targets=6),
                       dict(files=34), dict(compiled=1), dict(compiled=False),
                       dict(writes=False), dict(writes=1), dict(writes=62), dict(writes=-1)):
            with self.subTest(change=change):
                self.ssh.reset_mock()
                self.ssh.root.return_value = reply({**self.receipt('cached'), **change})
                with self.assertRaises(RuntimeError):
                    panel.prepare(self.ssh, self.log)
                self.assertEqual(self.ssh.root.call_args_list, [self.rpc('probe')])
        self.log.write.assert_not_called()
        self.services.assert_not_called()

    def test_failure_is_sanitized_and_never_retried(self):
        for reason, expected in (('incompatible_tool_daemon', 'incompatible_tool_daemon'),
                                 ('unsafe details\n/opt/path', 'check_failed')):
            self.ssh.reset_mock()
            self.ssh.root.side_effect = [reply(dict(ok=True, mode='empty')), failure(reason)]
            with self.assertRaisesRegex(RuntimeError, '^prebuilt_seed_' + expected + '$'):
                panel.prepare(self.ssh, self.log)
            self.assertEqual(self.ssh.root.call_args_list, [self.rpc('probe'), self.rpc('seed', PACK)])
        self.log.write.assert_not_called()
        self.services.assert_not_called()

    def test_failed_or_malformed_probe_does_not_trigger_install(self):
        for response in (reply(None), reply(dict(ok=1, mode='empty')), reply(dict(ok=False)),
                         SimpleNamespace(code=1, stderr=b'not JSON', stdout=b'')):
            self.ssh.reset_mock()
            self.ssh.root.return_value = response
            with self.assertRaises(RuntimeError):
                panel.prepare(self.ssh, self.log)
            self.assertEqual(self.ssh.root.call_args_list, [self.rpc('probe')])
        self.services.assert_not_called()

    def test_cancel_after_probe(self):
        self.log.check.side_effect = [None, RuntimeError('cancelled')]
        self.ssh.root.return_value = reply(dict(ok=True, mode='empty'))
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            panel.prepare(self.ssh, self.log)
        self.assertEqual(self.ssh.root.call_args_list, [self.rpc('probe')])
        self.asset.assert_called_once_with('seed.py', panel.CLIENT)
        self.services.assert_not_called()

    def test_tools_binary_and_receipt(self):
        data = dict(ok=True, mode='tools', writes=1, sha256=panel.CARGO)
        self.ssh.root.return_value = reply(data)
        self.assertEqual(panel.prepare_tools(self.ssh, self.log), data)
        self.asset.assert_called_once_with('cargo-ndk', panel.CARGO)
        self.ssh.root.assert_called_once_with(
            ['/usr/bin/python3', '-IB', '-c', panel.BOOTSTRAP, panel.CARGO],
            stdin=TOOL, timeout=360, capture=4096)
        for override in (dict(mode='cached'), dict(sha256='0' * 64)):
            self.ssh.root.return_value = reply(dict(data, **override))
            with self.assertRaisesRegex(RuntimeError, 'tool_receipt'):
                panel.prepare_tools(self.ssh, self.log)
        self.services.assert_not_called()

    def test_services_verifies_download_status_without_uploading_payloads(self):
        for downloaded in (True, False):
            self.ssh.reset_mock()
            doc = dict(ok=True, mode='services', downloaded=downloaded)
            self.ssh.root.return_value = reply(doc)
            self.assertEqual(self.prepare_services(self.ssh, self.log), doc)
            self.assertEqual(self.ssh.root.call_args_list, [self.rpc('services')])
        for change in (dict(mode='audit'), dict(downloaded=1), dict(downloaded='no')):
            self.ssh.root.return_value = reply(dict(doc, **change))
            with self.assertRaisesRegex(RuntimeError, 'invalid_services_receipt'):
                self.prepare_services(self.ssh, self.log)

    def test_service_failure_propagates_on_warm_host(self):
        self.ssh.root.side_effect = [reply(self.receipt('cached')), failure('missing_assets')]
        with patch.object(panel, 'prepare_services', self.prepare_services):
            with self.assertRaisesRegex(RuntimeError, '^prebuilt_services_missing_assets$'):
                panel.prepare(self.ssh, self.log)
        self.assertEqual(self.ssh.root.call_args_list, [self.rpc('probe'), self.rpc('services')])
        self.assertEqual(self.asset.call_args_list, [call('seed.py', panel.CLIENT)] * 2)


if __name__ == '__main__':
    unittest.main()
