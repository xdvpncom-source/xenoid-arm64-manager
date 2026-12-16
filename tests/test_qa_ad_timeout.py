"""Offline timeout evidence for the editable QA workflow."""
import json
from unittest import TestCase
from unittest.mock import patch

from test_qa_interstitial import GENERIC, MAIN, NATIVE, OPEN, Replay, interstitial, m


class TimeoutTests(TestCase):
    def failure(self, device, operation="dismiss_ads"):
        cycle = m.Cycle(device, MAIN["package"])
        with patch.object(m, "time", device), patch.object(m, "AD_READY_SECONDS", 8), \
                patch.object(m, "AD_RECOVERY_VERIFY_SECONDS", 0), self.assertRaises(RuntimeError) as caught:
            if operation == "prepare_screen":
                cycle.prepare_screen(8)
            else:
                cycle.dismiss_ads()
        self.assertFalse(device.taps)
        message = str(caught.exception)
        report = json.loads(message.split(" | predicates=")[1])
        self.assertEqual(report["phase"], operation)
        return message, report

    def test_verification_describes_the_last_read_not_the_preceding_clear_screen(self):
        missing = dict(MAIN, focus_observation={"schema": "xenoid.wm-focus-observation/v1",
                                                "hierarchy_state": "partial_application_root_missing"})
        for seconds, window, result, reason in (
                (42, interstitial(NATIVE), "blocked", "clearance_not_confirmed"),
                (42, missing, "blocked", "application_hierarchy_unavailable"),
                (42, dict(MAIN, stable=False), "unavailable", "no_fresh_observation"),
                (50, MAIN, "late_read", "verification_read_late")):
            with self.subTest(result=result, reason=reason):
                d = Replay((42, MAIN), (seconds, window))
                message, report = self.failure(d)
                self.assertEqual(report["verification"], result)
                self.assertEqual(report["reason"], reason)
                self.assertTrue(report["late_read"])
                current = window["component"] if window["stable"] else "unknown"
                self.assertIn("component=" + current, message)
                self.assertEqual(d.now, 42 + m.POLL_SECONDS + seconds)

    def test_late_prepare_read_is_not_authority_to_act(self):
        _, report = self.failure(Replay((9, interstitial(NATIVE))), "prepare_screen")
        self.assertEqual(report["reason"], "action_read_late")
        self.assertEqual(report["control_reason"], "close_still_observed")

    def test_one_acknowledged_back_needs_current_clearance(self):
        from test_cycle_ad_windows import W_AD
        ad = interstitial()
        ad.update(navigation_controls=W_AD["navigation_controls"],
                  native_navigation_observation="xenoid-native-navigation/v1:fixture",
                  focus_observation=dict(schema="xenoid.wm-focus-observation/v1", exact_match=True,
                                         geometry_match=True, display_id=0, token="abc", user=0,
                                         package=ad["package"], component=ad["component"],
                                         basis="independent_wm_focus_pair", elapsed_seconds=16))
        for timeout in (True, False):
            device, actions = Replay(), []

            def back(offer, action):
                actions.append(action)
                return dict(official_backend="xenoid_native", action=action, input_sent=True, handled=True)

            def read(**kwargs):
                if actions and timeout:
                    raise RuntimeError("Android UI inspection failed: ui_reader_timeout")
                return ad

            device.click_window_action, device.inspect_window = back, read
            message, report = self.failure(device)
            self.assertEqual(actions, ["back"])
            self.assertTrue(report["back_acknowledged"])
            self.assertEqual(report["reason"], "reader_timeout" if timeout else "blocking_ad_observed_after_back")
            if timeout:
                self.assertIn("component=unknown", message)

    def test_rejection_ambiguity_and_exhaustion_are_distinct_and_redacted(self):
        d, logs = Replay(), []
        d.log = logs.append
        cycle = m.Cycle(d, MAIN["package"])
        for screen, expected in (
                (interstitial(GENERIC, dict(GENERIC, bounds=NATIVE["bounds"])), "ambiguous_semantic_close"),
                (interstitial(NATIVE, dict(OPEN, bounds=NATIVE["bounds"])), "semantic_close_rejected"),
                (interstitial(dict(NATIVE, text="Install private@example.invalid")), "semantic_close_rejected"),
                (interstitial(NATIVE), "close_attempt_budget_exhausted")):
            if expected == "close_attempt_budget_exhausted":
                cycle.ad_close_attempts[cycle.ad_attempt_key(screen, NATIVE)] = m.AD_SAME_TARGET_ATTEMPT_LIMIT
            self.assertEqual(cycle.ad_failure_evidence(screen), expected)
        self.assertNotIn("private@example.invalid", "".join(logs))
        self.assertFalse(d.taps)
