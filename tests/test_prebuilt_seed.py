"""Portable cache tests using the real SDK builder and synthetic, unsigned fixtures."""
import base64
import copy
from dataclasses import replace
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {name: result}):
        spec.loader.exec_module(result)
    return result


cache = load('seed', ROOT / 'addons/prebuilt/seed.py')
SDK_PATH = ROOT / 'nativebundle/source/src/xenoid/artifacts.py'


def no_child(*args, **kwargs):
    raise AssertionError('no external tools in the offline test')


with patch.dict(sys.modules, {
        'fixture.process': SimpleNamespace(run_bounded=no_child),
        'fixture.util': SimpleNamespace(DEFAULT_NDK_VERSION='fixture')}):
    sdk = load('fixture.artifacts', SDK_PATH)


def fixture_blob(out, version):
    data = (out.path + version).encode()
    if not out.path.endswith('.apk'):
        return data
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, 'w') as archive:
        archive.writestr('AndroidManifest.xml', data)
    return raw.getvalue()


def fake_publish(src, dst):
    # The publisher uses Linux renameat2 on the actual ARM64 host.
    os.link(src, dst)
    src.unlink()


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(cache.sha(SDK_PATH.read_bytes()), cache.PIN)
        self.assertEqual(len(cache.MANIFESTS), 8)
        self.assertEqual(len(cache.DAEMON_APKS), 2)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.store = self.base / cache.CACHE
        self.registry = self.base / 'registry-fixture'
        catalog = {}
        for name, target in sdk.TARGETS.items():
            src = 'native/xenoid-gralloc/gralloc.cpp' if name == 'gralloc' else 'scripts/' + name
            path = self.base / src
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
            catalog[name] = replace(target, tools=(), sources=(src,), outputs=tuple(
                sdk.OutputSpec(out.path, out.mode) for out in target.outputs))
        self.override(sdk, 'TARGETS', catalog)
        for key, value in (('ROOT', self.base), ('REGISTRY', self.registry), ('sdk', sdk),
                           ('renderer', {}), ('never_build', no_child)):
            self.override(cache, key, value)
        if sys.platform != 'linux':
            self.override(cache, 'publish_one', fake_publish)

        daemon = {}
        records, objects, chosen = [], {}, []
        observer = cache.builder(self.base, readonly=True)
        for name, target in catalog.items():
            identity, tool = observer._identity(target)
            versions = ('other', 'right') if name in cache.VARIANTS else ('right',)
            for version in versions:
                compiler = tool if version == 'right' else cache.sha(('other-' + name).encode())
                outputs = []
                for out in sorted(target.outputs, key=lambda x: x.path):
                    raw = fixture_blob(out, version)
                    digest = cache.sha(raw)
                    objects[digest] = base64.b64encode(raw).decode('ascii')
                    outputs.append(sdk.ArtifactOutput(out.path, out.mode, len(raw), digest))
                record = sdk.ArtifactRecord(name, identity, compiler, tuple(outputs), '2026-01-01T00:00:00Z')
                records.append(record.as_dict())
                if version == 'right':
                    chosen.append(record)
                if name == 'daemon':
                    daemon[compiler] = outputs[0].sha256
        self.pack = dict(format=1, builder=cache.PIN, records=records, objects=objects)
        self.blob = zlib.compress(cache.norm(self.pack))
        self.manifest = sdk._manifest_digest(chosen)
        for key, value in (('DAEMON_APKS', daemon), ('PACK_BYTES', len(self.blob)),
                           ('RELEASE', cache.sha(self.blob)), ('MANIFESTS', (self.manifest,))):
            self.override(cache, key, value)
        self.rows, self.objects = cache.decode(self.blob)
        self.assertEqual(len(self.rows), 29)
        self.assertFalse(self.store.exists())

    def override(self, obj, key, value):
        change = patch.object(obj, key, value, create=True)
        change.start()
        self.addCleanup(change.stop)

    def seed(self, check=lambda: None):
        return cache.seed(self.base, self.rows, self.objects, check)

    def stored(self):
        return {p.relative_to(self.base): (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in self.base.rglob('*') if p.is_file()}

    def reject_pack(self, pack, message):
        data = zlib.compress(cache.norm(pack))
        with patch.object(cache, 'PACK_BYTES', len(data)), patch.object(cache, 'RELEASE', cache.sha(data)):
            with self.assertRaisesRegex(ValueError, message):
                cache.decode(data)

    def test_trial_reuses_all_and_does_not_touch_real_tree(self):
        before = self.stored()
        receipt = cache.trial(self.blob, self.rows, self.objects)
        self.assertEqual(receipt, dict(ok=True, mode='trial', targets=26, files=35,
            compiled=0, manifest=self.manifest, writes=61, secondWrites=0, rejectedSourceChange=True,
            rejectedCorruptPackage=True, ensureMs=receipt['ensureMs']))
        self.assertEqual(self.stored(), before)
        self.assertFalse(self.store.exists())

    def test_empty_cached_audit_and_no_overwrite(self):
        self.assertEqual(cache.audit(self.base, probe=True), dict(ok=True, mode='empty'))
        self.assertFalse(self.store.exists())
        self.assertEqual(self.seed()['writes'], 61)
        before = self.stored()
        self.assertEqual(len(list((self.store / 'objects/sha256').iterdir())), 35)
        self.assertEqual(cache.audit(self.base)['mode'], 'audit')
        self.assertEqual(cache.audit(self.base, probe=True)['mode'], 'cached')
        self.assertEqual(self.seed()['writes'], 0)
        self.assertEqual(self.stored(), before)
        self.assertEqual(len(list((self.base / '.xenoid/locks/artifacts').glob('*.lock'))),
                         1 + len({t.output_directory for t in sdk.TARGETS.values()}))

    def test_corrupt_pack_and_invalid_unselected_variants(self):
        with self.assertRaisesRegex(ValueError, 'untrusted_package'):
            cache.decode(self.blob + b'x')
        other = self.pack['records'][0]
        self.assertEqual(other['target'], 'daemon')
        for change, message in ((dict(toolSha256='0' * 64), 'daemon_digest'),
                                (dict(outputs=[]), 'paths')):
            pack = copy.deepcopy(self.pack)
            pack['records'][0].update(change)
            self.reject_pack(pack, message)
        pack = copy.deepcopy(self.pack)
        pack['records'].append(other)
        self.reject_pack(pack, 'ambiguous')
        pack = copy.deepcopy(self.pack)
        pack['records'].pop(0)
        self.reject_pack(pack, 'target_set')
        pack = copy.deepcopy(self.pack)
        pack['objects'][other['outputs'][0]['sha256']] = 'YQ=='
        self.reject_pack(pack, 'digest')
        pack = copy.deepcopy(self.pack)
        pack['records'][-1]['outputs'][0]['mode'] = '0777'
        self.reject_pack(pack, 'object')
        self.assertFalse(self.store.exists())

    def test_fresh_signer_and_direct_apk_conflicts(self):
        for path, error in (
                (self.base / '.xenoid/debug.keystore', 'daemon_keystore_present'),
                (self.base / sdk.TARGETS['daemon'].outputs[0].path, 'daemon_apk_conflict')):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'preserve this file')
            with self.assertRaisesRegex(ValueError, error):
                self.seed()
            self.assertEqual(path.read_bytes(), b'preserve this file')
            path.unlink()
        self.assertFalse(self.store.exists())
        self.seed()
        alt = self.pack['records'][0]['outputs'][0]['sha256']
        (self.store / 'objects/sha256' / alt).write_bytes(self.objects[alt])
        with self.assertRaisesRegex(ValueError, 'daemon_cache_conflict'):
            self.seed()
        with self.assertRaisesRegex(ValueError, 'daemon_cache_conflict'):
            cache.audit(self.base, probe=True)

    def test_fail_closed_on_source_or_tool_change(self):
        with patch.dict(os.environ, {'PATH': '/different/build/environment'}):
            with self.assertRaisesRegex(ValueError, 'incompatible_input_daemon'):
                self.seed()
        with patch.object(sdk.ArtifactBuilder, '_identity',
                          return_value=(self.pack['records'][0]['inputSha256'], '0' * 64)):
            with self.assertRaisesRegex(ValueError, 'incompatible_tool_daemon'):
                self.seed()
        self.assertFalse(self.store.exists())

    def test_occupied_host_and_late_registration(self):
        self.registry.mkdir()
        state = self.registry / 'registry.json'
        for record in (dict(leases={'one': {}}), dict(leases={}, pending=True)):
            state.write_bytes(cache.norm(record))
            self.assertFalse(cache.is_unused())
        state.write_bytes(cache.norm(dict(leases={})))
        self.assertTrue(cache.is_unused())

        def register():
            (self.registry / 'instances/1').mkdir(parents=True)
            cache.need(cache.is_unused(), 'host_changed')

        with self.assertRaisesRegex(ValueError, 'host_changed'):
            self.seed(register)
        self.assertFalse(any((self.store / 'v1').iterdir()))
        self.assertFalse(any((self.store / 'objects/sha256').iterdir()))

    def test_missing_object_repaired_but_corrupt_object_retained_and_refused(self):
        self.seed()
        obj = next((self.store / 'objects/sha256').iterdir())
        obj.unlink()
        self.assertEqual(cache.audit(self.base, probe=True)['mode'], 'empty')
        self.assertEqual(self.seed()['writes'], 1)
        obj.write_bytes(b'changed')
        before = self.stored()
        with self.assertRaisesRegex(ValueError, 'invalid_object'):
            cache.audit(self.base)
        with self.assertRaisesRegex(ValueError, 'object_conflict'):
            self.seed()
        self.assertEqual(self.stored(), before)

    def test_interruption_between_objects_and_records(self):
        orig = cache.publish_one

        def interrupt(src, dst):
            if dst.parent.name == 'v1':
                raise InterruptedError()
            orig(src, dst)

        with patch.object(cache, 'publish_one', interrupt):
            with self.assertRaises(InterruptedError):
                self.seed()
        self.assertFalse(any((self.store / 'v1').iterdir()))
        self.assertEqual(len(list((self.store / 'objects/sha256').iterdir())), 35)
        self.assertEqual(self.seed()['writes'], 26)
        self.assertEqual(cache.audit(self.base)['manifest'], self.manifest)

    def test_existing_record_and_destination_safety(self):
        self.seed()
        record = self.store / 'v1/daemon.json'
        doc = json.loads(record.read_bytes())
        doc['completedAt'] = '2026-02-01T00:00:00Z'
        record.write_bytes(cache.norm(doc))
        self.assertEqual(self.seed()['writes'], 0)
        self.assertEqual(json.loads(record.read_bytes()), doc)
        record.write_bytes(cache.norm(self.pack['records'][0]))
        with self.assertRaisesRegex(ValueError, 'manifest_conflict'):
            self.seed()
        record.unlink()
        record.symlink_to(self.base / 'scripts/daemon')
        with self.assertRaisesRegex(ValueError, 'unsafe_file'):
            self.seed()
        self.assertTrue(record.is_symlink())


if __name__ == '__main__':
    unittest.main()
