"""One retryable deadline per app attempt, without a second panel interval."""
import signal
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from test_home_vpn_route import m


class Outage(TestCase):
    def attempt(self, action):
        d = Mock()
        d.app_package.return_value = 'qa.test'
        c = Mock()
        c.run.side_effect = action
        prior = signal.getsignal(signal.SIGALRM)
        with patch.object(m, 'Device', return_value=d), patch.object(m, 'Cycle', return_value=c), \
                patch.object(m, 'configure_resources'):
            if action is None:
                m.main()
            else:
                with self.assertRaises(SystemExit) as exc:
                    m.main()
                self.assertEqual(exc.exception.code, 75)
        self.assertEqual(signal.getsignal(signal.SIGALRM), prior)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL)[0], 0)
        self.assertFalse(any('interval' in call.kwargs for call in d.configure_run.call_args_list))
        c.wait.assert_not_called()
        return d

    def test_idle_sdk_call_is_interrupted_and_subsequent_attempt_can_run(self):
        def stuck():
            try:
                time.sleep(2)
            except Exception:
                self.fail('UI handlers swallowed the deadline')
        with patch.object(m, 'ATTEMPT_TIMEOUT_SECONDS', 0.045):
            start = time.monotonic()
            d = self.attempt(stuck)
            self.assertLess(time.monotonic() - start, 1)
            self.assertIn('deadline reached', str(d.log.call_args_list))
        self.attempt(None)

    def test_no_terminal_worker_timeout_or_extra_scheduled_delay(self):
        self.assertEqual(m.ATTEMPT_TIMEOUT_SECONDS, 300)
        self.assertEqual([m.RUN_SETTINGS[k] for k in ('timeout', 'interval', 'repeat_count')], [0, 0, 0])

    def test_consecutive_unavailable_routes_do_not_accumulate_waits(self):
        with patch.object(m, 'time') as clock:
            clock.monotonic.side_effect = [0, 180, 0, 295, 0, 300]
            for _ in range(3):
                self.attempt(m.VPNRouteUnavailable('unconfirmed'))
            self.assertEqual([c.args[0] for c in clock.sleep.call_args_list], [15, 4])

    def test_crash_and_transport_error_retry_without_device_polling(self):
        with patch.object(m.time, 'sleep') as sleep:
            for err in (OSError('transport'), RuntimeError('UI crash')):
                self.attempt(err)
            self.assertEqual(sleep.call_count, 2)

    def test_do_not_start_cleanup_or_maintenance_after_expiry(self):
        d = Mock()
        c = m.Cycle(d, 'qa.test')
        c.vpn_allowed = Mock(return_value=True)
        c.prepare_screen = Mock(side_effect=m.AttemptExpired())
        c.cleanup = Mock()
        c.regenerate_after_success = Mock()
        with self.assertRaises(m.AttemptExpired):
            c.run()
        c.cleanup.assert_not_called()
        c.regenerate_after_success.assert_not_called()
        d.app_open.assert_called_once()

    def test_failed_checks_never_count_as_success(self):
        from test_route_recheck import FinalRouteSession, DOWN
        for seen in [True, False]:
            d = FinalRouteSession([(0, DOWN)] * 5)
            with patch.object(m, 'time', d), self.assertRaises(m.VPNRouteUnavailable):
                m.Cycle(d, 'qa.test').finish_vpn_check(seen)
