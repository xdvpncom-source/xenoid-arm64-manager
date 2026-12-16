"""Offline post-Connect checks with separately timed UI, route and grant replies."""
from unittest import TestCase
from unittest.mock import patch

from test_home_vpn_route import ReturnedSession, m


class FollowupSession(ReturnedSession):
    """Keep the original screen visible until a slow read finishes."""

    def __init__(self, *, route_seconds=0, grant_seconds=0):
        super().__init__()
        self.events = []
        self.route_seconds = route_seconds
        self.grant_seconds = grant_seconds
        self.route_up = True
        self.followup = self.screen
        self.followup_seconds = 0
        self.refresh_due = False
        self.app_open.side_effect = lambda: self.events.append('open')
        self.check_v2_connection.side_effect = self.read_route

    def inspect_window(self, **options):
        if self.refresh_due:
            self.views = [self.followup]
            self.sleep(self.followup_seconds)
            self.events.append('refresh')
        else:
            self.events.append('inspect')
        self.observed_at = self.monotonic()
        return super().inspect_window(**options)

    def read_route(self):
        self.events.append('route')
        self.sleep(self.route_seconds)
        if self.monotonic() - self.observed_at > m.AD_NAV_SNAPSHOT_MAX_SECONDS:
            self.refresh_due = True
        return dict(connected=self.route_up, retried=False)

    def adb(self, args):
        if args != ['shell', 'appops', 'get', '--user', '0', 'qa.test', 'ACTIVATE_VPN']:
            raise AssertionError('Unexpected command during VPN verification')
        self.events.append('grant')
        self.sleep(self.grant_seconds)
        if self.monotonic() - self.observed_at > m.AD_NAV_SNAPSHOT_MAX_SECONDS:
            self.refresh_due = True
        return super().adb(args)


class VpnFollowupTests(TestCase):
    def verify(self, device, *, seconds=24, home=True):
        cycle = m.Cycle(device, 'qa.test')
        cycle.home_checked, cycle.home_component = True, 'home.qa/home.qa.Launcher'
        with patch.object(m, 'time', device), patch.object(m, 'VPN_READY_SECONDS', seconds), \
                patch.object(cycle, 'connect', side_effect=AssertionError('Connect replay')):
            try:
                cycle.approve_vpn(ads=False)
            finally:
                self.assertEqual(device.app_open.call_count, int(home))
                self.assertFalse(device.taps)

    def test_literal_disconnected_cannot_pass_on_the_existing_grant(self):
        for home in (True, False):
            for field in ('text', 'content_desc'):
                with self.subTest(home=home, field=field):
                    d = FollowupSession()
                    view = d.view(label='')
                    view['controls'][0][field] = 'Disconnected'
                    d.views = [d.home, view] if home else [view]
                    d.route_up = False
                    with self.assertRaises(RuntimeError):
                        self.verify(d, seconds=10, home=home)

    def test_first_complete_connect_view_after_home_checks_route_before_another_dump(self):
        d = FollowupSession()
        d.views = [d.home, d.view(hierarchy_state='partial_application_root_missing'), d.connect]
        self.verify(d)
        self.assertEqual(d.events[:5], ['inspect', 'open', 'inspect', 'inspect', 'route'])
        self.assertIn('grant', d.events)

    def test_slow_positive_route_requires_a_fresh_app_view(self):
        d = FollowupSession(route_seconds=6)
        self.verify(d)
        self.assertLess(d.events.index('route'), d.events.index('refresh'))
        self.assertIn('grant', d.events)

    def test_slow_positive_grant_requires_a_fresh_app_view(self):
        for route_seconds, grant_seconds in ((0, 6), (4, 2)):
            with self.subTest(route_seconds=route_seconds, grant_seconds=grant_seconds):
                d = FollowupSession(route_seconds=route_seconds, grant_seconds=grant_seconds)
                # No transitional Connect label, so both calls age the same observation.
                d.views = [d.home, d.screen]
                self.verify(d)
                self.assertLess(d.events.index('grant'), d.events.index('refresh'))
                self.assertIn('route', d.events)

    def test_refresh_must_still_belong_to_the_same_app_user_and_display(self):
        for reason in ('foreign', 'user', 'display', 'truncated', 'partial'):
            with self.subTest(reason=reason):
                d = FollowupSession(route_seconds=6)
                d.followup = {
                    'foreign': d.view('another.qa'),
                    'user': d.view(user=12),
                    'display': dict(d.view(display_id=1), display_id=1),
                    'truncated': dict(d.screen, truncated=True),
                    'partial': d.view(hierarchy_state='partial_application_root_missing'),
                }[reason]
                with self.assertRaises(RuntimeError):
                    self.verify(d)
                self.assertIn('refresh', d.events)

    def test_consent_during_refresh_cannot_trigger_input_or_authorize_success(self):
        d = FollowupSession(grant_seconds=6)
        d.followup = d.view(m.VPN_PACKAGE, '.ConfirmDialog', 'OK')
        d.followup['controls'][0]['resource_id'] = 'android:id/button1'
        with self.assertRaises(RuntimeError):
            self.verify(d)
        self.assertIn('refresh', d.events)

    def test_slow_refresh_cannot_extend_the_original_verification_deadline(self):
        d = FollowupSession(route_seconds=6)
        d.followup_seconds = 12
        with self.assertRaises(RuntimeError):
            self.verify(d, seconds=16)
        self.assertIn('refresh', d.events)
        self.assertEqual(d.events[-1], 'refresh')


class ConnectFocusTests(TestCase):
    def test_initial_read_yields_to_the_first_frame_only_after_connect(self):
        for elapsed, expected in ((0, 6), (4, 6), (9, 9)):
            with self.subTest(elapsed=elapsed):
                d = FollowupSession()
                d.views = [d.screen]
                cycle = m.Cycle(d, 'qa.test')
                with patch.object(m, 'time', d):
                    cycle.connect(d.connect)
                    d.sleep(elapsed)
                    cycle.approve_vpn(ads=False)
                self.assertEqual(d.observed_at, expected)
                self.assertEqual(d.events, ['inspect', 'grant'])
                self.assertEqual(len(d.taps), 1)

    def test_render_wait_cannot_extend_the_readiness_deadline(self):
        d = FollowupSession()
        d.views = [d.screen]
        cycle = m.Cycle(d, 'qa.test')
        with patch.object(m, 'time', d), patch.object(m, 'VPN_READY_SECONDS', 3):
            cycle.connect(d.connect)
            with self.assertRaisesRegex(RuntimeError, 'No readable'):
                cycle.approve_vpn(ads=False)
        self.assertEqual(d.now, 3)
        self.assertFalse(d.events)
        self.assertEqual(len(d.taps), 1)

    def test_other_input_does_not_delay_an_independent_read(self):
        d = FollowupSession()
        d.views = [d.screen]
        cycle = m.Cycle(d, 'qa.test')
        with patch.object(m, 'time', d):
            cycle.last_action = d.now
            cycle.approve_vpn(ads=False)
        self.assertEqual(d.observed_at, 0)
        self.assertEqual(d.events, ['inspect', 'grant'])

    def test_consent_after_focus_change_is_still_a_stop(self):
        d = FollowupSession()
        d.views = [d.view(m.VPN_PACKAGE, '.ConfirmDialog', 'OK')]
        cycle = m.Cycle(d, 'qa.test')
        with patch.object(m, 'time', d), patch.object(m, 'VPN_READY_SECONDS', 0):
            cycle.connect(d.connect)
            with self.assertRaisesRegex(RuntimeError, 'consent required'):
                cycle.approve_vpn(ads=False)
        self.assertEqual(d.observed_at, 6)
        self.assertEqual(d.events, ['inspect'])
        self.assertEqual(len(d.taps), 1)


class FinalRouteTests(TestCase):
    def check(self, results, *, seen=False, screen=None):
        d = ReturnedSession()
        d.views = [screen(d) if screen else d.screen]
        d.check_v2_connection.side_effect = results
        c = m.Cycle(d, 'qa.test')
        with patch.object(m, 'time', d), patch.object(m, 'VPN_ROUTE_GRACE_SECONDS', 24), \
                patch.object(m, 'VPN_ROUTE_POLL_SECONDS', 10):
            try:
                c.finish_vpn_check(seen)
            finally:
                self.assertFalse(d.taps or d.commands)
                d.app_open.assert_not_called()
        return d

    def test_check_is_independent_of_grant_and_bounded(self):
        for seen, message in ((False, 'No verified'), (True, 'Previously verified')):
            with self.assertRaisesRegex(RuntimeError, message):
                self.check([dict(connected=False, retried=False)] * 3, seen=seen)
        with self.assertRaisesRegex(RuntimeError, 'No verified'):
            self.check([{}, None, dict(connected=True, retried=True)])

    def test_delayed_route_needs_clear_unchanged_application(self):
        probes = [dict(connected=False, retried=False), dict(connected=True, retried=False)]
        d = self.check([*probes, dict(connected=True, retried=False)])
        self.assertEqual((d.now, d.check_v2_connection.call_count, len(d.calls)), (10, 3, 1))
        for changed in (lambda d: d.home, lambda d: d.view(user=12), lambda d: d.view(activity='.AdActivity')):
            with self.assertRaisesRegex(RuntimeError, 'clear app'):
                self.check(probes, screen=changed)

    def test_fast_route_does_not_send_ui_actions_or_reconnect(self):
        d = self.check([dict(connected=True, retried=False)])
        self.assertFalse(d.calls)
        self.assertEqual(d.check_v2_connection.call_count, 1)
