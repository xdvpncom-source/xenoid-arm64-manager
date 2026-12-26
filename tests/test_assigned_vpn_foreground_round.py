"""Foreground rounds must disconnect and prove no VPN before a new Connect."""
import copy
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_assigned_vpn_connection as support
from test_assigned_vpn_continuous import physical_network, view

m = support.vpn
DEFAULT_FOREGROUND = m.FOREGROUND_REPEAT_ROUNDS
DEFAULT_BACKGROUND = m.BACKGROUND_VERIFIED_CONNECTIONS
CAPTURE = json.loads((Path(__file__).parent / 'fixtures/foreground_windows/'
                      'connected-disconnect.json').read_text())


def round_view(connected):
    w = view('Connected' if connected else 'Disconnected', 'Disconnect' if connected else 'Connect')
    label = w['controls'][1]
    label.update(text='', content_desc='Disconnect' if connected else 'Connect',
                 clickable=False, bounds=[100, 600, 980, 1100])
    button = dict(label, content_desc='', clickable=True, bounds=[290, 600, 790, 1100])
    w['controls'].append(button)
    return w


class RoundAndroid(support.Android):
    def __init__(self, *, connected=True):
        super().__init__()
        self.connected = connected
        self.pid = '2417'
        self.focus_token = 'a22f'
        self.route_override = None
        self.disconnect_commands = []
        self.disconnect_reply = 'ROUND_DISCONNECT_SENT'
        self.deliver_disconnect = True
        self.ad_pending = False
        self.ad_after_disconnect = False
        self.home_calls = 0

    def inspect_window(self, **kwargs):
        w = round_view(self.connected)
        if self.ad_pending:
            w['component'] = support.PACKAGE + '/com.google.android.gms.ads.AdActivity'
            w['focus_observation']['component'] = w['component']
        return w

    def tap(self, x, y):
        if self.connected or self.ad_pending or (x, y) != (540, 850):
            raise AssertionError('Connect sent before verified disconnected home')
        self.taps.append((x, y))
        self.connected = True

    def keyevent(self, key):
        self.home_calls += 1
        raise AssertionError('Foreground rounds must not send Home')

    def adb(self, args, timeout=None):
        if args == m.CRASH_FOCUS_COMMAND:
            component = (support.PACKAGE + '/com.google.android.gms.ads.AdActivity'
                         if self.ad_pending else support.MAIN)
            return f'mCurrentFocus=Window{{{self.focus_token} u0 {component}}}'
        if args == ['shell', 'pidof', support.PACKAGE]:
            return self.pid
        if args == ['shell', 'dumpsys', 'connectivity']:
            value = self.route_override if self.route_override is not None else (
                support.networks() if self.connected else physical_network())
            self.reads.append(value)
            return value
        if args[:1] == ['shell'] and len(args) == 2 and 'xenoid-round-disconnect' in args[1]:
            self.disconnect_commands.append(args[1])
            if self.deliver_disconnect:
                self.connected = False
                self.ad_pending = self.ad_after_disconnect
            if isinstance(self.disconnect_reply, Exception):
                raise self.disconnect_reply
            return self.disconnect_reply
        return super().adb(args, timeout)


class ForegroundRoundTests(unittest.TestCase):
    def setUp(self):
        self.clock = support.Clock()
        self.enterContext(patch.object(m, 'time', self.clock))
        self.enterContext(patch.object(m, 'FOREGROUND_REPEAT_ROUNDS', True))
        self.enterContext(patch.object(m, 'BACKGROUND_VERIFIED_CONNECTIONS', False))
        self.device = RoundAndroid()
        self.cycle = m.Cycle(self.device)
        self.cycle.deadline = 300

    def start_disconnect(self):
        return self.cycle.begin_round_disconnect(self.device.inspect_window(), 300,
                                                  '2417', self.cycle.check._read())

    def test_default_is_foreground_rounds_without_background_parking(self):
        self.assertTrue(DEFAULT_FOREGROUND)
        self.assertFalse(DEFAULT_BACKGROUND)

    def test_two_rounds_each_disconnect_then_connect_and_stay_inside_app(self):
        for _ in range(2):
            cycle = m.Cycle(self.device)
            self.assertEqual(cycle.run(self.clock.now + 300), 'connected')
        self.assertEqual(len(self.device.disconnect_commands), 2)
        self.assertEqual(len(self.device.taps), 2)
        self.assertEqual((self.device.home_calls, self.device.closed, self.device.opened), (0, 0, 0))
        self.assertTrue(self.device.connected)
        self.assertEqual(self.device.logs.count('QA cycle completed successfully'), 2)
        self.assertEqual(self.device.logs.count('Foreground round: Disconnected and no VPN confirmed (2/2); ready for Connect'), 2)
        self.assertNotIn('Existing connection check completed successfully', self.device.logs)
        self.assertNotIn('Background connection check completed successfully', self.device.logs)

    def test_initially_disconnected_still_requires_two_off_proofs(self):
        self.device = RoundAndroid(connected=False)
        self.cycle = m.Cycle(self.device)
        w = self.device.inspect_window()
        self.cycle.prepare_foreground_round(w, 300)
        self.cycle.maybe_connect(w, 300, None)
        self.assertEqual(self.device.taps, [])
        self.clock.now += m.RETRY_QUIET
        self.cycle.prepare_foreground_round(w, 300)
        self.cycle.maybe_connect(w, 300, None)
        self.assertEqual(len(self.device.taps), 1)
        self.assertEqual(self.device.disconnect_commands, [])

    def test_unknown_disconnect_ack_is_consumed_and_observed_without_replay(self):
        self.device.disconnect_reply = RuntimeError('reply lost after input')
        self.assertEqual(self.cycle.run(300), 'connected')
        self.assertEqual(len(self.device.disconnect_commands), 1)
        self.assertEqual(len(self.device.taps), 1)
        self.assertIn('Foreground round: Disconnect result unconfirmed; observing without replay', self.device.logs)

    def test_undelivered_disconnect_times_out_without_replay_or_connect(self):
        self.device.deliver_disconnect = False
        self.device.disconnect_reply = RuntimeError('unknown result')
        with self.assertRaisesRegex(RuntimeError, 'Foreground round Disconnect did not settle'):
            self.cycle.run(300)
        self.assertEqual(len(self.device.disconnect_commands), 1)
        self.assertEqual(self.device.taps, [])

    def test_ambiguous_disabled_or_occluded_disconnect_is_never_sent(self):
        for change in ('ambiguous', 'disabled', 'occluded'):
            with self.subTest(change=change):
                w = self.device.inspect_window()
                if change == 'ambiguous':
                    w['controls'].append(dict(w['controls'][1]))
                elif change == 'disabled':
                    w['controls'][-1]['enabled'] = False
                else:
                    w['windows'].append(dict(w['windows'][0], window_id=99, window_layer=5))
                self.assertIsNone(self.cycle.visible_action(w, action='disconnect'))
        self.assertEqual(self.device.disconnect_commands, [])

    def test_changed_pid_focus_or_route_blocks_disconnect(self):
        for change in ('pid', 'focus', 'route'):
            with self.subTest(change=change):
                self.device = RoundAndroid()
                self.cycle = m.Cycle(self.device)
                w = self.device.inspect_window()
                record = self.cycle.check._read()
                if change == 'pid':
                    self.device.pid = '9999'
                elif change == 'focus':
                    self.device.focus_token = 'bbbb'
                else:
                    self.device.route_override = support.networks(owner=support.UID + 1)
                self.assertFalse(self.cycle.begin_round_disconnect(w, 300, '2417', record))
                self.assertEqual(self.device.disconnect_commands, [])

    def test_changed_pid_after_disconnect_cannot_authorize_connect(self):
        self.assertTrue(self.start_disconnect())
        self.device.pid = '9999'
        with self.assertRaisesRegex(RuntimeError, 'Foreground round process changed'):
            self.cycle.prepare_foreground_round(self.device.inspect_window(), 300)
        self.assertEqual(self.device.taps, [])

    def test_missing_foreign_or_still_live_vpn_blocks_off_confirmation(self):
        self.assertTrue(self.start_disconnect())
        for route in ('', support.networks(), support.networks(owner=support.UID + 1)):
            with self.subTest(route=route):
                self.device.route_override = route
                self.cycle.prepare_foreground_round(self.device.inspect_window(), 300)
                self.clock.now += m.RETRY_QUIET
                self.cycle.prepare_foreground_round(self.device.inspect_window(), 300)
                self.cycle.maybe_connect(self.device.inspect_window(), 300, None)
                self.assertFalse(self.cycle.round_ready)
                self.assertEqual(self.device.taps, [])

    def test_route_or_pid_change_after_off_proof_blocks_first_connect(self):
        for change in ('route', 'pid'):
            with self.subTest(change=change):
                self.device = RoundAndroid(connected=False)
                self.cycle = m.Cycle(self.device)
                w = self.device.inspect_window()
                self.cycle.prepare_foreground_round(w, 300)
                self.clock.now += m.RETRY_QUIET
                self.cycle.prepare_foreground_round(w, 300)
                if change == 'route':
                    self.device.route_override = support.networks()
                    self.cycle.maybe_connect(w, 300, None)
                else:
                    self.device.pid = '9999'
                    with self.assertRaisesRegex(RuntimeError, 'Foreground round process changed before Connect'):
                        self.cycle.maybe_connect(w, 300, None)
                self.assertEqual(self.device.taps, [])

    def test_original_deadline_and_three_connect_limit_are_preserved(self):
        record = self.cycle.check._read()
        self.assertFalse(self.cycle.begin_round_disconnect(self.device.inspect_window(), 100, '2417', record))
        self.assertEqual(self.device.disconnect_commands, [])
        self.cycle.round_ready = True
        self.cycle.connect_count = m.MAX_CONNECTS
        self.device.connected = False
        with self.assertRaisesRegex(RuntimeError, 'after connection attempts'):
            self.cycle.maybe_connect(self.device.inspect_window(), 300, None)
        self.assertEqual(self.device.taps, [])

    def test_route_race_during_retry_does_not_disable_future_bounded_retries(self):
        self.device.connected = False
        self.cycle.round_ready = True
        self.cycle.sent = True
        self.cycle.connect_count = 1
        self.cycle.check.permission_logged = True
        self.clock.now = 10
        w = self.device.inspect_window()
        prior = (self.cycle.visible_action(w, retry=True)[0], 0)
        with patch.object(m, 'no_vpn', side_effect=[True, False]):
            self.cycle.maybe_connect(w, 300, prior)
        self.assertTrue(self.cycle.round_ready)
        self.assertEqual(self.device.taps, [])
        self.cycle.maybe_connect(w, 300, prior)
        self.assertEqual(len(self.device.taps), 1)
        self.assertEqual(self.cycle.connect_count, 2)

    def test_recovery_keeps_consumed_disconnect_and_original_budgets(self):
        self.start_disconnect()
        self.cycle.connect_count = 2
        until = self.cycle.round_disconnect_until
        self.cycle.reopen(300)
        self.assertTrue(self.cycle.round_disconnect_sent)
        self.assertEqual(self.cycle.round_disconnect_until, until)
        self.assertEqual(self.cycle.connect_count, 2)
        self.assertEqual(self.cycle.deadline, 300)
        self.assertFalse(self.cycle.begin_round_disconnect(round_view(True), 300, '2417', support.networks()))
        self.assertEqual(len(self.device.disconnect_commands), 1)

    def test_known_reopen_requires_new_process_off_proofs_without_replaying_disconnect(self):
        self.start_disconnect()
        self.cycle.prepare_foreground_round(self.device.inspect_window(), 300)
        self.clock.now += m.RETRY_QUIET
        self.cycle.prepare_foreground_round(self.device.inspect_window(), 300)
        self.assertTrue(self.cycle.round_ready)
        self.cycle.reopen(300)
        self.device.pid = '9999'
        self.assertFalse(self.cycle.round_ready)
        self.assertIsNone(self.cycle.round_off_observation)
        self.cycle.maybe_connect(self.device.inspect_window(), 300, None)
        self.assertEqual(self.device.taps, [])
        self.cycle.prepare_foreground_round(self.device.inspect_window(), 300)
        self.clock.now += m.RETRY_QUIET
        self.cycle.prepare_foreground_round(self.device.inspect_window(), 300)
        self.cycle.maybe_connect(self.device.inspect_window(), 300, None)
        self.assertEqual(len(self.device.taps), 1)
        self.assertEqual(len(self.device.disconnect_commands), 1)
        self.assertEqual(self.cycle.deadline, 300)

    def test_ads_during_disconnect_settle_use_existing_handler_before_connect(self):
        self.device.ad_after_disconnect = True
        def dismiss(cycle, window, deadline):
            self.assertEqual(self.device.taps, [])
            self.assertFalse(cycle.round_ready)
            self.device.ad_pending = False
        with patch.object(m.Cycle, 'dismiss_overlay', dismiss):
            self.assertEqual(self.cycle.run(300), 'connected')
        self.assertEqual(len(self.device.taps), 1)

    def test_disconnect_ad_has_time_for_bounded_back_settle_and_off_proofs(self):
        self.device.ad_after_disconnect = True
        def late_dismiss(cycle, window, deadline):
            self.clock.now += m.AD_STALL_SECONDS + m.RECOVERY_SETTLE_SECONDS
            self.assertGreater(self.clock.now, 45)
            self.assertLess(self.clock.now, cycle.round_disconnect_until)
            self.device.ad_pending = False
        with patch.object(m.Cycle, 'dismiss_overlay', late_dismiss):
            self.assertEqual(self.cycle.run(300), 'connected')
        self.assertEqual(len(self.device.disconnect_commands), 1)
        self.assertEqual(len(self.device.taps), 1)
        self.assertIn('Foreground round: Disconnected and no VPN confirmed (2/2); ready for Connect', self.device.logs)
        self.assertLess(self.clock.now, self.cycle.deadline)

    def test_actual_flutter_disconnect_shape_selects_observed_inner_circle(self):
        cycle = object.__new__(m.Cycle)
        cycle.package = CAPTURE['package']
        cycle.main = CAPTURE['component']
        cycle.user = 'current'
        cycle.sent = False
        self.assertIsNone(cycle.visible_action(copy.deepcopy(CAPTURE), action='disconnect'))
        fresh = copy.deepcopy(CAPTURE)
        fresh['focus_observation']['elapsed_seconds'] = 0.5
        selected = cycle.visible_action(fresh, action='disconnect')
        self.assertIsNotNone(selected)
        self.assertEqual(selected[1]['bounds'], [339, 641, 1102, 1404])
        for scale in (0.5, 2):
            w = copy.deepcopy(fresh)
            for node in [*w['controls'], *w['windows']]:
                for key in ('bounds', 'window_bounds'):
                    if key in node:node[key] = [round(v * scale) for v in node[key]]
            self.assertIsNotNone(cycle.visible_action(w, action='disconnect'))

    def test_dispatch_time_android_guard_rejects_identity_pid_focus_and_geometry_changes(self):
        self.start_disconnect()
        command = shlex.split(self.device.disconnect_commands[0])
        body, args = command[6], command[7:]
        baseline = {'TEST_USER': '0', 'TEST_PATH': 'package:' + self.cycle.check.identity[0],
                    'TEST_ROW': f'package:{support.PACKAGE} versionCode:732 uid:{support.UID}',
                    'TEST_PID': '2417', 'TEST_FOCUS': f'mCurrentFocus=Window{{a22f u0 {support.MAIN}}}',
                    'TEST_FRAME': 'DisplayFrames w=1080 h=2400 r=0'}
        program = '''#!/bin/sh
case "${0##*/}" in
 am) printf '%s\\n' "$TEST_USER";;
 cmd) if [ "$2" = path ]; then printf '%s\\n' "$TEST_PATH"; else printf '%s\\n' "$TEST_ROW"; [ "${TEST_LIST_FAIL:-0}" = 0 ] || exit 1; fi;;
 pidof) if [ -f "$TEST_DUMP_MARK" ] && [ -n "$TEST_LATE_PID" ]; then printf '%s\\n' "$TEST_LATE_PID"; else printf '%s\\n' "$TEST_PID"; fi;;
 dumpsys) touch "$TEST_DUMP_MARK"; printf '%s\\n%s\\n' "$TEST_FOCUS" "$TEST_FRAME";;
 input) printf '%s\\n' "$*" >> "$TEST_INPUT";;
esac
'''
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('am', 'cmd', 'pidof', 'dumpsys', 'input'):
                p = root / name;p.write_text(program);p.chmod(0o700)
            variants = ({}, {'TEST_USER': '10'}, {'TEST_PATH': 'package:/other.apk'},
                        {'TEST_ROW': 'package:org.foreign versionCode:732 uid:10123'},
                        {'TEST_PID': '2417 9999'}, {'TEST_PID': '9999'},
                        {'TEST_LIST_FAIL': '1'}, {'TEST_LATE_PID': '9999'},
                        {'TEST_FOCUS': 'mCurrentFocus=Window{bbbb u0 org.foreign/.Home}'},
                        {'TEST_FOCUS': baseline['TEST_FOCUS'] + '\n' + baseline['TEST_FOCUS']},
                        {'TEST_FRAME': 'DisplayFrames w=2400 h=1080 r=1'})
            for changed in variants:
                with self.subTest(changed=changed):
                    mark = root / 'input-log';mark.unlink(missing_ok=True)
                    dumped = root / 'dumped';dumped.unlink(missing_ok=True)
                    env = {**os.environ, **baseline, **changed, 'TEST_INPUT': str(mark),
                           'TEST_DUMP_MARK': str(dumped),
                           'PATH': str(root) + os.pathsep + os.environ['PATH']}
                    result = subprocess.run(['/bin/sh', '-c', body, *args], env=env,
                                            capture_output=True, text=True, timeout=3, check=True)
                    self.assertEqual(result.stdout.strip(), 'ROUND_DISCONNECT_SKIPPED' if changed else 'ROUND_DISCONNECT_SENT')
                    self.assertEqual(mark.exists(), not bool(changed))

    def test_short_component_spelling_remains_bound_to_the_resolved_main(self):
        self.cycle.main = support.PACKAGE + '/' + support.PACKAGE + '.Start'
        w = round_view(True)
        w['component'] = support.PACKAGE + '/.Start'
        w['focus_observation']['component'] = w['component']
        selected = self.cycle.visible_action(w, action='disconnect')
        self.assertIsNotNone(selected)
        self.cycle.guarded_round_disconnect(w, selected[1], '2417')
        command = shlex.split(self.device.disconnect_commands[-1])
        self.assertEqual(command[8], 'Window{a22f u0 ' + support.PACKAGE + '/.Start}')


if __name__ == '__main__':
    unittest.main()
