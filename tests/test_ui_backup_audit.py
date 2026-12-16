"""Offline checks for the read-only UI backup inspector, using synthetic bytes."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "addons" / "ui-backup" / "audit.py"
spec = importlib.util.spec_from_file_location("ui_backup_audit", SOURCE)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

BINDING = {"instance_id": "12345678-1234-4234-8234-123456789abc",
           "resource_tag": "a" * 12, "container_id": "b" * 64}


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    # The checksum covers canonical content, independent of serialized spacing.
    return (json.dumps(value, indent=2) + "\n").encode("utf-8")


def ui_backup(binding=BINDING):
    snapshot = {
        "schema": "dev.xenoid.ui-preferences-snapshot/v1", "user_id": 0,
        "values": {"locales": ["en-SG"], "timezone": "Asia/Singapore",
                   "font_scale": 1.0, "night_mode": 0},
        "settings": {
            "system": {"system_locales": "en-SG", "font_scale": None,
                       "time_12_24": None, "date_format": None},
            "global": {"auto_time_zone": "1", "xenoid_qa_ui_preferences_v1": None},
        },
        "properties": {"locale": "en-SG", "timezone": "Asia/Singapore"},
    }
    return {"schema": "dev.xenoid.ui-preferences-baseline/v1", "binding": dict(binding),
            "snapshot": snapshot, "snapshot_sha256": digest(snapshot),
            "captured_at": "2026-03-01T10:01:02.123456+00:00"}


def country_backup(binding=BINDING):
    payload = {"binding": dict(binding), "country": "SG"}
    return {"schema": "dev.xenoid.native-location-baseline/v1", **payload,
            "country_sha256": digest(payload), "captured_at": "2026-03-03T11:00:00+00:00"}


class BackupAudit(unittest.TestCase):
    def check(self, status, ui, country=None):
        expected = copy.deepcopy(BINDING)
        self.assertEqual(audit.inspect_pair(ui, country, expected), status)
        self.assertEqual(expected, BINDING)

    def test_valid_ui_alone_or_with_later_attachment(self):
        ui = encode(ui_backup())
        self.check("current", ui)
        self.check("current", ui, encode(country_backup()))

    def test_consistent_previous_pair_is_not_current(self):
        for change, status in (
            ({"container_id": "c" * 64}, "previous_container"),
            ({"instance_id": "fe123456-1234-4234-8234-123456789abc"}, "different_device"),
            ({"resource_tag": "d" * 12}, "different_device"),
            ({"resource_tag": "d" * 12, "container_id": "c" * 64}, "different_device"),
        ):
            binding = dict(BINDING, **change)
            for country in (None, encode(country_backup(binding))):
                with self.subTest(change=change, attached=country is not None):
                    self.check(status, encode(ui_backup(binding)), country)

    def test_individually_valid_but_mixed_backups_are_never_a_pair(self):
        for change in ({"container_id": "c" * 64}, {"resource_tag": "d" * 12},
                       {"instance_id": "fe123456-1234-4234-8234-123456789abc"}):
            other = dict(BINDING, **change)
            with self.subTest(change=change):
                self.check("pair_conflict", encode(ui_backup()), encode(country_backup(other)))
                self.check("pair_conflict", encode(ui_backup(other)), encode(country_backup()))

    def test_altered_data_or_checksum_blocks_acceptance(self):
        ui, country = ui_backup(), country_backup()
        ui["snapshot"]["values"]["night_mode"] = 1
        country["country"] = "GB"
        self.check("checksum_failed", encode(ui))
        self.check("checksum_failed", encode(ui), encode(country_backup()))
        self.check("checksum_failed", encode(ui_backup()), encode(country))
        self.check("checksum_failed", encode(dict(ui_backup(), snapshot_sha256="0" * 64)))
        self.check("checksum_failed", encode(ui_backup()),
                   encode(dict(country_backup(), country_sha256="0" * 64)))

    def test_invalid_json_and_duplicate_fields_in_either_document(self):
        ui, country = encode(ui_backup()), encode(country_backup())
        for bad in (b"", b"{", b"[]", b"null", b"\xff", ui + country):
            with self.subTest(prefix=bad[:8]):
                self.check("invalid_document", bad, country)
                self.check("invalid_document", ui, bad)
        # A permissive last-key-wins decoder would still see valid checksums.
        self.check("invalid_document", ui.replace(b'"user_id": 0', b'"user_id": 1, "user_id": 0'))
        self.check("invalid_document", ui, country.replace(b'"country": "SG"',
                                                          b'"country": "GB", "country": "SG"'))

    def test_document_schema_fields_and_binding_are_required(self):
        for change in ({"schema": "unsupported/v2"}, {"extra": True}, {"captured_at": "invalid"}):
            with self.subTest(change=change):
                self.check("invalid_document", encode(dict(ui_backup(), **change)))
                self.check("invalid_document", encode(ui_backup()), encode(dict(country_backup(), **change)))
        for change in ({"instance_id": "bad"}, {"resource_tag": "a" * 11},
                       {"container_id": "g" * 64}, {"extra": True}):
            binding = dict(BINDING, **change)
            with self.subTest(change=change):
                self.check("invalid_document", encode(ui_backup(binding)))
                self.check("invalid_document", encode(ui_backup()), encode(country_backup(binding)))

    def test_valid_checksum_cannot_make_invalid_snapshot_acceptable(self):
        for path, value in (
            (("schema",), "wrong/v1"), (("user_id",), False), (("extra",), "unknown"),
            (("values", "locales"), []), (("values", "font_scale"), 0),
            (("values", "night_mode"), 4), (("values", "timezone"), "../invalid"),
            (("settings", "system", "date_format"), True), (("properties", "locale"), None),
        ):
            with self.subTest(path=path):
                doc = ui_backup()
                target = doc["snapshot"]
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = value
                doc["snapshot_sha256"] = digest(doc["snapshot"])
                self.check("invalid_document", encode(doc))

    def test_invalid_country_with_matching_checksum_is_rejected(self):
        for value in ("sg", "SGP", "", None):
            with self.subTest(country=value):
                country = country_backup()
                country["country"] = value
                country["country_sha256"] = digest({"binding": BINDING, "country": value})
                self.check("invalid_document", encode(ui_backup()), encode(country))
