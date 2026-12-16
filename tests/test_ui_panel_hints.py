"""Exercise only the panel's pure diagnostic function with synthetic log rows."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest


NODE = shutil.which("node")
SOURCE = Path(__file__).resolve().parents[1] / "addons" / "ui-backup" / "panel-hints.js"
KEY = {"host_id": 12, "device_id": 24, "script_id": 36, "run_id": "a" * 32,
       "version": 4, "iteration": 5}
PREFIX = "Official regeneration pending: "
UI = PREFIX + "ui_preferences_baseline_binding_or_digest_changed"
NATIVE = PREFIX + "ui_preferences_native_baseline_binding_or_digest_changed"
DISPLAY = PREFIX + "profile_native_display_geometry_pending"


def assignment(**changes):
    return {**KEY, "state": "waiting", "detail": "", **changes}


def event(**changes):
    return {**KEY, "id": 9, "level": "warning", "message": UI, **changes}


HARNESS = """
const assert = require("node:assert/strict");
const cases = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const results = cases.map(([assignments, events]) => {
    const before = JSON.parse(JSON.stringify([assignments, events]));
    const hints = preferenceHints(assignments, events);
    assert.deepStrictEqual([assignments, events], before);
    assert.ok(Array.isArray(hints));
    assert.equal(hints.length, assignments.length);
    for (const hint of hints) assert.equal(typeof hint, "string");
    return hints;
});
process.stdout.write(JSON.stringify(results));
"""


@unittest.skipUnless(NODE, "Node.js is required for the panel snippet")
class PanelHints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = '"use strict";\n' + SOURCE.read_text(encoding="utf-8") + "\n" + HARNESS

    def evaluate(self, *cases):
        result = subprocess.run([NODE, "-e", self.program], input=json.dumps(cases),
                                capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_supported_hints_are_plain_fixed_persian_text_in_assignment_order(self):
        rows = [assignment(device_id=i) for i in range(1, 5)]
        rows[0].pop("detail")
        rows[1]["detail"] = None
        logs = [event(device_id=3, message=DISPLAY), event(device_id=1),
                event(device_id=2, message=NATIVE)]
        hints, other = self.evaluate((rows, logs), (
            [assignment(host_id=101, device_id=i) for i in range(1, 5)],
            [dict(row, id=100 + i, host_id=101, extra="<img src=x>") for i, row in enumerate(logs)],
        ))
        self.assertEqual(other, hints)
        self.assertIn("تنظیمات", hints[0])
        self.assertIn("نمایشگر", hints[2])
        for hint in hints[:3]:
            self.assertRegex(hint, r"[\u0600-\u06ff]")
            self.assertNotRegex(hint, r"[<>]|Official regeneration|_pending|_changed")
        self.assertEqual(hints[3], "")

    def test_only_waiting_without_existing_details(self):
        rows = [assignment(state=state) for state in ("running", "stopped", "failed", "Waiting", None)]
        rows.append(assignment(detail="existing diagnostic"))
        self.assertEqual(self.evaluate((rows, [event()])), [[""] * len(rows)])

    def test_exact_message_and_level_only(self):
        invalid = [event(message=text) for text in
                   (UI + " ", "prefix " + NATIVE, DISPLAY + "\n", UI.lower(), UI + "<b>log</b>",
                    "ui_preferences_baseline_binding_or_digest_changed", "another warning", None)]
        invalid.extend(event(level=level) for level in ("info", "error", "WARNING", None))
        cases = [([assignment()], [row]) for row in invalid]
        self.assertEqual(self.evaluate(*cases), [[""]] * len(cases))

    def test_exact_assignment_key_is_required_even_for_a_newer_event(self):
        changes = dict(host_id=13, device_id=25, script_id=37, run_id="b" * 32, version=3, iteration=4)
        unrelated = [event(id=10 + i, message=DISPLAY, **{key: value})
                     for i, (key, value) in enumerate(changes.items())]
        cases = [([assignment()], [row]) for row in unrelated]
        *missing, kept = self.evaluate(*cases, ([assignment()], unrelated + [event()]))
        self.assertEqual(missing, [[""]] * len(cases))
        self.assertIn("تنظیمات", kept[0])

    def test_latest_numeric_id_wins_even_if_new_message_is_not_a_hint(self):
        older, newer = event(id=9), event(id=10, message=DISPLAY)
        logs = [[older, newer], [newer, older], [older, event(id=10, message="resolved")],
                [event(id=10, level="info"), older]]
        first, reversed_order, resolved, info = self.evaluate(*[([assignment()], log) for log in logs])
        self.assertIn("نمایشگر", first[0])
        self.assertEqual(first, reversed_order)
        self.assertEqual([resolved, info], [[""], [""]])

    def test_empty_or_switched_log_does_not_keep_stale_hints(self):
        rows = [assignment()]
        present, switched, empty, none = self.evaluate(
            (rows, [event()]), (rows, [event(host_id=99)]), (rows, []), ([], [event()]))
        self.assertIn("تنظیمات", present[0])
        self.assertEqual([switched, empty, none], [[""], [""], []])

    def test_malformed_rows_and_missing_fields_never_match(self):
        bad = [None, {}, "bad", 1, event(id="bad"), event(message={}), event(level=[])]
        missing = [({k: v for k, v in assignment().items() if k != key},
                    {k: v for k, v in event().items() if k != key}) for key in KEY]
        cases = [([row], [log]) for row, log in missing]
        results = self.evaluate(([assignment()], bad), ([None, {}, 1, "bad"], [event()]), *cases)
        self.assertEqual(results, [[""], [""] * 4] + [[""]] * len(cases))
