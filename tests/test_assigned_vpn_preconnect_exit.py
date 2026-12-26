"""A dead requested launch is a retryable failure, never an extra restart."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_assigned_vpn_connection as support
from test_assigned_vpn_background import launcher

m = support.vpn
NO_VPN = support.networks(owner=1000).replace('VPN', 'WIFI').replace('tun0', 'wlan0')


class DisappearedAndroid(support.Android):
    def __init__(self):
        super().__init__()
        self.before = launcher()
        self.after = self.before
        self.focus = m.LAUNCHER
        self.routes = [NO_VPN]
        self.absence_replies = ['XENOID_PID_ABSENT']
        self.absence_commands = []
        self.default_home = m.LAUNCHER

    def adb(self, args, timeout=None):
        if args == m.CRASH_FOCUS_COMMAND:
            return f'mCurrentFocus=Window{{a22f u0 {self.focus}}}'
        if args[:1] == ['shell'] and len(args) == 2 and args[1].startswith('xenoid_pid_output='):
            self.absence_commands.append(args[1])
            value = self.absence_replies[min(len(self.absence_commands) - 1, len(self.absence_replies) - 1)]
            if isinstance(value, Exception):
                raise value
            return value
        if args == ['shell', 'cmd', 'package', 'resolve-activity', '--brief', '--user', '0',
                    '-a', 'android.intent.action.MAIN', '-c', 'android.intent.category.HOME']:
            return self.default_home
        return super().adb(args, timeout)


class PreconnectExitTests(unittest.TestCase):
    def setUp(self):
        self.clock = support.Clock()
        self.enterContext(patch.object(m, 'time', self.clock))
        self.device = DisappearedAndroid()
        self.cycle = m.Cycle(self.device)
        self.cycle.deadline = 100

    def requested(self):
        self.cycle.launch_requested = True
        self.cycle.vpn_setup = True

    def check_exit(self):
        return self.cycle.fail_preconnect_exit(self.device.before, 100)

    def test_dead_requested_launch_fails_early_without_reopen_or_budget_reset(self):
        self.requested()
        self.cycle.reopened = True
        self.cycle.connect_count = 2
        with self.assertRaisesRegex(RuntimeError, '^Assigned app exited before Connect$'):
            self.check_exit()
        self.assertEqual(len(self.device.absence_commands), 2)
        self.assertEqual(self.clock.now, 3)
        self.assertEqual((self.device.opened, self.device.closed, self.cycle.connect_count), (0, 0, 2))
        self.assertTrue(self.cycle.reopened)

    def test_normal_run_records_launch_then_exits_before_210_second_wait(self):
        with self.assertRaisesRegex(RuntimeError, '^Assigned app exited before Connect$'):
            self.cycle.run(100)
        self.assertEqual((self.device.opened, self.device.closed), (1, 0))
        self.assertTrue(self.cycle.launch_requested)
        self.assertLess(self.clock.now, 10)
        self.assertEqual(self.cycle.connect_count, 0)

    def test_not_requested_or_already_connecting_never_claims_launch_exit(self):
        for condition in ('not-requested', 'not-opened', 'sent', 'attempt'):
            with self.subTest(condition=condition):
                self.requested()
                if condition == 'not-requested':
                    self.cycle.launch_requested = False
                elif condition == 'not-opened':
                    self.cycle.vpn_setup = False
                elif condition == 'sent':
                    self.cycle.sent = True
                else:
                    self.cycle.sent = False
                    self.cycle.attempt = ('2417', 1000)
                self.check_exit()
        self.assertEqual(self.device.absence_commands, [])

    def test_unknown_or_present_pid_result_is_never_absence(self):
        self.requested()
        for result in ('', 'XENOID_PID_UNPROVEN', '2417', RuntimeError('transport unavailable')):
            with self.subTest(result=str(result)):
                self.device.absence_replies = [result]
                self.assertIsNone(self.check_exit())
        self.assertEqual(self.clock.now, 0)
        self.assertEqual(self.device.opened, 0)

    def test_pid_reappearance_blocks_failure(self):
        self.requested()
        self.device.absence_replies = ['XENOID_PID_ABSENT', 'XENOID_PID_UNPROVEN']
        self.assertIsNone(self.check_exit())
        self.assertEqual(len(self.device.absence_commands), 2)

    def test_vpn_present_on_either_read_blocks_failure(self):
        self.requested()
        for routes in ([support.networks()], [NO_VPN, support.networks()]):
            with self.subTest(routes=routes):
                self.device.reads.clear()
                self.device.routes = routes
                self.assertIsNone(self.check_exit())

    def test_changed_focus_or_geometry_during_quiet_period_blocks_failure(self):
        self.requested()
        def changed(seconds):
            self.clock.now += seconds
            self.device.focus = 'org.foreign/.Home'
        self.clock.sleep = changed
        self.assertIsNone(self.check_exit())
        self.assertEqual(self.device.opened, 0)

    def test_wrong_user_foreign_root_and_nondefault_launcher_block_proof(self):
        self.requested()
        self.device.before['focus_observation']['user'] = 10
        self.assertIsNone(self.check_exit())
        self.device.before['focus_observation']['user'] = 0
        self.device.before['windows'][0]['root_package'] = 'org.foreign'
        self.assertIsNone(self.check_exit())
        self.device.before['windows'][0]['root_package'] = 'com.android.launcher3'
        self.device.default_home = 'org.foreign/.Home'
        self.assertIsNone(self.check_exit())
        self.assertEqual(self.device.absence_commands, [])

    def test_identity_change_remains_a_hard_stop(self):
        self.requested()
        identity = self.cycle.check.identity
        def changed(seconds):
            self.clock.now += seconds
            self.cycle.check._identity = lambda: (identity[0], identity[1] + 1, identity[2])
        self.clock.sleep = changed
        with self.assertRaises(m.AssignedAppRequired):
            self.check_exit()
        self.assertEqual(self.device.opened, 0)

    def test_explicit_error_stays_retryable_and_uses_existing_cooldown(self):
        with patch.object(m, 'PilotDevice', return_value=self.device), patch.object(m, 'Cycle') as cycle:
            cycle.return_value.run.side_effect = RuntimeError('Assigned app exited before Connect')
            with patch.object(m.signal, 'setitimer'):
                with self.assertRaises(SystemExit) as caught:
                    m.main()
        self.assertEqual(caught.exception.code, 75)
        self.assertEqual(self.clock.now, m.FAILED_ATTEMPT_IDLE_SECONDS)
        self.assertIn('QA attempt failed: Assigned app exited before Connect', self.device.logs)

    def test_absence_shell_requires_exit_one_and_empty_output(self):
        self.requested()
        self.cycle.assigned_process_absent()
        command = self.device.absence_commands[0]
        self.assertIn('pidof ' + support.PACKAGE + ' 2>&1', command)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            pidof = directory / 'pidof'
            pidof.write_text('#!/bin/sh\nprintf "%s" "$TEST_PID_OUTPUT"\nexit "$TEST_PID_STATUS"\n')
            pidof.chmod(0o755)
            for status, output in (('1', ''), ('0', '2417'), ('0', ''), ('1', 'read error'), ('127', '')):
                with self.subTest(status=status, output=output):
                    env = dict(os.environ, PATH=str(directory) + os.pathsep + os.environ['PATH'],
                               TEST_PID_STATUS=status, TEST_PID_OUTPUT=output)
                    result = subprocess.run(['/bin/sh', '-c', command], env=env, capture_output=True,
                                            text=True, timeout=3, check=True)
                    self.assertEqual(result.stdout.strip(), 'XENOID_PID_ABSENT' if (status, output) == ('1', '')
                                     else 'XENOID_PID_UNPROVEN')


if __name__ == '__main__':
    unittest.main()
