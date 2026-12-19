"""Known policy, read-only checking and configuration rollback regression tests."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('host_log_installer', Path(__file__).with_name('install.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

FIXTURE = b'''/var/log/syslog
/var/log/mail.log
/var/log/kern.log
/var/log/auth.log
/var/log/user.log
/var/log/cron.log
{
\trotate 4
\tweekly
\tmissingok
\tnotifempty
\tcompress
\tdelaycompress
\tsharedscripts
\tpostrotate
\t\t/usr/lib/rsyslog/rsyslog-rotate
\tendscript
}
'''


class Policies(unittest.TestCase):
    def test_audited_policy_keeps_log_paths_reopen_hook_and_compression(self):
        data = m.transform_rsyslog(FIXTURE)
        self.assertIn(b'\tdaily\n\tmaxsize 128M\n', data)
        self.assertIn(b'\trotate 28\n', data)
        self.assertIn(b'\tcompress\n\tnodelaycompress\n', data)
        self.assertEqual(data.split(b'{', 1)[0], FIXTURE.split(b'{', 1)[0])
        self.assertEqual(data.split(b'\tsharedscripts', 1)[1], FIXTURE.split(b'\tsharedscripts', 1)[1])
        self.assertEqual(m.transform_rsyslog(data), data)
        # Creation stays inherited from the global logrotate policy.
        self.assertNotIn(b'\tcreate', data)

    def test_comments_are_preserved(self):
        raw = b'# Original rsyslog policy\n' + FIXTURE + b'\n# Keep history\n'
        self.assertTrue(m.transform_rsyslog(raw).startswith(b'# Original rsyslog policy\n'))
        self.assertTrue(m.transform_rsyslog(raw).endswith(b'# Keep history\n'))

    def test_unrecognized_paths_hooks_and_directives_are_rejected(self):
        for before, after in ((b'/var/log/auth.log', b'/var/log/other.log'),
                              (b'rotate 4', b'rotate 8'),
                              (b'weekly', b'hourly'),
                              (b'rsyslog-rotate', b'custom-hook'),
                              (b'compress\n', b'compress\n\tcopytruncate\n')):
            with self.subTest(after=after):
                with self.assertRaisesRegex(RuntimeError, 'unsupported_rsyslog_policy'):
                    m.transform_rsyslog(FIXTURE.replace(before, after))

    def test_symlink_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'source'
            target.write_bytes(FIXTURE)
            alias = Path(d) / 'rsyslog'
            alias.symlink_to(target)
            with patch.object(m, 'safe_directory'):
                with self.assertRaises(OSError):
                    m.read_file(alias)

    def test_validation_commands_only_use_debug_and_null_state(self):
        configs = []
        def verify(args, **kwargs):
            if args[-1] == '/etc/logrotate.conf':
                return ''
            path = Path(args[-1])
            configs.append(path)
            self.assertTrue(path.is_file())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            self.assertEqual(path.read_bytes(), b'su root adm\ncreate\n' + FIXTURE)
            self.assertTrue(kwargs['combined'])
            return '\n'.join('  considering log ' + log for log in m.ORIGINAL[:6])
        with patch.object(m, 'command', side_effect=verify) as command:
            m.validate_policy(FIXTURE)
        self.assertEqual(command.call_count, 2)
        for call in command.call_args_list:
            self.assertIn('--debug', call.args[0])
            self.assertEqual(call.args[0][call.args[0].index('--state') + 1], '/dev/null')
        self.assertFalse(configs[0].exists())
        self.assertFalse(configs[0].parent.exists())

    def test_silently_ignored_configuration_cannot_pass_validation(self):
        with patch.object(m, 'command', return_value='Ignoring config because not a regular file.\nHandling 0 logs'):
            with self.assertRaisesRegex(RuntimeError, 'replacement_policy_not_parsed'):
                m.validate_policy(FIXTURE)

    def test_partial_log_list_cannot_pass_validation(self):
        output = '\n'.join('considering log ' + log for log in m.ORIGINAL[:5])
        with patch.object(m, 'command', return_value=output):
            with self.assertRaisesRegex(RuntimeError, 'replacement_policy_not_parsed'):
                m.validate_policy(FIXTURE)

    def test_check_does_not_install_back_up_or_maintain(self):
        previous = {Path('/etc/example'): (b'old', 0o644)}
        wanted = {Path('/etc/example'): b'new'}
        with patch('sys.argv', ['install.py', '--check']), patch.object(m.os, 'geteuid', return_value=0), \
                patch.object(m, 'plan', return_value=(previous, wanted)), \
                patch.object(m, 'install') as install, patch.object(m, 'maintain') as maintain, \
                patch('builtins.print'):
            m.main()
        install.assert_not_called()
        maintain.assert_not_called()

    def test_failed_config_validation_restores_all_published_configurations(self):
        old = Path('/etc/test-old')
        new = Path('/etc/test-new')
        previous = {old: (b'old-config', 0o640), new: None}
        wanted = {old: b'new-config', new: b'dropin'}
        state = dict(previous)
        def write(path, raw, mode=0o644):
            state[path] = (raw, mode)
        def rollback(prior, changed):
            for path in changed:
                state[path] = prior[path]
        with patch.object(m, 'backup', return_value=Path('/private-backup')) as backup, \
                patch.object(m, 'read_file', side_effect=lambda p, **kw: state[p]), \
                patch.object(m, 'write_atomic', side_effect=write), \
                patch.object(m, 'restore', side_effect=rollback) as restore, \
                patch.object(m, 'command', side_effect=RuntimeError('syntax-invalid')):
            with self.assertRaisesRegex(RuntimeError, 'syntax-invalid'):
                m.install(previous, wanted)
        self.assertEqual(state, previous)
        backup.assert_called_once_with(previous, wanted)
        restore.assert_called_once_with(previous, [old, new])

    def test_matching_configurations_create_no_new_backup_or_writes(self):
        path = Path('/etc/example')
        previous = {path: (b'policy', 0o644)}
        with patch.object(m, 'backup') as backup, patch.object(m, 'write_atomic') as write, \
                patch.object(m, 'command'):
            result = m.install(previous, {path: b'policy'})
        self.assertEqual(result, {'changed': False, 'backup': None})
        backup.assert_not_called()
        write.assert_not_called()

    def test_native_maintenance_retains_rsyslog_history_and_detects_skipped_service(self):
        with patch.object(m, 'command', return_value='ConditionResult=no\nResult=success\nExecMainStatus=0') as command:
            with self.assertRaisesRegex(RuntimeError, 'logrotate_not_completed'):
                m.maintain()
        commands = [call.args[0] for call in command.call_args_list]
        self.assertTrue(any('--vacuum-size=512M' in args for args in commands))
        self.assertTrue(any(args[-2:] == ['start', 'logrotate.service'] for args in commands))
        self.assertFalse(any('--force' in args or '-f' in args for args in commands))


if __name__ == '__main__':
    unittest.main()
