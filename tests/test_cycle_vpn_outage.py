"""Fresh script process per retry, persistent settings per assigned run."""
from unittest import TestCase
from unittest.mock import Mock, patch

from test_home_vpn_route import m


class Outage(TestCase):
    def setUp(self):
        self.config = dict(m.RUN_SETTINGS)
        self.delays = []

    def attempt(self, fault=None, choose=max, *, reject=False):
        d = Mock()
        d.app_package.return_value = "qa.test"
        def configure(**fields):
            if reject and fields.get('interval'):
                raise OSError("no scheduler")
            self.config.update(fields)
            return self.config.copy()
        d.configure_run.side_effect = configure
        cycle = Mock()
        cycle.run.side_effect = fault
        with patch.object(m, "Device", return_value=d), patch.object(m, "Cycle", return_value=cycle), \
                patch.object(m, "configure_resources"), patch.object(m.random, "randint", side_effect=choose):
            if fault is None:
                m.main()
            else:
                with self.assertRaises(SystemExit) as exc:
                    m.main()
                self.assertEqual(exc.exception.code, 75)
        self.delays.append(self.config["interval"])
        return cycle

    def test_jitter_bounds_reset_and_saturation(self):
        for choose, expected in ((min, [45, 90, 180, 240, 240]), (max, [60, 120, 225, 300, 300])):
            self.delays.clear()
            for _ in range(5):
                c = self.attempt(m.VPNRouteUnavailable(), choose)
                c.wait.assert_not_called()
            self.attempt()
            self.assertEqual(self.delays, expected + [0])

    def test_unrelated_failure_resets_only_the_vpn_streak(self):
        self.attempt(m.VPNRouteUnavailable())
        self.attempt(RuntimeError("UI failure")).wait.assert_called_once_with(15, fail_on_target_crash=False)
        self.attempt(m.VPNRouteUnavailable())
        self.assertEqual(self.delays, [60, 0, 60])

    def test_rejected_schedule_retains_bounded_fallback(self):
        self.attempt(m.VPNRouteUnavailable(), reject=True).wait.assert_called_once_with(
            15, fail_on_target_crash=False)
        self.assertEqual(self.delays, [0])

    def test_custom_run_with_nonzero_base_keeps_its_interval(self):
        with patch.dict(m.RUN_SETTINGS, interval=60):
            self.config['interval'] = 60
            self.attempt(m.VPNRouteUnavailable()).wait.assert_called_once()
            self.attempt()
            self.assertEqual(self.delays, [60, 60])

    def test_unknown_interval_is_preserved(self):
        self.config['interval'] = 137
        self.attempt(m.VPNRouteUnavailable()).wait.assert_called_once()
        self.assertEqual(self.delays, [137])

    def test_failed_or_ambiguous_checks_never_count_as_success(self):
        from test_route_recheck import FinalRouteSession, DOWN
        for seen in [True, False]:
            d = FinalRouteSession([(0, DOWN)] * 5)
            with patch.object(m, 'time', d), self.assertRaises(m.VPNRouteUnavailable):
                m.Cycle(d, 'qa.test').finish_vpn_check(seen)
