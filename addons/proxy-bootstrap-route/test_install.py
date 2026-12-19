import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import types
import unittest
from unittest.mock import Mock, patch

import install as i


def policy():
    return {'schema': 'dev.xenoid.qa.proxy-routing/v1',
            'exceptions': [{'domain': 'github.com', 'include_subdomains': True},
                           {'domain': 'custom.example', 'include_subdomains': False}],
            'failure_policy': {'schema': 'dev.xenoid.proxy-failure-policy/v1',
                               'mode': 'retry_proxy', 'retry_delays_seconds': [5, 15, 60]}}


class Amendment(unittest.TestCase):
    def test_exact_host_is_added_with_every_prior_choice_unchanged(self):
        old = policy()
        old['administrator_metadata'] = {'kept': [1, 2]}
        snapshot = copy.deepcopy(old)
        new = i.amend_policy(old)
        self.assertEqual(old, snapshot)
        self.assertEqual(new.pop('exceptions')[:-1], old['exceptions'])
        self.assertEqual(new, {k: v for k, v in old.items() if k != 'exceptions'})
        new = i.amend_policy(old)
        self.assertEqual(new['exceptions'][-1],
                         {'domain': 'raw.githubusercontent.com', 'include_subdomains': False})
        new['failure_policy']['retry_delays_seconds'].append(120)
        self.assertEqual(old['failure_policy']['retry_delays_seconds'], [5, 15, 60])

    def test_exact_or_covering_suffix_is_idempotent(self):
        for domain, suffix in (('raw.githubusercontent.com', False),
                               ('raw.githubusercontent.com', True),
                               ('githubusercontent.com', True),
                               ('RAW.GITHUBUSERCONTENT.COM.', False)):
            with self.subTest(domain=domain, suffix=suffix):
                old = policy()
                old['exceptions'].append({'domain': domain, 'include_subdomains': suffix})
                self.assertEqual(i.amend_policy(old), old)

    def test_parent_exact_or_similarly_named_domain_does_not_cover_host(self):
        for domain, suffix in (('githubusercontent.com', False), ('github.com', True),
                               ('notgithubusercontent.com', True)):
            with self.subTest(domain=domain, suffix=suffix):
                old = policy()
                old['exceptions'] = [{'domain': domain, 'include_subdomains': suffix}]
                self.assertEqual(len(i.amend_policy(old)['exceptions']), 2)


class NativeBoundary(unittest.TestCase):
    def test_unknown_helper_is_rejected_before_execution(self):
        with patch.object(i, 'read_trusted', return_value=b'changed helper'), \
                patch.object(i.subprocess, 'run') as run:
            with self.assertRaisesRegex(RuntimeError, '^native_helper_changed$'):
                i.helper(['show'])
        run.assert_not_called()

    def test_native_error_code_is_kept_without_stderr_or_source_material(self):
        raw = b'reviewed helper fixture'
        reply = subprocess.CompletedProcess([], 1,
            b'{"instance":"phone-6","ok":false,"code":"proxy_outbound_unavailable"}\n',
            b'private diagnostic content')
        with patch.object(i, 'read_trusted', return_value=raw), \
                patch.object(i, 'HELPER_SHA256', hashlib.sha256(raw).hexdigest()), \
                patch.object(i.subprocess, 'run', return_value=reply):
            with self.assertRaises(i.NativeError) as error:
                i.helper(['reconcile', '--device', 'phone-6'])
        self.assertEqual(str(error.exception), 'proxy_outbound_unavailable')
        self.assertNotIn('private', str(error.exception))

    def test_inspection_requires_same_native_and_disk_policy_and_unchanged_readback(self):
        old = policy()
        raw = json.dumps(old).encode()
        with patch.object(i, 'read_trusted', side_effect=[raw, raw + b' ']), \
                patch.object(i, 'helper', return_value=[{'ok': True, 'policy': old}]):
            with self.assertRaisesRegex(RuntimeError, '^routing_policy_changed$'):
                i.inspect_policy()

    def test_changed_policy_uses_native_configure_then_only_selected_devices(self):
        old = policy()
        wanted = i.amend_policy(old)
        raw = json.dumps(old).encode()
        native = [{'instance': 'phone-6', 'ok': True, 'native_proxy_routing_verified': True,
                   'native_proxy_verified': False}]
        with patch.object(i, 'inspect_policy', side_effect=[(raw, old), (b'new', wanted), (b'new', wanted)]), \
                patch.object(i, 'read_trusted', return_value=raw), \
                patch.object(i, 'backup', return_value=Path('/private/before.json')) as save, \
                patch.object(i, 'helper', side_effect=[[{'ok': True}], native]) as call:
            result = i.apply(['phone-6'], 180)
        save.assert_called_once_with(raw)
        self.assertEqual(call.call_args_list[0].args[0], ['configure', '--json-stdin'])
        self.assertEqual(call.call_args_list[0].kwargs['policy'], wanted)
        self.assertEqual(call.call_args_list[1].args[0],
                         ['reconcile', '--timeout', '180', '--device', 'phone-6'])
        self.assertFalse(result['devices'][0]['native_proxy_verified'])
        self.assertEqual(result['backup'], '/private/before.json')

    def test_already_applied_policy_resumes_explicit_reconciliation_without_configure_or_backup(self):
        wanted = i.amend_policy(policy())
        native = [{'instance': 'phone-2', 'ok': True}]
        with patch.object(i, 'inspect_policy', return_value=(b'new', wanted)), \
                patch.object(i, 'backup') as save, \
                patch.object(i, 'helper', return_value=native) as call:
            result = i.apply(['phone-2'], 180)
        save.assert_not_called()
        call.assert_called_once()
        self.assertEqual(call.call_args.args[0],
                         ['reconcile', '--timeout', '180', '--device', 'phone-2'])
        self.assertFalse(result['changed'])

    def test_partial_failure_retains_policy_and_original_native_result_for_retry(self):
        wanted = i.amend_policy(policy())
        native = [{'instance': 'phone-2', 'ok': False, 'code': 'native_regeneration_pending'}]
        with patch.object(i, 'inspect_policy', return_value=(b'new', wanted)), \
                patch.object(i, 'helper', side_effect=i.NativeError('native_regeneration_pending', native)):
            result = i.apply(['phone-2'], 180)
        self.assertFalse(result['ok'])
        self.assertTrue(result['policy_installed'])
        self.assertEqual(result['devices'], native)

    def test_observed_policy_change_blocks_configure(self):
        raw = json.dumps(policy()).encode()
        with patch.object(i, 'inspect_policy', return_value=(raw, policy())), \
                patch.object(i, 'read_trusted', return_value=b'concurrent policy'), \
                patch.object(i, 'backup', return_value=Path('/private/before.json')), \
                patch.object(i, 'helper') as native:
            with self.assertRaisesRegex(RuntimeError, '^routing_policy_changed$'):
                i.apply(['phone-2'], 180)
        native.assert_not_called()


class Selection(unittest.TestCase):
    def test_apply_requires_explicit_devices_before_lock_or_helper_call(self):
        with patch.object(i.os, 'geteuid', return_value=0), patch.object(i, 'helper') as native, \
                patch.object(i.os, 'open') as opened:
            with self.assertRaisesRegex(RuntimeError, '^explicit_devices_required$'):
                i.main(['--apply'])
        native.assert_not_called()
        opened.assert_not_called()

    def test_all_selector_is_rejected(self):
        with patch.object(i.os, 'geteuid', return_value=0), patch.object(i.os, 'open') as opened:
            with self.assertRaisesRegex(RuntimeError, '^invalid_arguments$'):
                i.main(['--apply', '--device', 'all'])
        opened.assert_not_called()

    def test_check_calls_show_only_without_network_reconciliation_or_policy_backup(self):
        lock_info = types.SimpleNamespace(st_mode=0o100600, st_uid=0)
        old = policy()
        with patch.object(i.os, 'geteuid', return_value=0), \
                patch.object(i, 'safe_directory'), patch.object(i.os, 'open', return_value=91), \
                patch.object(i.os, 'fstat', return_value=lock_info), patch.object(i.os, 'close'), \
                patch.object(i.fcntl, 'flock'), patch.object(i, 'inspect_policy', return_value=(b'old', old)), \
                patch.object(i, 'helper') as native, patch.object(i, 'backup') as save, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            code = i.main(['--check'])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(output.getvalue())['changed'])
        native.assert_not_called()
        save.assert_not_called()


if __name__ == '__main__':
    unittest.main()
