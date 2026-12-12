"""Original current128 graphics API with real temporary files and inode checks."""
import contextlib
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / 'addons/rootfs-graphics/functional-default'

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module); return module

@contextlib.contextmanager
def original_fixture():
    """Use published source128 test fixtures; only OS/image endpoints are mocks."""
    if not hasattr(unittest.TestCase, 'enterContext'):
        raise unittest.SkipTest('Retained original source128 filesystem harness requires Python 3.11+')
    distribution = load('_fresh_default_distribution', HERE.parent / 'functional-source/build_distribution.py')
    manifest = json.loads((HERE.parent / 'functional-source/native' / distribution.FAMILIES['compatible128'][0]).read_bytes())
    names = ('src/xenoid/graphics_patch.py', 'src/xenoid/graphics_abi.py',
             'tests/test_graphics_abi.py', 'tests/test_graphics_patch.py')
    with tempfile.TemporaryDirectory() as name:
        root = Path(name).resolve(); (root / 'xenoid').mkdir(); (root / 'xenoid/__init__.py').write_text('')
        for path in names:
            row = next(r for r in manifest['files'] if r['path'] == path)
            raw = distribution.entry_source(row)
            destination = root / path.replace('src/', '').replace('tests/', '')
            destination.write_bytes(raw)
        saved = {k: v for k, v in sys.modules.items() if k == 'xenoid' or k.startswith('xenoid.') or k in ('test_graphics_patch', 'test_graphics_abi')}
        for k in saved: sys.modules.pop(k)
        sys.path.insert(0, str(root)); fixture = None
        try:
            source = __import__('test_graphics_patch'); fixture = source.GraphicsDefaultTests(); fixture.setUp()
            yield fixture, source.graphics
        finally:
            if fixture is not None: fixture.doCleanups()
            sys.path.remove(str(root))
            for k in list(sys.modules):
                if k == 'xenoid' or k.startswith('xenoid.') or k in ('test_graphics_patch', 'test_graphics_abi'): sys.modules.pop(k)
            sys.modules.update(saved)

class FreshDefaultTests(unittest.TestCase):
    def test_future_default_runs_after_source_close_before_restore_and_original_create_tail(self):
        I = load('_fresh_default_install_order', HERE / 'install.py')
        previous = load('_existing_normal_installer_fixture', ROOT / 'tests/test_functional_default_install.py')
        host = previous.FixtureHost()
        I.transaction(host, fresh_default=lambda: host.events.append('future27') or {'ok': True})
        self.assertLess(host.events.index('record:source128-committed'), host.events.index('future27'))
        self.assertLess(host.events.index('future27'), host.events.index('restore-owned-readers'))
        reused = previous.FixtureHost('128')
        I.transaction(reused, fresh_default=lambda: reused.events.append('future27') or {'ok': True})
        self.assertNotIn('drain-hold', reused.events); self.assertEqual(reused.events.count('future27'), 1)
        pending = previous.FixtureHost('readers-held-128')
        recovery = I.transaction(pending, recover=True,
                                 fresh_default=lambda: self.fail('source recovery replayed default publication'))
        self.assertIn('restore-owned-readers', pending.events)
        self.assertIsNone(recovery['futureGraphicsDefault'])
        main = next(n for n in ast.parse((HERE / 'install.py').read_text()).body if isinstance(n, ast.FunctionDef) and n.name == 'main')
        tail = next(n for n in ast.walk(main) if isinstance(n, ast.If) and any(
            isinstance(v, ast.Constant) and v.value == 'hostSourceReady' for v in ast.walk(n.test)))
        program = compile(ast.Module(body=[tail], type_ignores=[]), '<actual original capacity/create tail>', 'exec')
        for install_only in (True, False):
            calls = []
            def run(args, **kw):
                calls.append((args, kw)); return types.SimpleNamespace(stdout=b'{"schema":"dev.xenoid.fleet.capacity/v1","ok":true,"recommended_count":2,"swap_capacity_ok":true}')
            ns = {'result': {'hostSourceReady': True}, 'args': types.SimpleNamespace(install_only=install_only, recover_owned=False),
                  'prefix': Path('/opt/xenoid-fleet'), 'subprocess': types.SimpleNamespace(run=run), 'json': json,
                  'os': os, 'need': I.need}
            exec(program, ns)
            self.assertEqual(len(calls), 0 if install_only else 2)
            if not install_only:
                self.assertEqual(calls[0][0], ['/opt/xenoid-fleet/xenoid-fleet', 'capacity', '--json'])
                self.assertEqual(calls[1][0], ['/opt/xenoid-fleet/xenoid-fleet', 'create', '1,2', '--if-missing'])

    def test_original_fresh27_selection_old25_unchanged_closed_reuse_and_explicit_undo(self):
        F = load('_fresh_default_test_owner', HERE / 'fresh-default.py')
        with original_fixture() as (fixture, G):
            f = fixture.f; h = f.h; state = h.directory / 'default-owner'; states = h.directory / 'instances'; states.mkdir()
            old = states / '11111111-2222-3333-4444-555555555555' / 'graphics-patch'; old.parent.mkdir(); shutil.copytree(h.state, old)
            old_receipt = (old / G.RECEIPT).read_bytes(); old_inode = h.image.stat().st_ino; old_image = h.image.read_bytes()
            payload = h.root / '.xenoid/imports/rootfs-graphics' / f.new_id
            manifest_hash = hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest()
            def preserve():
                self.assertEqual((old / G.RECEIPT).read_bytes(), old_receipt)
                self.assertEqual(h.image.stat().st_ino, old_inode); self.assertEqual(h.image.read_bytes(), old_image)
                self.assertEqual(h.descriptor.read_bytes(), f.base_manifest_raw)
            alive = {'value': True}
            def process(pid): return {'pid': pid, 'startTicks': '123'} if alive['value'] else None
            with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(), MANIFEST=manifest_hash, PATCH=f.new_id), mock.patch.object(F, 'process', side_effect=process):
                result = F.install(h.root, payload, f.candidate_descriptor, state, states, assert_preserved=preserve, G=(G, {}))
                self.assertTrue(result['futureInstancesOnly']); self.assertEqual(G.manifest(h.root, state_path=old)['id'], f.old_id)
                self.assertEqual(G.manifest(h.root, state_path=fixture.state)['id'], f.new_id)
                with self.assertRaisesRegex(RuntimeError, 'previous_owner_active'):
                    F.install(h.root, payload, f.candidate_descriptor, state, states, assert_preserved=preserve, G=(G, {}))
                alive['value'] = False
                self.assertTrue(F.install(h.root, payload, f.candidate_descriptor, state, states, assert_preserved=preserve, G=(G, {}))['reused'])
                self.assertTrue(F.undo(h.root, state, states, assert_preserved=preserve, G=(G, {}))['futureDefaultRemoved'])
                self.assertTrue(payload.exists()); self.assertEqual(G.manifest(h.root, state_path=old)['id'], f.old_id); preserve()
                with self.assertRaisesRegex(RuntimeError, 'undo_already_consumed'):
                    F.undo(h.root, state, states, assert_preserved=preserve, G=(G, {}))

    def test_original_payload_import_rejects_bad_file_and_partial_owner_is_held(self):
        F = load('_fresh_default_import_test', HERE / 'fresh-default.py')
        with original_fixture() as (fixture, G):
            f = fixture.f; h = f.h; current = h.root / '.xenoid/imports/rootfs-graphics' / f.new_id
            supplied = h.directory / 'supplied'; shutil.copytree(current, supplied); shutil.rmtree(current)
            (supplied / G.INPUT_TARGET).write_bytes(b'wrong')
            with self.assertRaises(G.GraphicsPatchError): F.publish_payload(G, h.root, supplied, G._manifest_path(f.candidate_descriptor))
            self.assertFalse(current.exists())
            (supplied / G.INPUT_TARGET).write_bytes(f.new_payloads[G.INPUT_TARGET])
            self.assertEqual(F.publish_payload(G, h.root, supplied, G._manifest_path(f.candidate_descriptor)), current)
            state = h.directory / 'incomplete-owner'; state.mkdir(); (state / 'owner.json').write_text('{}'); (state / 'owner.json').chmod(0o600)
            with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(), MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id):
                with self.assertRaises(FileNotFoundError):
                    F.install(h.root, supplied, f.candidate_descriptor, state, h.directory / 'absent-instances', assert_preserved=lambda: None, G=(G, {}))
            self.assertFalse(G._default_path(h.root).exists())
            G.activate_default(h.root, candidate_manifest_path=f.candidate_descriptor)
            pointer = G._default_path(h.root)
            wrong = json.loads(pointer.read_bytes()); wrong['patchId'] = f.old_id
            pointer.write_bytes(G.canonical(wrong))
            unowned = h.directory / 'new-owner'
            with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(), MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id):
                with self.assertRaisesRegex(RuntimeError, 'unowned_default_not_adopted'):
                    F.install(h.root, supplied, f.candidate_descriptor, unowned, h.directory / 'absent-instances', assert_preserved=lambda: None, G=(G, {}))
            self.assertFalse(unowned.exists())

    def test_exact_existing_default_is_readonly_without_owner_or_undo_authority(self):
        F = load('_already_correct_default_test', HERE / 'fresh-default.py')
        with original_fixture() as (fixture, G):
            f = fixture.f; h = f.h; fixture.activate(); fixture.apply()
            states = h.directory / 'recorded'; states.mkdir()
            for identity, source in [('11111111-2222-3333-4444-555555555555', h.state),
                                     ('22222222-3333-4444-5555-666666666666', fixture.state)]:
                target = states / identity / 'graphics-patch'; target.parent.mkdir()
                shutil.copytree(source, target)
            state = h.directory / 'never-owned'; pointer = F.pointer_snapshot(G, h.root)
            records = F.existing_states(states); source = h.directory / 'source-proof'
            source.write_bytes(b'current source'); source.chmod(0o600); source_ref = F.read(source)[1]
            before_images = (h.image.read_bytes(), fixture.image.read_bytes())
            with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(),
                                     MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id), \
                 mock.patch.object(F, 'save', side_effect=AssertionError('readonly wrote a record')), \
                 mock.patch.object(F, 'directory', side_effect=AssertionError('readonly made a directory')), \
                 mock.patch.object(F, 'publish_payload', side_effect=AssertionError('readonly copied payload')), \
                 mock.patch.object(G, 'activate_default', side_effect=AssertionError('readonly activated default')):
                for _ in range(2):
                    result = F.install(h.root, h.directory / 'unused-supplied', f.candidate_descriptor,
                                       state, states, assert_preserved=lambda: None, G=(G, {'source': source_ref}))
                    self.assertTrue(result['ok'] and result['readOnly'] and result['alreadySelected'])
                    self.assertEqual(result['schema'], 'dev.xenoid.existing-graphics-default-readonly/v1')
                    self.assertFalse(result['ownershipAdopted'] or result['rollbackAuthorityCreated'] or result['publicationPerformed'])
                    self.assertNotIn('ownerRef', result); self.assertNotIn('intentRef', result)
                    self.assertEqual(result['defaultBefore'], pointer); self.assertEqual(result['defaultAfter'], pointer)
                    self.assertEqual(len(result['payloadRefs']), 27); self.assertEqual(len(result['recordedSelectionSha256']), 2)
                    self.assertFalse(state.exists())
            self.assertEqual(F.existing_states(states), records)
            self.assertEqual((h.image.read_bytes(), fixture.image.read_bytes()), before_images)
            self.assertEqual(G.manifest(h.root, state_path=states / '11111111-2222-3333-4444-555555555555/graphics-patch')['id'], f.old_id)
            self.assertEqual(G.manifest(h.root, state_path=states / '22222222-3333-4444-5555-666666666666/graphics-patch')['id'], f.new_id)
            with self.assertRaises(FileNotFoundError):
                F.undo(h.root, state, states, assert_preserved=lambda: None, G=(G, {'source': source_ref}))

    def test_existing_default_requires_unchanged_payload_manifest_pointer_source_and_records(self):
        F = load('_existing_default_drift_test', HERE / 'fresh-default.py')
        for fault in ('pointer', 'versioned', 'payload', 'source', 'record'):
            with self.subTest(fault=fault), original_fixture() as (fixture, G):
                f = fixture.f; h = f.h; fixture.activate()
                states = h.directory / 'recorded'; target = states / '11111111-2222-3333-4444-555555555555/graphics-patch'
                target.parent.mkdir(parents=True); shutil.copytree(h.state, target)
                source = h.directory / 'source-proof'; source.write_bytes(b'current source'); source.chmod(0o600)
                source_ref = F.read(source)[1]; state = h.directory / 'never-owned'; calls = []
                paths = {'pointer': G._default_path(h.root), 'versioned': G._versioned_path(h.root, f.new_id),
                         'payload': h.root / '.xenoid/imports/rootfs-graphics' / f.new_id / G.INPUT_TARGET,
                         'source': source, 'record': target / G.RECEIPT}
                def preserve():
                    calls.append(None)
                    if len(calls) == 2:
                        path = paths[fault]; replacement = path.with_name(path.name + '.replacement')
                        replacement.write_bytes(path.read_bytes()); replacement.chmod(path.stat().st_mode & 0o777)
                        replacement.replace(path)
                with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(),
                                         MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id):
                    with self.assertRaisesRegex(RuntimeError, 'physical_reference_changed|instance_history_changed'):
                        F.install(h.root, h.directory / 'unused', f.candidate_descriptor, state, states,
                                  assert_preserved=preserve, G=(G, {'source': source_ref}))
                self.assertFalse(state.exists())

    def test_existing_default_retains_legacy_disabled_marker_without_resolving_inactive_manifest(self):
        F = load('_existing_default_disabled_test', HERE / 'fresh-default.py')
        with original_fixture() as (fixture, G):
            f = fixture.f; h = f.h; fixture.activate()
            states = h.directory / 'recorded'; states.mkdir()
            active = states / '11111111-2222-3333-4444-555555555555' / 'graphics-patch'
            active.parent.mkdir(); shutil.copytree(h.state, active)
            disabled = states / 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee' / 'graphics-patch'
            disabled.mkdir(parents=True, mode=0o700)
            # Original legacy disable format, with no bound inactive manifest.
            marker = {'schema': G.DISABLED_SCHEMA, 'enabled': False, 'patchId': 'b' * 64}
            path = disabled / G.DISABLED; path.write_bytes(G.canonical(marker)); path.chmod(0o600)
            records = F.existing_states(states); pointer = F.pointer_snapshot(G, h.root)
            images = (h.image.read_bytes(), fixture.image.read_bytes())
            with self.assertRaisesRegex(G.GraphicsPatchError, 'versioned_manifest_unbound'):
                G.manifest(h.root, state_path=disabled)
            self.assertFalse(G.enabled(h.root, disabled))
            state = h.directory / 'never-owned'
            with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(),
                                     MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id), \
                 mock.patch.object(F, 'save', side_effect=AssertionError('readonly wrote a record')), \
                 mock.patch.object(F, 'directory', side_effect=AssertionError('readonly made a directory')), \
                 mock.patch.object(F, 'publish_payload', side_effect=AssertionError('readonly copied payload')), \
                 mock.patch.object(G, 'activate_default', side_effect=AssertionError('readonly activated default')):
                result = F.install(h.root, h.directory / 'unused', f.candidate_descriptor, state, states,
                                   assert_preserved=lambda: None, G=(G, {}))
            self.assertTrue(result['readOnly'] and result['alreadySelected'])
            self.assertFalse(result['ownershipAdopted'] or result['rollbackAuthorityCreated'])
            self.assertEqual(F.recorded_selection(G, h.root, disabled),
                             {'enabled': False, 'disabledMarker': marker})
            self.assertEqual(F.recorded_selection(G, h.root, active), G.manifest(h.root, state_path=active))
            self.assertEqual(F.existing_states(states), records)
            self.assertEqual(F.pointer_snapshot(G, h.root), pointer)
            self.assertEqual((h.image.read_bytes(), fixture.image.read_bytes()), images)
            self.assertFalse(state.exists()); self.assertFalse(G.enabled(h.root, disabled))

    def test_existing_default_refuses_invalid_active_or_disabled_history(self):
        F = load('_existing_default_invalid_history_test', HERE / 'fresh-default.py')
        for fault in ('active-unbound', 'disabled-invalid'):
            with self.subTest(fault=fault), original_fixture() as (fixture, G):
                f = fixture.f; h = f.h; fixture.activate()
                states = h.directory / 'recorded'
                target = states / 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee' / 'graphics-patch'
                target.mkdir(parents=True, mode=0o700)
                if fault == 'active-unbound':
                    receipt = json.loads((h.state / G.RECEIPT).read_bytes())
                    receipt['patchId'] = 'b' * 64
                    receipt.pop('versionedManifestSha256', None)
                    path = target / G.RECEIPT; path.write_bytes(G.canonical(receipt))
                else:
                    path = target / G.DISABLED
                    path.write_bytes(G.canonical({'schema': G.DISABLED_SCHEMA, 'enabled': True, 'patchId': 'b' * 64}))
                path.chmod(0o600); records = F.existing_states(states)
                state = h.directory / 'never-owned'
                with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(),
                                         MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id):
                    with self.assertRaises(G.GraphicsPatchError):
                        F.install(h.root, h.directory / 'unused', f.candidate_descriptor, state, states,
                                  assert_preserved=lambda: None, G=(G, {}))
                self.assertEqual(F.existing_states(states), records); self.assertFalse(state.exists())

    def test_existing_default_refuses_changed_disabled_marker(self):
        F = load('_existing_default_disabled_drift_test', HERE / 'fresh-default.py')
        with original_fixture() as (fixture, G):
            f = fixture.f; h = f.h; fixture.activate()
            states = h.directory / 'recorded'
            target = states / 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee' / 'graphics-patch'
            target.mkdir(parents=True, mode=0o700); path = target / G.DISABLED
            path.write_bytes(G.canonical({'schema': G.DISABLED_SCHEMA, 'enabled': False, 'patchId': 'b' * 64})); path.chmod(0o600)
            calls = []
            def preserve():
                calls.append(None)
                if len(calls) == 2:
                    replacement = path.with_name('replacement')
                    replacement.write_bytes(path.read_bytes()); replacement.chmod(0o600); replacement.replace(path)
            state = h.directory / 'never-owned'
            with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(),
                                     MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id):
                with self.assertRaisesRegex(RuntimeError, 'instance_history_changed'):
                    F.install(h.root, h.directory / 'unused', f.candidate_descriptor, state, states,
                              assert_preserved=preserve, G=(G, {}))
            self.assertFalse(state.exists())

    def test_existing_default_refuses_bad_current_payload_or_unclosed_local_state(self):
        F = load('_existing_default_invalid_test', HERE / 'fresh-default.py')
        for fault in ('payload', 'manifest', 'partial-owner'):
            with self.subTest(fault=fault), original_fixture() as (fixture, G):
                f = fixture.f; h = f.h; fixture.activate(); state = h.directory / 'owner'
                if fault == 'payload':
                    (h.root / '.xenoid/imports/rootfs-graphics' / f.new_id / G.INPUT_TARGET).write_bytes(b'bad')
                elif fault == 'manifest': G._versioned_path(h.root, f.new_id).write_bytes(b'{}')
                else:
                    state.mkdir(); (state / 'owner.json').write_text('{}'); (state / 'owner.json').chmod(0o600)
                with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(),
                                         MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id):
                    with self.assertRaises((G.GraphicsPatchError, RuntimeError, FileNotFoundError)):
                        F.install(h.root, h.directory / 'unused', f.candidate_descriptor, state,
                                  h.directory / 'absent-states', assert_preserved=lambda: None, G=(G, {}))
                self.assertFalse((state / 'result.json').exists())

    def test_same_bytes_replacement_of_owned_pointer_refuses_reuse(self):
        F = load('_fresh_default_pointer_test', HERE / 'fresh-default.py')
        with original_fixture() as (fixture, G):
            f = fixture.f; h = f.h; state = h.directory / 'owner'; payload = h.root / '.xenoid/imports/rootfs-graphics' / f.new_id
            with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(), MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id), mock.patch.object(F, 'process', side_effect=lambda pid: {'pid': pid, 'startTicks': '1'}):
                F.install(h.root, payload, f.candidate_descriptor, state, h.directory / 'absent-instances', assert_preserved=lambda: None, G=(G, {}))
            pointer = G._default_path(h.root); replacement = pointer.with_name('replacement'); replacement.write_bytes(pointer.read_bytes()); replacement.chmod(0o600); replacement.replace(pointer)
            with mock.patch.multiple(F, BASE=hashlib.sha256(f.base_manifest_raw).hexdigest(), MANIFEST=hashlib.sha256(f.candidate_descriptor.read_bytes()).hexdigest(), PATCH=f.new_id), mock.patch.object(F, 'process', return_value=None):
                with self.assertRaisesRegex(RuntimeError, 'closed_same_release'):
                    F.install(h.root, payload, f.candidate_descriptor, state, h.directory / 'absent-instances', assert_preserved=lambda: None, G=(G, {}))

if __name__ == '__main__': unittest.main()
