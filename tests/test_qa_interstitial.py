"""Offline replay of a test interstitial. No Android, panel or network IO."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / "examples/current-vpn-cycle.py"
spec = importlib.util.spec_from_file_location("qa_interstitial", SOURCE)
m = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"xenoid_device": types.SimpleNamespace(Device=object)}):
    spec.loader.exec_module(m)


class Replay:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.taps = []
        self.now = 0

    def settings(self): return {"android_user": 0}
    def log(self, message): pass
    def tap(self, x, y): self.taps.append((x, y))
    def monotonic(self): return self.now
    def sleep(self, seconds): self.now += seconds

    def inspect_window(self, **options):
        seconds, window = next(self.steps)
        self.now += seconds
        return window


def button(name, box, label):
    return dict(package="qa.test", class_name=name, bounds=box, enabled=True,
                clickable=True, content_desc=label, text="", resource_id="",
                window_type="TYPE_APPLICATION", window_id=11, display_id=0,
                window_active=True, window_focused=True)


NATIVE = button("android.widget.ImageButton", [897, 0, 1080, 183], "Interstitial close button")
FRAME = button("android.widget.FrameLayout", NATIVE["bounds"], "")
GENERIC = button("android.widget.Button", [57, 57, 126, 126], "Close")
OPEN = button("android.widget.Button", [100, 1450, 980, 1610], "OPEN")
MAIN = dict(package="qa.test", stable=True, display_id=0, component="qa.test/.MainActivity",
            controls=[dict(GENERIC, content_desc="Connected")])


def interstitial(*items):
    return dict(MAIN, component="qa.test/.AdActivity", controls=[FRAME, *items])


class InterstitialTests(unittest.TestCase):
    def setUp(self):
        self.device = Replay()
        self.cycle = m.Cycle(self.device, "qa.test")

    def test_exact_native_dismissal_wins_only_against_generic_close(self):
        bar = button("android.view.View", [91, 1664, 987, 1779], "Close")
        child = dict(bar, class_name="android.widget.TextView", clickable=False)
        for items in ((GENERIC, OPEN, dict(OPEN, content_desc="Shop")),
                      (bar, child, dict(OPEN, content_desc="Install"))):
            screen = interstitial(*items, NATIVE)
            selected = self.cycle.ad_close_control(screen)
            self.assertEqual(selected, NATIVE)
            self.assertTrue(self.cycle.close_ad_control(screen, selected))
        self.assertEqual(self.device.taps, [(988, 91), (988, 91)])

    def test_no_guess_for_unproven_or_multiple_windows_and_ambiguous_closes(self):
        other = dict(NATIVE, bounds=GENERIC["bounds"])
        for screen in (interstitial(NATIVE, other),
                       interstitial(NATIVE, dict(GENERIC, window_id=12)),
                       interstitial(NATIVE, dict(GENERIC, package="other.app")),
                       interstitial(NATIVE, dict(GENERIC, content_desc="Dismiss")),
                       interstitial(dict(NATIVE, window_focused=False), GENERIC),
                       interstitial(dict(NATIVE, content_desc="Close"), GENERIC),
                       dict(interstitial(NATIVE, GENERIC), truncated=True),
                       dict(interstitial(NATIVE, GENERIC), stable=False),
                       dict(interstitial(NATIVE, GENERIC), display_id=1)):
            with self.subTest(screen=screen):
                self.assertIsNone(self.cycle.ad_close_control(screen))
                self.assertFalse(self.cycle.close_ad_control(screen, NATIVE))
                self.assertFalse(self.cycle.service_missing_ad_close(screen))
        self.assertFalse(self.device.taps)

    def test_contradictory_labels_and_covered_targets_block_even_dispatch(self):
        for label in ("Continue", "مشاهده", "Next", "Shop", "Skip in 2", "More info", "نصب"):
            item = dict(NATIVE, text=label, resource_id="adclosebutton")
            self.assertIsNone(self.cycle.ad_close_control(interstitial(item)))
            screen = interstitial(NATIVE, GENERIC)
            selected = self.cycle.ad_close_control(screen)
            screen["controls"].append(dict(OPEN, clickable=False, content_desc=label,
                                           bounds=[960, 50, 1000, 110]))
            self.assertIsNone(self.cycle.ad_close_control(screen))
            self.assertFalse(self.cycle.close_ad_control(screen, selected))
        self.assertFalse(self.device.taps)

    def test_no_geometric_or_class_only_selection_and_no_stale_dispatch(self):
        with patch.object(m, "GEOMETRIC_AD_CLOSE", True), patch.object(
                m, "AD_CLOSE_SELECTORS", ({"class_name": "android.widget.ImageButton"},)):
            self.assertIsNone(self.cycle.ad_close_control(interstitial(dict(NATIVE, content_desc=""))))
        device = Replay((0, interstitial(NATIVE, GENERIC)))
        cycle = m.Cycle(device, "qa.test")
        with patch.object(m, "time", device):
            screen = cycle.observe()
            selected = cycle.ad_close_control(screen)
            device.sleep(m.AD_NAV_SNAPSHOT_MAX_SECONDS + 1)
            self.assertFalse(cycle.close_ad_control(screen, selected))
        self.assertFalse(device.taps)

    def test_slow_clearance_needs_one_fresh_read_without_renewing_input(self):
        ad = interstitial(NATIVE, GENERIC)
        for first, following, success in ((MAIN, (42, MAIN), True), (MAIN, (42, ad), False),
                                          (MAIN, (42, dict(MAIN, stable=False)), False),
                                          (ad, (1, MAIN), False),
                                          (MAIN, (m.AD_SLOW_READ_VERIFY_MAX_SECONDS + 1, MAIN), False)):
            device = Replay((42, first), following)
            cycle = m.Cycle(device, "qa.test")
            with patch.object(m, "time", device), patch.object(m, "AD_READY_SECONDS", 5):
                if success:
                    cycle.dismiss_ads()
                    self.assertGreaterEqual(device.now, 84)
                else:
                    with self.assertRaisesRegex(RuntimeError, "usable close control"):
                        cycle.dismiss_ads()
            self.assertFalse(device.taps)


if __name__ == "__main__":
    unittest.main()
