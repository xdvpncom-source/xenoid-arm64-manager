"""Offline regression tests for final, read-only VPN route verification."""
from unittest import TestCase
from unittest.mock import Mock, patch

from test_home_vpn_route import ReturnedSession, m

UP = dict(connected=True, retried=False)
DOWN = dict(connected=False, retried=False)


class FinalRouteSession(ReturnedSession):
    """Script the duration and result of each SDK call on a virtual clock."""

    def __init__(self, routes):
        super().__init__()
        self.routes = iter(routes)
        self.windows = []
        self.events = []
        self.check_v2_connection.side_effect = self.next_route
        self.click_window_action = Mock(side_effect=AssertionError('unexpected input'))

    def next_route(self):
        self.events.append(('route', self.now))
        seconds, receipt = next(self.routes)
        self.sleep(seconds)
        return receipt

    def inspect_window(self, **options):
        self.events.append(('view', self.now))
        seconds, view = self.windows.pop(0)
        self.sleep(seconds)
        if isinstance(view, Exception):
            raise view
        return view


class RouteRecheckTests(TestCase):
    def verify(self, d, seen=False):
        cycle = m.Cycle(d, 'qa.test')
        with patch.object(m, 'time', d):
            try:
                cycle.finish_vpn_check(seen)
            finally:
                self.assertFalse(d.taps or d.commands)
                d.click_window_action.assert_not_called()
                d.app_open.assert_not_called()

    def test_first_probe_success_has_no_additional_reads(self):
        d = FinalRouteSession([(0, UP)])
        self.verify(d)
        self.assertEqual(d.events, [('route', 0)])

    def test_valid_recovery_can_finish_past_original_route_deadline(self):
        # The fifth route sample returns at t=44. Only the readback has 15s more.
        d = FinalRouteSession([(0, DOWN)] * 4 + [(4, UP), (2, UP)])
        d.windows = [(8, d.screen)]
        self.verify(d)
        self.assertEqual(d.events, [('route', t) for t in (0, 10, 20, 30, 40)] +
                         [('view', 44), ('route', 52)])
        self.assertEqual(d.now, 54)

    def test_initial_probe_budget_remains_45_seconds(self):
        for seen in (False, True):
            for receipt in (DOWN, None, {}, dict(connected=1, retried=False), dict(connected=True, retried=True)):
                with self.subTest(seen=seen, receipt=receipt):
                    d = FinalRouteSession([(0, receipt)] * 5)
                    with self.assertRaisesRegex(RuntimeError, 'Previously verified' if seen else 'No verified'):
                        self.verify(d, seen)
                    self.assertEqual(d.now, 45)
                    self.assertEqual(d.events, [('route', t) for t in (0, 10, 20, 30, 40)])

    def test_first_positive_reply_at_or_after_deadline_is_too_late(self):
        for delay in (5, 6):
            with self.subTest(delay=delay):
                d = FinalRouteSession([(0, DOWN)] * 4 + [(delay, UP)])
                with self.assertRaises(RuntimeError):
                    self.verify(d)
                self.assertEqual(d.events[-1], ('route', 40))

    def test_transient_reader_timeout_retries_only_the_observation(self):
        d = FinalRouteSession([(0, DOWN)] * 4 + [(0, UP), (0, UP)])
        d.windows = [(6, RuntimeError('Android UI inspection failed: ui_reader_timeout')),
                     (2, d.screen)]
        self.verify(d)
        self.assertEqual([k for k, t in d.events[-3:]], ['view', 'view', 'route'])
        self.assertGreater(d.events[-2][1], 46)
        self.assertLess(d.now, 55)

    def test_repeated_empty_reads_do_not_reset_the_confirmation_deadline(self):
        d = FinalRouteSession([(0, DOWN), (0, UP)])
        d.windows = [(0, RuntimeError('Android UI inspection failed: stock_dump_no_xml'))] * 2
        with self.assertRaises(RuntimeError):
            self.verify(d)
        reads = [t for k, t in d.events if k == 'view']
        self.assertEqual(reads, [10, 11])
        self.assertEqual(d.check_v2_connection.call_count, 2)

    def test_slow_timeout_cannot_restart_the_confirmation_deadline(self):
        d = FinalRouteSession([(0, DOWN), (0, UP)])
        d.windows = [(13, RuntimeError('Android UI inspection failed: ui_reader_timeout')), (1, d.screen)]
        with self.assertRaises(RuntimeError):
            self.verify(d)
        self.assertEqual(d.events, [('route', 0), ('route', 10), ('view', 10), ('view', 24)])

    def test_explicit_foreground_or_focus_conflict_is_terminal(self):
        for case in ('foreign', 'HOME', 'user', 'geometry', 'focus', 'partial', 'truncated',
                     'consent', 'loading', 'unstable', 'changed'):
            with self.subTest(case=case):
                d = FinalRouteSession([(0, DOWN), (0, UP)])
                invalid = {
                    'foreign': d.view('other.qa'),
                    'HOME': d.home,
                    'user': d.view(user=12),
                    'geometry': d.view(geometry_match=False),
                    'focus': d.view(exact_match=False),
                    'partial': d.view(hierarchy_state='partial_application_root_missing'),
                    'truncated': dict(d.screen, truncated=True),
                    'consent': d.view(m.VPN_PACKAGE, '.ConfirmDialog', 'OK'),
                    'loading': d.view(label='Refreshing server list'),
                    'unstable': dict(d.screen, stable=False),
                    'changed': RuntimeError('Android UI inspection failed: runtime_changed'),
                }[case]
                d.windows = [(0, invalid), (0, d.screen)]
                with self.assertRaises(RuntimeError):
                    self.verify(d)
                self.assertEqual(d.events, [('route', 0), ('route', 10), ('view', 10)])

    def test_late_view_does_not_authorize_another_probe(self):
        for duration in (15, 16):
            with self.subTest(duration=duration):
                d = FinalRouteSession([(0, DOWN), (0, UP)])
                d.windows = [(duration, d.screen)]
                with self.assertRaises(RuntimeError):
                    self.verify(d)
                self.assertEqual(d.events, [('route', 0), ('route', 10), ('view', 10)])

    def test_recheck_must_be_timely_and_still_prove_the_owned_route(self):
        for seconds, receipt in ((0, DOWN), (0, None), (0, {}), (0, dict(connected=True, retried=True)),
                                 (0, dict(connected=1, retried=False)), (4, UP)):
            with self.subTest(seconds=seconds, receipt=receipt):
                d = FinalRouteSession([(0, DOWN), (0, UP), (seconds, receipt)])
                d.windows = [(12, d.screen)]
                with self.assertRaises(RuntimeError):
                    self.verify(d, seen=True)
                self.assertEqual(d.events, [('route', 0), ('route', 10), ('view', 10), ('route', 22)])
