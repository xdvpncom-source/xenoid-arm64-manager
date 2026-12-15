"""Prevent accidental input. Fixtures have no Android, network or panel access."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_SHA = "2d834abb85b93e7919b8876849f3f704816705b5d04d5ecd47b5794726983602"
CANDIDATE_SHA = "259a7aa9ca3650c43566f477728f5b43a070a101083d9c7e0c4eb411cc97f84e"


def patched_bytes():
    """Only apply the proposed change to an isolated copy of the release file."""
    original = (ROOT / "qa/vpn-cycle.py").read_bytes()
    if hashlib.sha256(original).hexdigest() != REFERENCE_SHA:
        raise AssertionError("Unexpected release base")
    with tempfile.TemporaryDirectory() as path:
        target = Path(path) / "qa/vpn-cycle.py"
        target.parent.mkdir()
        target.write_bytes(original)
        subprocess.run(["git", "apply", "--no-index", str(ROOT / "examples/dismissal-veto.patch")],
                       cwd=path, check=True, capture_output=True)
        result = target.read_bytes()
        if hashlib.sha256(result).hexdigest() != CANDIDATE_SHA:
            raise AssertionError("Unexpected candidate")
        return result


class InertDevice:
    def settings(self):
        return {"android_user": 0}

    def log(self, *args):
        pass

    def tap(self, *args):
        raise AssertionError("A contradictory target received input")


def fixture(text="", desc=""):
    return {"text": text, "content_desc": desc, "resource_id": "adclosebutton",
            "class_name": "android.widget.Button", "package": "qa.test", "enabled": True,
            "clickable": True, "bounds": [10, 10, 80, 80], "window_id": 1, "display_id": 0}


def screen(*items):
    return {"package": "qa.test", "stable": True, "display_id": 0,
            "component": "qa.test/.AdActivity", "controls": list(items)}


class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.variants = []
        for label, src in (("reference with veto", patched_bytes()),
                           ("editable example", (ROOT / "examples/current-vpn-cycle.py").read_bytes())):
            module = types.ModuleType("offline_review")
            with patch.dict(sys.modules, {"xenoid_device": types.SimpleNamespace(Device=InertDevice)}):
                exec(compile(src, label, "exec"), module.__dict__)
            cls.variants.append((label, module))

    def assert_blocked(self, window, item, *, override=False):
        for label, m in self.variants:
            with self.subTest(variant=label):
                cycle = m.Cycle(InertDevice(), "qa.test")
                selectors = ({"resource_id": "adclosebutton"},) if override else ()
                with patch.object(m, "AD_CLOSE_SELECTORS", selectors):
                    self.assertIsNone(cycle.ad_close_control(window))
                    self.assertFalse(cycle.close_ad_control(window, item))
                    self.assertEqual(cycle.ad_close_attempts, {})

    def test_conflicting_labels(self):
        for value in ("Continue", "ادامه", "مشاهده", "دا‌نلود", "More info", "Play", "دانلود",
                      "ادامه خرید", "Install now", "Close and continue", "Next", "Subscribe",
                      "Continue watching"):
            for text, desc in ((value, ""), ("", value), ("Close", value), (value, "بستن")):
                with self.subTest(text=text, desc=desc):
                    item = fixture(text, desc)
                    self.assert_blocked(screen(item), item)

    def test_label_child_cannot_be_overridden_by_container(self):
        outer = fixture("", "Close")
        inner = dict(fixture("ادامه"), resource_id="", clickable=False, bounds=[20, 20, 60, 60])
        self.assert_blocked(screen(outer, inner), outer)

    def test_selector_does_not_override_invalid_or_unknown_text(self):
        for value in (False, 42, ["Close"], "Proceed"):
            item = fixture(value, "Close")
            self.assert_blocked(screen(item), item, override=True)

    def test_dispatch_rechecks_current_label(self):
        for label, m in self.variants:
            with self.subTest(variant=label):
                cycle = m.Cycle(InertDevice(), "qa.test")
                window = screen(fixture("Close"))
                old = cycle.ad_close_control(window)
                self.assertIsNotNone(old)
                window["controls"] = [fixture("Continue")]
                self.assertFalse(cycle.close_ad_control(window, old))
                self.assertEqual(cycle.ad_close_attempts, {})

    def test_unrelated_label_outside_target_does_not_conflict(self):
        other = dict(fixture("مشاهده"), bounds=[100, 100, 200, 200], resource_id="")
        for label, m in self.variants:
            with self.subTest(variant=label):
                cycle = m.Cycle(InertDevice(), "qa.test")
                self.assertIsNotNone(cycle.ad_close_control(screen(fixture("بستن"), other)))
