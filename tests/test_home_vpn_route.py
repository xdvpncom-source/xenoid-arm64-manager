"""Read-only post-HOME verification against offline fake time and SDK replies."""
from unittest import TestCase
from unittest.mock import Mock, patch

from test_qa_vpn_readiness import Session, m


class ReturnedSession(Session):
    def __init__(self):
        super().__init__(error=None)
        self.home = self.view('home.qa', '.Launcher')
        self.connect = self.view(label='Connect')
        self.views = [self.home, self.connect]
        self.app_open = Mock()
        self.check_v2_connection = Mock(return_value={'connected': True, 'retried': False})
        self.user = 0

    def settings(self):
        return {'android_user': self.user}

    def view(self, package='qa.test', activity='.MainActivity', label='Connected', **proof):
        component = package + '/' + activity
        focus = dict(self.screen['focus_observation'], package=package, component=component)
        focus.update(proof)
        return dict(self.screen, package=package, component=component,
                    controls=[dict(self.screen['controls'][0], package=package, content_desc=label)],
                    focus_observation=focus)

    def inspect_window(self, **options):
        self.calls.append(options.get('reader'))
        return self.views.pop(0) if len(self.views) > 1 else self.views[0]


class HomeVpnRouteTests(TestCase):
    def verify(self, d, seconds=10):
        cycle = m.Cycle(d, 'qa.test')
        cycle.home_checked, cycle.home_component = True, 'home.qa/home.qa.Launcher'
        with patch.object(m, 'time', d), patch.object(m, 'VPN_READY_SECONDS', seconds), \
                patch.object(cycle, 'connect', side_effect=AssertionError('Connect replay')):
            cycle.approve_vpn(ads=False)

    def test_returned_connect_waits_for_matching_route_and_rechecks_grant(self):
        d = ReturnedSession()
        d.check_v2_connection.side_effect = [dict(connected=False, retried=False),
                                              dict(connected=True, retried=False)]
        self.verify(d)
        self.assertEqual(d.now, 6)
        self.assertEqual(d.check_v2_connection.call_count, 2)
        d.app_open.assert_called_once_with()
        self.assertEqual(d.commands, [['shell', 'appops', 'get', '--user', '0', 'qa.test', 'ACTIVATE_VPN']])
        self.assertFalse(d.taps)

    def test_transient_connect_cannot_turn_into_success_on_a_grant_alone(self):
        d = ReturnedSession()
        d.views.append(d.screen)
        d.check_v2_connection.return_value = dict(connected=False, retried=False)
        with self.assertRaisesRegex(RuntimeError, 'route'):
            self.verify(d)
        self.assertFalse(d.commands or d.taps)
        d.app_open.assert_called_once_with()

    def test_transient_connect_then_connected_with_owned_route(self):
        d = ReturnedSession()
        d.views.append(d.screen)
        self.verify(d)
        d.check_v2_connection.assert_called_once_with()
        self.assertEqual(len(d.commands), 1)
        self.assertFalse(d.taps)

    def test_never_extend_overall_or_connect_verification_deadline(self):
        for seconds, expected in ((7, 7), (0, 32), (180, 32)):
            with self.subTest(seconds=seconds):
                d = ReturnedSession()
                d.check_v2_connection.return_value = dict(connected=False, retried=False)
                with self.assertRaisesRegex(RuntimeError, 'route'):
                    self.verify(d, seconds)
                self.assertEqual(d.now, expected)
                d.app_open.assert_called_once_with()
                self.assertFalse(d.commands or d.taps)

    def test_no_route_api_or_malformed_receipt_fails_closed(self):
        for receipt in ('absent', None, {}, {'connected': 1, 'retried': False}, {'connected': True},
                        {'connected': True, 'retried': True}, {'connected': True, 'retried': 0}):
            with self.subTest(receipt=receipt):
                d = ReturnedSession()
                if receipt == 'absent':
                    del d.check_v2_connection
                else:
                    d.check_v2_connection.return_value = receipt
                with self.assertRaisesRegex(RuntimeError, 'route'):
                    self.verify(d, 6)
                self.assertFalse(d.commands or d.taps)

    def test_unique_connect_not_required_to_block_false_success(self):
        d = ReturnedSession()
        d.connect['controls'] *= 2
        d.check_v2_connection.return_value = dict(connected=False, retried=False)
        with self.assertRaisesRegex(RuntimeError, 'route'):
            self.verify(d)
        self.assertFalse(d.commands or d.taps)

    def test_grant_loss_and_consent_dialog_never_trigger_input(self):
        d = ReturnedSession()
        d.state = 'ACTIVATE_VPN: deny'
        with self.assertRaisesRegex(RuntimeError, 'permission was not confirmed'):
            self.verify(d)
        self.assertFalse(d.taps)
        d = ReturnedSession()
        d.views.append(d.view(m.VPN_PACKAGE, '.ConfirmDialog', 'OK'))
        with self.assertRaisesRegex(RuntimeError, 'consent required'):
            self.verify(d)
        self.assertFalse(d.commands or d.taps)
        d.check_v2_connection.assert_called_once_with()

    def test_repeated_home_store_or_foreign_task_cannot_establish_readiness(self):
        for owner in ('home.qa', 'com.android.vending', 'other.qa'):
            d = ReturnedSession()
            d.views.append(d.view(owner, '.Launcher'))
            with self.assertRaisesRegex(RuntimeError, 'route'):
                self.verify(d)
            d.app_open.assert_called_once_with()
            d.check_v2_connection.assert_called_once_with()
            self.assertFalse(d.commands or d.taps)

    def test_wrong_user_partial_or_truncated_focus_does_not_authorize_reopening(self):
        d = ReturnedSession()
        for window in (d.view('home.qa', '.Launcher', user=10),
                       d.view('home.qa', '.Launcher', hierarchy_state='partial_application_root_missing'),
                       dict(d.home, truncated=True), d.view('home.qa', '.Launcher', geometry_match=False)):
            d = ReturnedSession()
            d.views = [window]
            with self.assertRaisesRegex(RuntimeError, 'No readable'):
                self.verify(d)
            d.app_open.assert_not_called()
            self.assertFalse(d.commands or d.taps)

    def test_wrong_user_partial_or_truncated_return_does_not_query_grant(self):
        d = ReturnedSession()
        for window in (d.view(user=10), d.view(geometry_match=False),
                       d.view(active_application_windows=2), dict(d.screen, truncated=True),
                       d.view(hierarchy_state='partial_application_root_missing'),
                       dict(d.view(display_id=1), display_id=1)):
            d = ReturnedSession()
            d.views = [d.home, window]
            with self.assertRaisesRegex(RuntimeError, 'No readable'):
                self.verify(d)
            d.app_open.assert_called_once_with()
            self.assertFalse(d.commands or d.taps)

    def test_current_user_must_still_match_at_return(self):
        d = ReturnedSession()
        d.user = 'current'
        d.adb = Mock(side_effect=['0', '10', '10', '10'])
        with self.assertRaisesRegex(RuntimeError, 'route'):
            self.verify(d, 8)
        d.app_open.assert_called_once_with()
        self.assertTrue(all(call.args[0] == ['shell', 'am', 'get-current-user'] for call in d.adb.call_args_list))
        self.assertFalse(d.taps)

    def test_slow_route_requires_a_matching_refresh_before_reading_the_grant(self):
        d = ReturnedSession()
        def slow():
            d.sleep(6)
            return dict(connected=True, retried=False)
        d.check_v2_connection.side_effect = slow
        d.views.append(d.view('foreign.qa', '.MainActivity'))
        with self.assertRaisesRegex(RuntimeError, 'route'):
            self.verify(d, 12)
        self.assertFalse(d.commands or d.taps)

    def test_slow_permission_cannot_authorize_after_deadline(self):
        d = ReturnedSession()
        def slow(args):
            d.sleep(2)
            return 'ACTIVATE_VPN: allow'
        d.adb = slow
        with self.assertRaises(RuntimeError):
            self.verify(d, 5)
        self.assertFalse(d.taps)

    def test_unknown_sdk_outcome_is_not_replayed(self):
        d = ReturnedSession()
        d.check_v2_connection.side_effect = RuntimeError('runtime changed')
        with self.assertRaisesRegex(RuntimeError, 'runtime changed'):
            self.verify(d)
        d.check_v2_connection.assert_called_once_with()
        d.app_open.assert_called_once_with()
        self.assertFalse(d.commands or d.taps)

    def test_only_return_from_home_needs_route_even_on_connected_screen(self):
        for from_home in (True, False):
            d = ReturnedSession()
            d.views = [d.home, d.screen] if from_home else [d.screen]
            self.verify(d)
            self.assertEqual(d.check_v2_connection.call_count, int(from_home))
            self.assertEqual(d.app_open.call_count, int(from_home))
            self.assertEqual(len(d.commands), 1)
            self.assertFalse(d.taps)
