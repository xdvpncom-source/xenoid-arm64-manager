"""Asset round trip and rejection cases. The controller supplies cryptography."""
import hashlib
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    from cryptography.exceptions import InvalidTag
except ImportError:
    InvalidTag = None

DIR = Path(__file__).resolve().parents[1] / 'addons/prebuilt'


@unittest.skipIf(InvalidTag is None, 'Requires the controller cryptography package')
class Release(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('release', DIR / 'release.py')
        self.r = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.r)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.key = self.root / 'private'
        self.dst = self.root / 'out'
        self.dst.mkdir()
        self.raw = {'central.pack': b'fixture', 'cargo-ndk': b'tool'}
        self.r.FILES = {k: (len(v), hashlib.sha256(v).hexdigest()) for k, v in self.raw.items()}
        for name, data in self.raw.items():
            (self.root / name).write_bytes(data)
        self.r.run('seal', self.root, self.key)

    def test_roundtrip_and_warm_cache(self):
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        with patch.object(self.r, 'fetch', side_effect=lambda name, n: (self.root/name).read_bytes()) as get:
            report = self.r.run('fetch', self.dst, self.key)
            self.assertGreater(report['downloaded'], 0)
            for name, data in self.raw.items():
                self.assertEqual((self.dst / name).read_bytes(), data)
            self.assertEqual(self.r.run('fetch', self.dst, self.key)['downloaded'], 0)
            self.assertEqual(get.call_count, 2)
            (self.dst / 'cargo-ndk').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                self.r.run('fetch', self.dst, self.key)

    def test_tampering_does_not_publish_partial_package(self):
        def damaged(name, limit):
            blob = (self.root / name).read_bytes()
            if name.startswith('cargo'):
                blob = blob[:-1] + bytes((blob[-1] ^ 1,))
            return blob
        with patch.object(self.r, 'fetch', side_effect=damaged), self.assertRaises(InvalidTag):
            self.r.run('fetch', self.dst, self.key)
        self.assertFalse(list(self.dst.iterdir()))

    def test_wrong_name_wrong_key_and_unsafe_key(self):
        blob = (self.root / 'central.pack.aesgcm').read_bytes()
        with self.assertRaises(InvalidTag):
            self.r.unseal(self.key.read_bytes(), 'cargo-ndk', blob)
        with self.assertRaises(InvalidTag):
            self.r.unseal(os.urandom(32), 'central.pack', blob)
        self.key.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'unsafe_file'):
            self.r.run('open', self.root, self.key)


if __name__ == '__main__':
    unittest.main()
