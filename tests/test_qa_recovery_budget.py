"""Replays of the editable test script with fake clocks and no real UI or network."""
from unittest import TestCase
from unittest.mock import patch, Mock

from test_home_vpn_route import ReturnedSession
from test_qa_interstitial import GENERIC, MAIN, interstitial, m
from test_qa_vpn_readiness import Session
from test_cycle_ad_windows import W_AD


def screen(d, *buttons):
    view = interstitial(*buttons)
    focus = dict(d.screen['focus_observation'], component=view['component'],
                 basis='independent_wm_focus_pair', elapsed_seconds=17, active_application_windows=1)
    return dict(view, focus_observation=focus, navigation_controls=W_AD['navigation_controls'],
                native_navigation_observation='xenoid-native-navigation/v1:fixture')


class RecoveryBudget(TestCase):
    def simulate(self, failures, exception, *, phase='dismiss_ads', grant=18):
        d = Session(error=None)
        cycle = m.Cycle(d, MAIN['package'])
        cycle.post_connect_dwell_complete = True
        offers, completions = [], []

        def observe(**options):
            if completions:
                return d.screen
            ad = screen(d)
            ad['native_navigation_observation'] += str(len(offers))
            return ad

        def handle(arg, action):
            self.assertEqual(action, 'back')
            self.assertNotIn(arg['observation'], offers)
            offers.append(arg['observation'])
            d.sleep(5)
            if len(offers) <= failures:
                if isinstance(exception, str):
                    raise RuntimeError(exception)
                return exception
            completions.append(action)
            return dict(official_backend='xenoid_native', action=action, input_sent=True, handled=True)

        d.inspect_window, d.click_window_action = observe, handle
        with patch.object(m, 'time', d), patch.object(m, 'AD_READY_SECONDS', 18), \
                patch.object(m, 'AD_READ_RESERVE_SECONDS', grant), patch.object(m.random, 'uniform', return_value=5):
            work = cycle.dismiss_ads if phase == 'dismiss_ads' else lambda: cycle.prepare_screen(18)
            if failures >= 5:
                with self.assertRaises(RuntimeError):
                    work()
            else:
                work()
        self.assertFalse(d.taps)
        return cycle, offers, completions, d.now

    def test_pre_input_failures_get_new_offers_and_no_additional_back(self):
        for phase in ('dismiss_ads', 'prepare_screen'):
            for outcome in ('Display configuration timed out', 'Display configuration transport timed out',
                            'Navigation reader verification failed: ui_reader_timeout',
                            dict(official_backend='xenoid_native', action='back', input_sent=False,
                                 handled=False, reason='navigation_reader_epoch_unreadable')):
                with self.subTest(phase=phase, outcome=outcome):
                    cycle, offers, ok, _ = self.simulate(2, outcome, phase=phase)
                    self.assertEqual(len(offers), 3)
                    self.assertEqual(ok, ['back'])
                    self.assertEqual(cycle.ad_diagnostic['pre_input_failures'], 2)
                    self.assertEqual(cycle.ad_diagnostic['reserve_seconds'], 18)

    def test_repeated_expiry_has_a_hard_upper_bound(self):
        for grant in (0, 7, 18):
            cycle, offers, ok, duration = self.simulate(99, 'Display configuration timed out', grant=grant)
            self.assertFalse(ok)
            self.assertTrue(offers)
            self.assertLessEqual(duration, 18 + grant + 5)
            self.assertLessEqual(cycle.ad_diagnostic.get('reserve_seconds', 0), grant)

    def test_lost_or_inconsistent_acknowledgement_never_uses_reserve(self):
        for outcome in ('Display configuration timed out after input', 'ui_reader_cleanup_unconfirmed',
                        dict(official_backend='xenoid_native', action='back', input_sent=True, handled=False),
                        dict(official_backend='xenoid_native', action='back', handled=False)):
            with self.assertRaises(RuntimeError):
                self.simulate(2, outcome)

    def test_non_interactive_overlay_vetoes_tap_but_not_verified_back(self):
        d = Session(error=None)
        conflict = dict(GENERIC, class_name='android.view.View', clickable=False,
                        content_desc='Open', bounds=[0, 55, 1080, 2220])
        btn = dict(GENERIC, bounds=[987, 28, 1052, 97])
        d.screen = screen(d, btn, conflict)
        d.click_window_action = Mock(return_value=dict(official_backend='xenoid_native', action='back',
                                                        input_sent=True, handled=True))
        c = m.Cycle(d, 'qa.test')
        with patch.object(m, 'time', d):
            view = c.observe()
            self.assertIsNone(c.ad_close_control(view))
            self.assertTrue(c.service_missing_ad_close(view))
            self.assertFalse(c.service_missing_ad_close(c.observe()))
        d.click_window_action.assert_called_once()
        self.assertFalse(d.taps)
        for changes in (dict(window_id=6), dict(package='elsewhere'), dict(window_active=False),
                        dict(window_focused=False), dict(content_desc='')):
            self.assertFalse(c.covered_interstitial_close(screen(d, btn, dict(conflict, **changes))))

    def test_still_present_exhausted_target_cannot_receive_another_tap(self):
        d = Session(error=None)
        c = m.Cycle(d, 'qa.test')
        ad = screen(d, GENERIC)
        self.assertFalse(c.covered_interstitial_close(ad))
        c.ad_close_attempts[c.ad_attempt_key(ad, GENERIC)] = m.AD_SAME_TARGET_ATTEMPT_LIMIT
        self.assertIsNone(c.ad_close_control(ad))
        self.assertTrue(c.covered_interstitial_close(ad))
        self.assertFalse(c.covered_interstitial_close(screen(d, GENERIC, dict(GENERIC, bounds=[0, 0, 42, 42]))))
        self.assertFalse(d.taps)

    def test_post_dwell_home_needs_confirmed_route_and_fresh_clearance(self):
        for route in (True, False):
            d = ReturnedSession()
            d.views = [d.home, d.screen]
            d.check_v2_connection.return_value = dict(connected=route, retried=False)
            c = m.Cycle(d, 'qa.test')
            c.post_connect_dwell_complete = c.home_checked = True
            c.home_component = 'home.qa/home.qa.Launcher'
            with patch.object(m, 'time', d), patch.object(m, 'AD_READY_SECONDS', 12):
                if route:
                    c.dismiss_ads()
                    self.assertGreaterEqual(len(d.calls), 4)
                else:
                    with self.assertRaises(RuntimeError):
                        c.dismiss_ads()
            d.app_open.assert_called_once_with()
            self.assertFalse(d.taps)

    def test_external_task_requires_proven_recent_origin_on_same_display_and_user(self):
        d = ReturnedSession()
        c = m.Cycle(d, 'qa.test')
        c.home_checked = True
        browser = d.view('org.chromium.webview_shell', '.WebViewBrowserActivity')
        with patch.object(m, 'time', d):
            self.assertFalse(c.check_dwell_return(browser, 10))
            c.post_connect_dwell_complete = True
            self.assertFalse(c.check_dwell_return(browser, 10))
            self.assertFalse(c.check_dwell_return(screen(d), 10))
            self.assertFalse(c.check_dwell_return(d.view('other.qa', '.Browser'), 10))
            self.assertFalse(c.check_dwell_return(d.view('org.chromium.webview_shell', '.Other'), 10))
            self.assertFalse(c.check_dwell_return(d.view('org.chromium.webview_shell', '.WebViewBrowserActivity', user=10), 10))
            d.sleep(m.AD_LANDING_PROVENANCE_SECONDS + 1)
            self.assertFalse(c.check_dwell_return(browser, 200))
            self.assertFalse(c.check_dwell_return(screen(d), 200))
            self.assertTrue(c.check_dwell_return(browser, 200))
            self.assertFalse(c.check_dwell_return(browser, 200))
        d.app_open.assert_called_once_with()
        self.assertFalse(d.taps)

    def test_attaching_webview_keeps_reader_and_waits_for_complete_hierarchy(self):
        d = ReturnedSession()
        d.views = [d.view(hierarchy_state='partial_application_root_missing'), d.screen]
        with patch.object(m, 'time', d):
            m.Cycle(d, 'qa.test').approve_vpn(ads=False)
        self.assertEqual(d.calls, [None, None])
        self.assertEqual(len(d.commands), 1)
        self.assertFalse(d.taps)


class NestedCloseLabelTests(TestCase):
    def setUp(self):
        self.d = Session(error=None)
        self.outer = dict(GENERIC, class_name="android.view.View", bounds=[91, 1664, 987, 1779])
        self.inner = dict(GENERIC, class_name="android.widget.TextView", clickable=False,
                          text="Close", content_desc="", bounds=[126, 1708, 958, 1750])
        self.cycle = m.Cycle(self.d, MAIN["package"])

    def test_one_system_back_for_paired_caption_neither_node_tapped(self):
        for nodes in ((self.outer, self.inner), (self.inner, self.outer)):
            self.d.screen = screen(self.d, *nodes)
            self.d.click_window_action = Mock(return_value=dict(official_backend="xenoid_native",
                                                              action="back", input_sent=True, handled=True))
            cycle = m.Cycle(self.d, MAIN["package"])
            with patch.object(m, "time", self.d):
                view = cycle.observe()
                self.assertIsNone(cycle.ad_close_control(view))
                self.assertTrue(cycle.covered_interstitial_close(view))
                self.assertTrue(cycle.service_missing_ad_close(view))
                self.d.sleep(20)
                self.assertFalse(cycle.service_missing_ad_close(cycle.observe()))
            self.d.click_window_action.assert_called_once_with(
                {"observation": view["native_navigation_observation"]}, "back")
            self.assertFalse(self.d.taps)

    def test_ambiguous_controls_and_unrelated_owners_cannot_request_back(self):
        for changes in (dict(window_focused=False), dict(window_id=99), dict(display_id=1),
                        dict(package='other.app'), dict(clickable=True), dict(content_desc='Install'),
                        dict(bounds=[10, 1708, 958, 1750]), dict(window_type='TYPE_SYSTEM')):
            with self.subTest(changes=changes):
                view = screen(self.d, self.outer, dict(self.inner, **changes))
                self.assertFalse(self.cycle.nested_close_label(view))
        self.assertFalse(self.cycle.nested_close_label(screen(self.d, self.outer, self.inner, GENERIC)))
        self.assertFalse(self.cycle.covered_interstitial_close(dict(screen(self.d, self.outer, self.inner), truncated=True)))

    def test_countdown_and_initial_grace_are_mandatory(self):
        with patch.object(m, 'time', self.d):
            view = screen(self.d, self.outer, self.inner)
            view["focus_observation"]["elapsed_seconds"] = 0
            self.assertFalse(self.cycle.service_missing_ad_close(view))
            self.d.sleep(16)
            timer = dict(self.inner, text="Close in 10 seconds")
            self.assertFalse(self.cycle.service_missing_ad_close(screen(self.d, self.outer, self.inner, timer)))
            self.assertEqual(self.cycle.missing_close_reason, "ad_countdown_or_progress_wait")
            self.assertFalse(self.d.taps)
