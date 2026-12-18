"""Offline VPN readiness for the editable shared test workflow."""
from unittest import TestCase
from unittest.mock import patch

from test_qa_interstitial import MAIN, NATIVE, Replay, interstitial, m


class Session(Replay):
    def __init__(self, *, state='ACTIVATE_VPN: allow; time=+2m ago', error='ui_reader_epoch_unreadable'):
        super().__init__()
        self.calls, self.commands = [], []
        self.state, self.error = state, error
        self.screen = dict(MAIN, focus_observation={
            'schema': 'xenoid.wm-focus-observation/v1', 'exact_match': True, 'geometry_match': True,
            'display_id': 0, 'token': 'a123', 'user': 0, 'package': MAIN['package'],
            'component': MAIN['component'], 'elapsed_seconds': 0.0, 'hierarchy_state': 'available'})

    def inspect_window(self, **options):
        self.calls.append(options.get('reader'))
        if self.error and self.calls[-1] != 'legacy':
            raise RuntimeError('Android UI inspection failed: ' + self.error)
        return self.screen

    def adb(self, args):
        self.commands.append(args)
        if isinstance(self.state, Exception):
            raise self.state
        return self.state


class ReadinessTests(TestCase):
    def run_ready(self, device):
        with patch.object(m, 'time', device), patch.object(m, 'VPN_READY_SECONDS', 8):
            m.Cycle(device, MAIN['package']).approve_vpn(ads=False)

    def test_existing_grant_requires_no_input_with_either_reader(self):
        for error in ('ui_reader_timeout', 'ui_reader_epoch_unreadable', 'stock_dump_no_xml', None):
            d = Session(error=error)
            self.run_ready(d)
            self.assertEqual(d.calls, [None, 'legacy'] if error else [None])
            self.assertEqual(d.commands, [['shell', 'appops', 'get', '--user', '0', 'qa.test', 'ACTIVATE_VPN']])
            self.assertFalse(d.taps)

    def test_runtime_changes_and_unconfirmed_cleanup_do_not_switch_readers(self):
        for error in ('ui_reader_runtime_changed', 'ui_reader_cleanup_unconfirmed', 'ui_reader_stopping'):
            d = Session(error=error)
            with self.assertRaisesRegex(RuntimeError, 'No readable'):
                self.run_ready(d)
            self.assertNotIn('legacy', d.calls)
            self.assertFalse(d.commands or d.taps)

    def test_one_stock_check_cannot_act_or_relax_window_ownership(self):
        for change in (dict(stable=False), dict(truncated=True), dict(package='foreign'),
                       dict(package=m.VPN_PACKAGE, controls=[dict(NATIVE, resource_id='android:id/button1')]),
                       dict(controls=[dict(NATIVE, content_desc='Refreshing server list')]),
                       dict(focus_observation={}), dict(controls=interstitial(NATIVE)['controls'], package='foreign')):
            d = Session()
            d.screen.update(change)
            with self.assertRaisesRegex(RuntimeError, 'No readable|server list loading'):
                self.run_ready(d)
            self.assertEqual(d.calls.count('legacy'), 1)
            self.assertFalse(d.commands or d.taps)

    def test_incomplete_or_wrong_user_proof_is_rejected(self):
        for proof in (dict(user=10), dict(geometry_match=False), dict(hierarchy_state='partial_application_root_missing')):
            d = Session()
            d.screen['focus_observation'].update(proof)
            with self.assertRaisesRegex(RuntimeError, 'No readable'):
                self.run_ready(d)
            self.assertFalse(d.commands or d.taps)

    def test_error_denial_and_malformed_replies_do_not_establish_a_grant(self):
        for state in ('ACTIVATE_VPN: deny', 'NOT_ACTIVATE_VPN: allow', 'ACTIVATE_VPN: allow\nACTIVATE_VPN: ignore',
                      'No operations.', RuntimeError('unavailable')):
            d = Session(state=state, error=None)
            message = 'could not be read' if isinstance(state, Exception) else 'was not confirmed'
            with self.assertRaisesRegex(RuntimeError, message):
                self.run_ready(d)
            self.assertFalse(d.taps)


class CoveredInterstitialTests(TestCase):
    def setUp(self):
        from test_qa_interstitial import GENERIC
        from test_cycle_ad_windows import W_AD
        self.d = Session(error=None)
        self.d.screen.update(interstitial(dict(GENERIC), NATIVE, dict(
            GENERIC, class_name='android.view.View', bounds=[65, 0, 1018, 1903], content_desc='Open')))
        self.d.screen.update(navigation_controls=W_AD['navigation_controls'],
                             native_navigation_observation='xenoid-native-navigation/v1:fixture')
        self.d.screen['focus_observation'].update(component=self.d.screen['component'],
                                                  active_application_windows=1)
        self.cycle = m.Cycle(self.d, MAIN['package'])
        self.actions = []

        def back(offer, action):
            self.actions.append((offer, action))
            return dict(official_backend='xenoid_native', action=action, input_sent=True, handled=True)
        self.d.click_window_action = back

    def test_overlap_only_allows_once_verified_navigation_after_grace(self):
        with patch.object(m, 'time', self.d):
            screen = self.cycle.observe()
            self.assertIsNone(self.cycle.ad_close_control(screen))
            self.assertTrue(self.cycle.covered_interstitial_close(screen))
            self.assertFalse(self.cycle.service_missing_ad_close(screen))
            self.assertFalse(self.actions)
            self.d.sleep(m.AD_MISSING_CLOSE_BACK_SECONDS)
            self.assertTrue(self.cycle.service_missing_ad_close(self.cycle.observe()))
            self.d.sleep(m.AD_MISSING_CLOSE_BACK_SECONDS)
            self.assertFalse(self.cycle.service_missing_ad_close(self.cycle.observe()))
            self.assertEqual(self.actions, [({'observation': self.d.screen['native_navigation_observation']}, 'back')])
            self.assertFalse(self.d.taps)

    def test_text_only_close_and_occluded_skip_never_receive_a_tap(self):
        from test_qa_interstitial import GENERIC
        label = dict(GENERIC, class_name='android.widget.TextView', content_desc='', text='Close',
                     bounds=[273, 2121, 370, 2160], clickable=False)
        skip = dict(GENERIC, content_desc='Skip', bounds=[955, 57, 1023, 126])
        other = dict(GENERIC, class_name='android.view.View', content_desc='Open', bounds=[28, 28, 1052, 1052])
        for items in ([label], [skip, other]):
            cycle = m.Cycle(self.d, MAIN['package'])
            self.actions.clear()
            self.d.screen.update(controls=items)
            with patch.object(m, 'time', self.d):
                screen = cycle.observe()
                self.assertIsNone(cycle.ad_close_control(screen))
                self.assertFalse(cycle.close_ad_control(screen, items[0]))
                self.assertTrue(cycle.covered_interstitial_close(screen))
                self.assertFalse(cycle.service_missing_ad_close(screen))
                self.d.sleep(m.AD_MISSING_CLOSE_BACK_SECONDS)
                self.assertTrue(cycle.service_missing_ad_close(cycle.observe()))
                self.assertEqual(len(self.actions), 1)
                self.assertFalse(self.d.taps)
        for items in ([label, label], [dict(label, window_focused=False)], [skip],
                      [dict(label, text='Continue')], [skip, dict(other, window_id=4)]):
            self.assertFalse(cycle.covered_interstitial_close(dict(self.d.screen, controls=items)))

    def test_countdown_blocks_navigation_when_label_has_no_action(self):
        from test_qa_interstitial import GENERIC
        label = dict(GENERIC, class_name='android.widget.TextView', clickable=False)
        timer = dict(label, content_desc='Close in 30 seconds')
        self.d.screen.update(controls=[label, timer])
        with patch.object(m, 'time', self.d):
            self.assertFalse(self.cycle.service_missing_ad_close(self.cycle.observe()))
            self.d.sleep(m.AD_MISSING_CLOSE_BACK_SECONDS)
            timer['content_desc'] = 'Close in 15 seconds'
            self.assertFalse(self.cycle.service_missing_ad_close(self.cycle.observe()))
            self.assertTrue(self.cycle.ad_progress_blocked)
            self.assertFalse(self.d.taps or self.actions)

    def test_no_navigation_with_missing_evidence(self):
        for change in (dict(active_application_windows=2), dict(geometry_match=False), dict(user=12)):
            proof = self.d.screen['focus_observation']
            window = dict(self.d.screen, focus_observation={**proof, **change})
            self.assertFalse(self.cycle.covered_interstitial_close(window))
        for change in (dict(truncated=True), dict(package='unassigned'), dict(controls=[NATIVE, NATIVE])):
            self.assertFalse(self.cycle.covered_interstitial_close(dict(self.d.screen, **change)))
        self.assertFalse(self.actions or self.d.taps)


class FullWorkflowTests(TestCase):
    def test_missing_consent_ends_run_without_retry_or_app_work(self):
        from test_vpn_cycle import Clock, FakeDevice
        for reply in ("No operations.", "ACTIVATE_VPN: default", "ACTIVATE_VPN: deny",
                      "ACTIVATE_VPN: ignore", "No operations.\nDefault mode: ignore"):
            with self.subTest(reply=reply):
                device = FakeDevice(Clock())
                original = device.adb
                def adb(args):
                    return reply if args[-1] == "ACTIVATE_VPN" else original(args)
                with patch.object(device, "adb", side_effect=adb), patch.object(m, "configure_resources"), \
                        patch.object(m.time, "sleep") as pause, self.assertRaises(SystemExit) as exit_code:
                    m.run_attempt(device)
                self.assertEqual(exit_code.exception.code, 78)
                pause.assert_not_called()
                self.assertTrue(any(e[0] == "log" and "QA blocked" in e[2] for e in device.trace))
                self.assertFalse(any(e[0] in {"open", "clear", "tap", "close"} for e in device.trace))

    def test_unreadable_preflight_is_still_retryable(self):
        from test_vpn_cycle import Clock, FakeDevice
        for reply in ("", "unexpected", "ACTIVATE_VPN: allow\nACTIVATE_VPN: deny",
                      RuntimeError("unavailable"), RuntimeError("")):
            with self.subTest(reply=reply):
                device = FakeDevice(Clock())
                original = device.adb
                def adb(args):
                    if args[-1] != "ACTIVATE_VPN":
                        return original(args)
                    if isinstance(reply, Exception):
                        raise reply
                    return reply
                with patch.object(device, "adb", side_effect=adb), patch.object(m, "configure_resources"), \
                        patch.object(m.time, "sleep"), self.assertRaises(SystemExit) as exit_code:
                    m.run_attempt(device)
                self.assertEqual(exit_code.exception.code, 75)
                self.assertFalse(any(e[0] in {"open", "clear", "tap", "close"} for e in device.trace))

    def test_no_launch_or_cleanup_when_existing_grant_is_missing(self):
        from test_vpn_cycle import Clock, FakeDevice
        device = FakeDevice(Clock())
        with self.assertRaisesRegex(RuntimeError, 'existing Android grant'):
            m.Cycle(device, device.package).run()
        self.assertEqual([e[0] for e in device.trace], ['configure', 'adb'])
        self.assertEqual(device.trace[-1][2], ['shell', 'appops', 'get', '--user', '0',
                                               device.package, 'ACTIVATE_VPN'])

    def test_grant_lost_after_preflight_does_not_authorize_system_input(self):
        d = Session(error=None)
        d.screen.update(package=m.VPN_PACKAGE, controls=[dict(NATIVE, resource_id='android:id/button1')])
        with self.assertRaisesRegex(RuntimeError, 'Android VPN consent required'):
            m.Cycle(d, MAIN['package']).approve_vpn(ads=False)
        self.assertFalse(d.taps or d.commands)

    def test_existing_grant_dwell_duplicate_close_and_clean_return(self):
        from test_vpn_cycle import Clock, FakeDevice, control, window
        from test_qa_interstitial import GENERIC

        class TestApp(FakeDevice):
            def check_v2_connection(self):
                self.trace.append(('route', self.clock.now, self.state))
                return {'connected': True, 'retried': False}

            def app_open(self):
                super().app_open()
                self.state = 'ready'

            def inspect_window(self, **opts):
                if self.state == 'ready':
                    return window('MainActivity', [control('Connect', box=(400, 400, 600, 600))])
                if self.state == 'ad':
                    ad = interstitial(GENERIC, NATIVE)
                    return {**ad, 'package': self.package, 'component': self.package + '/.AdActivity',
                            'controls': [dict(c, package=self.package) for c in ad['controls']]}
                return window('MainActivity', [control('Connected')])

            def tap(self, x, y):
                self.trace.append(('tap', self.clock.now, self.state, x, y))
                self.state = {'ready': 'ad', 'ad': 'connected'}[self.state]

        clock = Clock()
        device = TestApp(clock)
        device.allowed = True
        with patch.object(m, 'time', clock), patch.object(m, 'REGENERATE_ENABLED', False), \
                patch.object(m.random, 'randint', return_value=94):
            m.Cycle(device, device.package).run()
        taps = [e for e in device.trace if e[0] == 'tap']
        self.assertEqual([e[2:] for e in taps], [('ready', 500, 500), ('ad', 988, 91)])
        self.assertGreaterEqual(taps[1][1] - taps[0][1], 94)
        self.assertEqual(len([e for e in device.trace if e[0] == 'clear']), 1)
        self.assertEqual([e[2] for e in device.trace if e[0] == 'route'], ['ad', 'connected'])
        self.assertEqual(sum(e[0] == 'adb' and e[2][-1] == 'ACTIVATE_VPN' for e in device.trace), 2)
        self.assertTrue(any(e[0] == 'log' and 'completed successfully' in e[2] for e in device.trace))

    def test_slow_background_read_does_not_authorize_an_expired_close(self):
        for window, returned in [(interstitial(NATIVE), False), (MAIN, True)]:
            d = Replay((50, window), (49, MAIN))
            with patch.object(m, 'time', d):
                cycle = m.Cycle(d, MAIN['package'])
                if returned:
                    self.assertEqual(cycle.prepare_screen(40), MAIN)
                else:
                    with self.assertRaisesRegex(RuntimeError, 'unobstructed foreground'):
                        cycle.prepare_screen(40)
            self.assertFalse(d.taps)


class RecoveryTests(TestCase):
    def test_only_one_explicit_generic_close_can_use_covered_recovery(self):
        from test_qa_interstitial import GENERIC
        d = Session(error=None)
        btn = dict(GENERIC, class_name='android.widget.Button')
        overlay = dict(GENERIC, class_name='android.view.View', bounds=[28, 28, 1052, 1052], content_desc='Open')
        d.screen.update(interstitial(btn, overlay))
        d.screen['focus_observation'].update(component=d.screen['component'], active_application_windows=1)
        cycle = m.Cycle(d, MAIN['package'])
        self.assertIsNone(cycle.ad_close_control(d.screen))
        self.assertTrue(cycle.covered_interstitial_close(d.screen))
        for controls in ([btn, btn, overlay], [dict(btn, text='Install'), overlay], [btn],
                         [dict(btn, content_desc='Dismiss'), overlay], [btn, dict(overlay, window_id=14)]):
            self.assertFalse(cycle.covered_interstitial_close(dict(d.screen, controls=controls)))
        self.assertFalse(d.taps)

    def test_failed_pre_input_inspection_consumes_the_offer(self):
        from test_cycle_ad_windows import W_AD
        for message in ('Navigation reader verification failed: ui_reader_timeout',
                        'Display configuration transport timed out'):
            d = Session(error=None)
            d.screen.update(navigation_controls=W_AD['navigation_controls'],
                            native_navigation_observation='xenoid-native-navigation/v1:fixture')
            cycle = m.Cycle(d, MAIN['package'])
            calls = []

            def timeout(offer, action):
                calls.append(offer['observation'])
                if len(calls) == 1:
                    raise RuntimeError(message)
                return dict(official_backend='xenoid_native', action=action, input_sent=True, handled=True)
            d.click_window_action = timeout
            window = cycle.observe()
            self.assertFalse(cycle.tap_observed_navigation(window, 'test'))
            self.assertFalse(cycle.tap_observed_navigation(window, 'test'))
            self.assertFalse(cycle.tap_observed_navigation(cycle.observe(), 'test'))
            self.assertEqual(len(calls), 1)
            d.screen.update(native_navigation_observation='xenoid-native-navigation/v1:fresh')
            self.assertTrue(cycle.tap_observed_navigation(cycle.observe(), 'test'))
            self.assertEqual(len(set(calls)), 2)
            self.assertFalse(d.taps)

    def test_unknown_navigation_outcomes_propagate(self):
        from test_cycle_ad_windows import W_AD
        d = Session(error=None)
        d.screen.update(navigation_controls=W_AD['navigation_controls'],
                        native_navigation_observation='xenoid-native-navigation/v1:fixture')
        cycle = m.Cycle(d, MAIN['package'])
        for message in ('input acknowledgement lost', 'Display configuration transport timed out after input',
                        'Error: Display configuration transport timed out',
                        'Navigation reader verification failed: ui_reader_cleanup_unconfirmed',
                        'Navigation reader verification failed: ui_reader_epoch_unreadable'):
            def fail(*args):
                raise RuntimeError(message)
            d.click_window_action = fail
            with self.assertRaises(RuntimeError) as err:
                cycle.tap_observed_navigation(cycle.observe(), 'test')
            self.assertEqual(str(err.exception), message)
        self.assertFalse(d.taps)

    def test_null_focus_reopens_only_the_assigned_task_once_without_input(self):
        for focus, expected in [('mCurrentFocus=null\nmFocusedApp=ActivityRecord{ab u0 com.android.permissioncontroller/.Grant t5}', 1),
                                ('mCurrentFocus=null\nmFocusedApp=ActivityRecord{ab u1 com.android.permissioncontroller/.Grant t5}', 0),
                                ('mCurrentFocus=null\nmFocusedApp=ActivityRecord{ab u0 com.other/.Other t5}', 0),
                                ('mCurrentFocus=Window{ab u0 com.other/.Other}', 0)]:
            d = Session(error='stock_dump_no_xml')
            launches = []
            d.adb = lambda args: focus
            d.app_open = lambda: launches.append(True)
            with patch.object(m, 'time', d), self.assertRaisesRegex(RuntimeError, 'unobstructed foreground'):
                m.Cycle(d, MAIN['package']).prepare_screen(48, blocking_ads_only=True)
            self.assertEqual(len(launches), expected)
            self.assertFalse(d.taps)

    def test_home_requires_fresh_return_and_permission_readback(self):
        d = Session(error=None)
        home = dict(d.screen, package='home.qa', component='home.qa/.Launcher')
        home['focus_observation'] = dict(home['focus_observation'], package=home['package'], component=home['component'])
        launches = []
        d.app_open = lambda: launches.append(True)
        d.check_v2_connection = lambda: dict(connected=True, retried=False)
        d.inspect_window = lambda **kwargs: d.screen if launches else home
        c = m.Cycle(d, MAIN['package'])
        c.home_checked, c.home_component = True, 'home.qa/home.qa.Launcher'
        with patch.object(m, 'time', d), patch.object(m, 'VPN_READY_SECONDS', 8):
            c.approve_vpn(ads=False)
        self.assertEqual(len(launches), 1)
        self.assertEqual(len(d.commands), 1)
        self.assertFalse(d.taps)
