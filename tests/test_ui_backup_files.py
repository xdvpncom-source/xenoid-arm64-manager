"""Private archive, preservation and input checks using a temporary host."""
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from test_ui_backup_audit import BINDING, audit, country_backup, encode, ui_backup


class BackupFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve()
        self.state = self.parent / 'ui-preferences'
        self.state.mkdir(mode=0o700)
        self.history = self.parent / 'history'
        self.ui = self.state / (BINDING['instance_id'] + '.baseline.json')
        self.country = self.state / (BINDING['instance_id'] + '.native-location-baseline.json')
        self.original = (encode(ui_backup()), encode(country_backup()))
        for path, data in zip((self.ui, self.country), self.original):
            path.write_bytes(data)
            path.chmod(0o600)
        self.current = dict(BINDING, container_id='c' * 64)

    def visit(self, preserve=False, expected=None):
        return audit.inspect_device(expected or self.current, state=self.state,
                                    history=self.history, preserve=preserve)

    def fingerprint(self):
        return {p.name: (p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns, p.stat().st_mode)
                for p in self.state.iterdir()}

    def test_default_does_not_write(self):
        before = self.fingerprint()
        self.assertEqual(self.visit(), {'status': 'previous_container', 'archive': 'none'})
        self.assertFalse(self.history.exists())
        self.assertEqual(self.fingerprint(), before)

    def test_immutable_copy_contains_exact_bytes_and_no_changes_to_originals(self):
        before = self.fingerprint()
        self.assertEqual(self.visit(True), {'status': 'previous_container', 'archive': 'created'})
        path, = self.history.iterdir()
        self.assertEqual(stat.S_IMODE(self.history.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o400)
        raw = path.read_bytes()
        self.assertEqual(path.name, audit.digest(raw) + '.json')
        stored = json.loads(raw)
        self.assertEqual(stored['schema'], 'dev.xenoid.ui-archive/v1')
        self.assertEqual(tuple(base64.b64decode(stored[k], validate=True) for k in ('ui', 'country')),
                         self.original)
        original_inode = path.stat().st_ino
        self.assertEqual(self.visit(True)['archive'], 'verified')
        self.assertEqual(list(self.history.iterdir()), [path])
        self.assertEqual(path.stat().st_ino, original_inode)
        self.assertEqual(before, self.fingerprint())

    def test_no_country_attachment(self):
        self.country.unlink()
        self.assertEqual(self.visit(True)['archive'], 'created')
        path, = self.history.iterdir()
        self.assertIsNone(json.loads(path.read_bytes())['country'])
        self.assertFalse(self.country.exists())

    def test_corrupt_mixed_unrelated_and_current_are_not_archived(self):
        self.assertEqual(self.visit(True, BINDING)['status'], 'current')
        self.assertEqual(self.visit(True, dict(BINDING, resource_tag='d' * 12))['status'], 'different_device')
        self.country.write_bytes(encode(country_backup(self.current)))
        self.assertEqual(self.visit(True)['status'], 'pair_conflict')
        self.ui.write_bytes(encode(dict(ui_backup(), snapshot_sha256='0' * 64)))
        self.assertEqual(self.visit(True)['status'], 'checksum_failed')
        self.ui.write_bytes(b'{}')
        self.assertEqual(self.visit(True)['status'], 'invalid_document')
        self.assertFalse(self.history.exists())

    def test_reject_aliases_permissions_and_oversize(self):
        destination = self.parent / 'other'
        self.ui.rename(destination)
        self.ui.symlink_to(destination)
        with self.assertRaises(ValueError):
            self.visit(True)
        self.ui.unlink()
        os.link(destination, self.ui)
        with self.assertRaises(ValueError):
            self.visit(True)
        destination.unlink()
        self.ui.chmod(0o644)
        with self.assertRaises(ValueError):
            self.visit(True)
        self.ui.chmod(0o600)
        self.ui.write_bytes(b'x' * (audit.LIMIT + 1))
        with self.assertRaises(ValueError):
            self.visit(True)
        self.assertFalse(self.history.exists())

    def test_reject_archive_redirect_and_unsafe_existing_file(self):
        self.history.symlink_to(self.state, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.visit(True)
        self.history.unlink()
        self.visit(True)
        path, = self.history.iterdir()
        path.chmod(0o600)
        with self.assertRaises(ValueError):
            self.visit(True)
        path.write_bytes(b'corrupted')
        path.chmod(0o400)
        with self.assertRaises(ValueError):
            self.visit(True)
        self.assertEqual(path.read_bytes(), b'corrupted')

    def test_source_change_between_checks(self):
        with patch.object(audit, 'read_pair', side_effect=[self.original, (self.original[0], None)]):
            with self.assertRaises(ValueError):
                self.visit(True)
        self.assertFalse(self.history.exists())

    def test_cli_validates_entire_inventory_before_work_and_redacts_values(self):
        def run(payload):
            stream = io.TextIOWrapper(io.BytesIO(encode(payload)))
            with patch.object(audit.sys, 'argv', ['audit.py']), patch.object(audit.sys, 'stdin', stream):
                return audit.main()

        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(audit, 'inspect_device') as inspect:
            for bad in ({}, {'0': self.current}, {'1': self.current, '2': BINDING},
                        {'1': self.current, '2': dict(BINDING, instance_id='../invalid')}):
                with self.assertRaises(ValueError):
                    run(bad)
            inspect.assert_not_called()
            inspect.side_effect = PermissionError('private source path')
            self.assertEqual(run({'1': self.current}), 1)
            inspect.assert_called_once_with(self.current, preserve=False)
        self.assertEqual(json.loads(output.getvalue()),
                         {'1': {'status': 'unavailable_or_changed', 'archive': 'none'}})
