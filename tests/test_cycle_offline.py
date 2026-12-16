"""Offline app completion must not imply a verified VPN or permit maintenance."""
from unittest import TestCase
from unittest.mock import Mock, patch

from test_route_recheck import FinalRouteSession, UP, DOWN, m

NEGATIVE = dict(DOWN, detail='No connected Android VPN route found for qa.test')
NETWORK = """Current Networks:
  NetworkAgentInfo{network{100} ni{MOBILE CONNECTED extra} Transports: CELLULAR Capabilities: INTERNET}
Network Requests:
"""
PACKAGES = 'package:qa.test uid:10034'
OFFLINE = 'QA app cycle completed: outcome=offline vpn=unavailable cleanup=confirmed'


class Offline(TestCase):
    def setup_cycle(self, replies, *, packages=PACKAGES, network=NETWORK):
        d = FinalRouteSession([(0, response) for response in replies])
        c = m.Cycle(d, 'qa.test')
        d.log = Mock()
        d.configure_run = Mock()
        d.app_close = Mock()
        d.clear_data = Mock(return_value='Success')
        d.adb = Mock(side_effect=lambda args: {
            ('shell', 'pm', 'list', 'packages', '-U', '--user', '0', 'qa.test'): packages,
            ('shell', 'dumpsys', 'connectivity'): network,
            ('shell', 'am', 'get-current-user'): '0',
        }[tuple(args)])
        c.vpn_allowed = Mock(return_value=True)
        for name in ('service_crash_once', 'prepare_screen', 'connect', 'approve_vpn',
                     'wait', 'dismiss_ads', 'regenerate_after_success'):
            setattr(c, name, Mock())
        return c, d

    def test_completed_offline_only_after_normal_cleanup(self):
        c, d = self.setup_cycle([NEGATIVE] * 3)
        c.user = 'current'
        with patch.object(m, 'time', d):
            c.run()
        self.assertEqual(d.now, 10)
        d.app_open.assert_called_once()
        c.connect.assert_called_once()
        c.approve_vpn.assert_called_once_with(ads=False)
        self.assertEqual(c.wait.call_count, 2)
        c.dismiss_ads.assert_called_once()
        d.clear_data.assert_called_once_with('qa.test', user='current')
        logs = [x.args[0] for x in d.log.call_args_list]
        self.assertIn('App data cleared', logs[-2])
        self.assertEqual(logs[-1], OFFLINE)
        self.assertFalse(any('successfully' in text for text in logs))
        c.regenerate_after_success.assert_not_called()

    def test_offline_attempt_returns_normally_and_next_attempt_probes_again(self):
        c, d = self.setup_cycle([NEGATIVE] * 3 + [UP, UP])
        d.app_package = Mock(return_value='qa.test')
        with patch.object(m, 'time', d), patch.object(m, 'Cycle', return_value=c), \
                patch.object(m, 'Device', return_value=d), patch.object(m, 'configure_resources'):
            self.assertIsNone(m.main())
            self.assertEqual(d.log.call_args.args[0], OFFLINE)
            c.regenerate_after_success.assert_not_called()
            self.assertIsNone(m.main())
        self.assertEqual(d.app_open.call_count, 2)
        self.assertEqual(d.clear_data.call_count, 2)
        self.assertEqual(d.check_v2_connection.call_count, 5)
        self.assertEqual(d.log.call_args.args[0], 'QA cycle completed successfully')
        c.regenerate_after_success.assert_called_once()
        self.assertNotIn('Retry requested', str(d.log.call_args_list))

    def test_offline_readback_respects_deadline_and_earlier_positive(self):
        for prior in (True, False):
            c, d = self.setup_cycle([NEGATIVE] * 5)
            c.vpn_route_observed = prior
            c.confirm_no_vpn = Mock(side_effect=lambda: d.sleep(35) or True)
            with patch.object(m, 'time', d), self.assertRaises(m.VPNRouteUnavailable):
                c.finish_vpn_check(False)
            self.assertEqual(c.confirm_no_vpn.call_count, int(not prior))
            self.assertEqual(d.now, 45)

    def test_unreliable_network_or_uid_cannot_authorize_offline(self):
        for uid, networks in [
            ('', NETWORK), (PACKAGES + '\n' + PACKAGES, NETWORK), ('package:qa.test uid:110034', NETWORK),
            (PACKAGES, ''), (PACKAGES, NETWORK.split('Network Requests:')[0]),
            (PACKAGES, NETWORK.replace('CELLULAR', 'VPN')),
            (PACKAGES, NETWORK.replace('NetworkAgentInfo{network', 'NetworkAgentInfo{unknown')),
            (PACKAGES, NETWORK.replace('CONNECTED', 'DISCONNECTED')),
            (PACKAGES, NETWORK.replace('Transports:', 'Missing:')),
            (PACKAGES, NETWORK.replace('Network Requests:', '  NetworkAgentInfo{truncated\nNetwork Requests:')),
        ]:
            c, d = self.setup_cycle([NEGATIVE] * 6, packages=uid, network=networks)
            with self.subTest(uid=uid, networks=networks), patch.object(m, 'time', d), self.assertRaises(m.VPNRouteUnavailable):
                c.run()
            d.clear_data.assert_called_once()
            c.regenerate_after_success.assert_not_called()
            self.assertNotIn(OFFLINE, str(d.log.call_args_list))

    def test_unknown_or_lost_route_still_retries(self):
        for index in (0, 1, 2):
            for bad in (None, {}, DOWN, dict(NEGATIVE, retried=True),
                        dict(NEGATIVE, connected=0), dict(NEGATIVE, detail='other package')):
                replies = [NEGATIVE] * 6
                replies[index] = bad
                c, d = self.setup_cycle(replies)
                with patch.object(m, 'time', d), self.assertRaises(m.VPNRouteUnavailable):
                    c.run()
                d.adb.assert_not_called()
                c.regenerate_after_success.assert_not_called()
        c, d = self.setup_cycle([UP] + [NEGATIVE] * 5)
        with patch.object(m, 'time', d), self.assertRaisesRegex(m.VPNRouteUnavailable, 'Previously verified'):
            c.run()
        d.adb.assert_not_called()

    def test_online_recovery_requires_positive_readback(self):
        c, d = self.setup_cycle([NEGATIVE, NEGATIVE, UP, UP])
        d.windows = [(0, d.screen)]
        with patch.object(m, 'time', d):
            c.run()
        c.regenerate_after_success.assert_called_once()
        self.assertEqual(d.log.call_args.args[0], 'QA cycle completed successfully')
        self.assertNotIn(OFFLINE, str(d.log.call_args_list))

    def test_cleanup_crash_and_transport_failures_are_not_offline(self):
        for issue in ('clear', 'crash', 'transport', 'deadline'):
            c, d = self.setup_cycle([NEGATIVE] * 3)
            if issue == 'clear':
                d.clear_data.return_value = 'Failed'
            elif issue == 'crash':
                c.target_crash = 'qa.test'
            else:
                d.adb.side_effect = m.AttemptExpired() if issue == 'deadline' else OSError('transport')
            with self.subTest(issue=issue), patch.object(m, 'time', d), self.assertRaises(
                    m.AttemptExpired if issue == 'deadline' else (OSError, RuntimeError)):
                c.run()
            self.assertNotIn(OFFLINE, str(d.log.call_args_list))
            c.regenerate_after_success.assert_not_called()
