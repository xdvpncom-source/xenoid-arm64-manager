#!/usr/bin/env python3
"""Normal source128 install after the pinned v54/113 bootstrap; same image/input.

Candidate release metadata cannot activate this path. All source publication,
backup and partial recovery is delegated to the unchanged original owners.
"""
import argparse
import ast
import copy
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
NATIVE = '0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965'
SDK = 'ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019'
LEGACY_NATIVE = '6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f'
LEGACY_SDK = '7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'
WORKER = '73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356'
SCHEMA = 'dev.xenoid.normal-functional-default-install/v1'
TAG = 'rootfs-graphics-addon-v3'


def need(value, code):
    if not value:
        raise RuntimeError('functional_default_' + code)


def sha(raw): return hashlib.sha256(raw).hexdigest()


def load(name, path, pin):
    raw = Path(path).read_bytes()
    need((sha(raw), len(raw)) == tuple(pin), 'exact_owner_or_provider_source')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def release(raw, expected_sha, *, check=False):
    need(sha(raw) == expected_sha, 'release_metadata_digest')
    value = json.loads(raw)
    need(value['schema'] == 'dev.xenoid.normal-functional-default-release/v1'
         and value['tag'] == TAG and value['baseRelease'] == 'v0.1.54'
         and value['target'] == {'native': NATIVE, 'sdk': SDK, 'worker': WORKER, 'sourceFiles': 128,
                                'graphicsManifestSha256': 'd22029150723e45cd336d3d7e909605ce38f329c14e7b139ad9991f0359913c8'},
         'coherent_final_source_sdk_and_canonical25')
    need(check or (value['runtimeQualified'] is True and value['defaultActivation'] is True
                   and value['qualification'] is not None), 'candidate_not_activated')
    need(value['freshGraphicsDefault'] == {
        'patchId': '4349e17d77942f3f2205105002f3c161a38dde663396f962f26b0e78593022f0',
        'manifestSha256': '63234058e7ac2fe83a2cddd364e44e7f4521171601664855b3d3324a66680ec4',
        'files': 27, 'futureUnrecordedInstancesOnly': True,
        'existingReceiptJournalAndDisableSelectionWins': True}, 'future_only_graphics_selection')
    return value


def final_observation(value):
    need(value.get('ok') is True and value.get('readOnly') is True and value.get('state') == 'committed'
         and value.get('manifestSha256') == SDK and value.get('nativeFilesVerified') == 128
         and value.get('sdkSha256') == WORKER and value.get('sdkChanges') == value.get('registrationChanges') == 0,
         'original_normal128_observer_required')
    return value


def normal_host_class(outer):
    """Keep the old owner untouched; add exact991 only to its gate pin set."""
    raw = outer.read(Path(outer.__file__), 2 * 1024**2)
    need(sha(raw) == 'f7ba1691f3cba5a708fb048b376d2ae039ca152b1152ab3d88a648a852423d9b', 'original_drain_owner')
    cls, = [n for n in ast.parse(raw).body if isinstance(n, ast.ClassDef) and n.name == 'Host']
    original, = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_graphics_gate_initializer']
    node = copy.deepcopy(original)
    targets = [n for n in ast.walk(node) if isinstance(n, ast.Set) and len(n.elts) == 1
               and isinstance(n.elts[0], ast.Constant) and n.elts[0].value ==
               '3dde4657f65bb41f2c972666d9645db8c24ca2e50df242889e38515759f01dcc']
    need(len(targets) == 1, 'one_legacy_helper_pin_set')
    targets[0].elts.append(ast.copy_location(ast.Constant(value=
        '991e57fc5c43b07eea6c3f82611100f8989a36a82a61ed6f0015e07baae46bab'), targets[0].elts[0]))
    namespace = dict(outer.__dict__)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
                 '<normal128 exact inactive-gate hash specialization>', 'exec'), namespace)
    return type('NormalFunctionalHost', (outer.Host,),
                {'_graphics_gate_initializer': namespace['_graphics_gate_initializer']})


def transaction(host, *, recover=False, fresh_default=None):
    """Finite lifecycle seam shared by real host and filesystem regression tests."""
    state = host.inspect()
    if state in {'readers-held-base', 'readers-held-113', 'readers-held-128'}:
        need(recover, 'owned_reader_restoration_requires_explicit_recovery')
        with host.drained():
            host.quiescent(); before = host.snapshot()
            if state == 'readers-held-base':
                host.bootstrap(); host.quiescent(); host.compare(before, host.snapshot())
            observed = host.observe()
            if state == 'readers-held-128': final_observation(observed)
            host.compare(before, host.snapshot())
            # Explicit source/reader recovery never retries a separate default
            # publication whose owner may have stopped at an unknown phase.
            fresh = None
            host.restore(); host.after_restore(before)
            host.record('complete', {'sourceObservation': observed, 'ownedReaderRecovery': True})
        return {'schema': SCHEMA, 'ok': True, 'hostSourceReady': state == 'readers-held-128',
                    'sourceObservation': observed, 'ownedReaderRecovery': True, 'newDeviceCreated': False,
                    'futureGraphicsDefault': fresh}
    if state == '128' and not recover:
        before = host.snapshot(); observed = final_observation(host.observe())
        host.compare(before, host.snapshot()); fresh = fresh_default() if fresh_default is not None else None
        return {'schema': SCHEMA, 'ok': True, 'reused': True, 'hostSourceReady': True,
                'sourceObservation': observed, 'newDeviceCreated': False, 'sdkOrDeviceControlsPerformed': False,
                'futureGraphicsDefault': fresh}
    need(state != 'partial' or recover, 'owned_partial_requires_explicit_recovery')
    with host.drained():
        host.quiescent(); before = host.snapshot(); host.record('before', before)
        preserve = lambda: host.compare(before, host.snapshot())
        if recover:
            need(state == 'partial', 'partial_owned_transition_required')
            result = host.recover(assert_quiescent=host.quiescent, assert_preserved=preserve)
            preserve(); host.record('recovered-source-held', result)
            return {'schema': SCHEMA, 'ok': True, 'hostSourceReady': False,
                    'originalRecovery': result, 'sdkIntentionallyHeld': True,
                    'automaticPromoteOrReplayPermitted': False, 'newDeviceCreated': False}
        need(state in {'base', '113'}, 'recognized_base_or_public113_required')
        if state == 'base':
            host.record('legacy-bootstrap-intent', {'finalDefaultReady': False})
            host.bootstrap(); host.quiescent(); preserve()
        need(host.inspect() == '113', 'original_committed113_bootstrap_required')
        host.record('typed128-intent', {'native': NATIVE, 'sdk': SDK, 'parent': LEGACY_NATIVE})
        result = host.promote(assert_quiescent=host.quiescent, assert_preserved=preserve)
        host.quiescent(); preserve(); observed = final_observation(host.observe())
        host.record('source128-committed', {'originalTransition': result, 'sourceObservation': observed})
        fresh = fresh_default() if fresh_default is not None else None
        # Restore only the originally active eligible readers, never enable flags.
        host.restore(); host.after_restore(before); host.record('complete', {'sourceObservation': observed})
        return {'schema': SCHEMA, 'ok': True, 'reused': False, 'hostSourceReady': True,
                'sourceObservation': observed, 'originalTransition': result,
                'bootstrap113HistoryRetained': True, 'baseImageOrTouchChanged': False,
                'graphics25UpgradedTo27': False, 'newDeviceCreated': False, 'futureGraphicsDefault': fresh}


class Host:
    def __init__(self, outer, provider, package, metadata, family, upstream, state):
        self.O = outer; self.P = provider; self.package = package; self.metadata = metadata
        self.family = family; self.upstream = upstream; self.state = state
        self.base = Path('/opt/xenoid-fleet/panel-scripts')
        self.host = normal_host_class(outer)(upstream, outer.GRAPHICS_ADDON)
        self.restore_names = []
        self.own_reader_plan = False
        self.source, self.sdk = outer.functional_source_components(package / 'source', package / 'sdk')
        _, self.compat, self.transition, self.owner = self.source.functional_source_modules(sdk_root=package / 'sdk')
        self.new_native = (family / 'nativebundle/manifest.json').read_bytes()
        self.new_sdk = (family / 'sdk-manifest.json').read_bytes()
        self.parent = (package / 'source/nativebundle/manifest.json').read_bytes()
        need(sha(self.new_native) == NATIVE and sha(self.new_sdk) == SDK and sha(self.parent) == LEGACY_NATIVE,
             'exact_bootstrap_and_final_pair')
        self.manifest = self.owner.load_bundle(family / 'nativebundle', NATIVE)

    def inspect(self):
        history = self.base.parent / 'functional-source-history' / SDK
        if os.path.lexists(history) and not (history / 'result.json').is_file(): return 'partial'
        pointer = self.base / '.sdk-compat-overlay.json'
        if not os.path.lexists(pointer): return 'readers-held-base' if self.readers_pending() else 'base'
        raw, mode = self.compat.regular(pointer)
        value = self.compat.doc(raw)
        need(mode == 0o600 and value.get('schema') == self.compat.SDK_SCHEMA, 'actual_sdk_pointer')
        selected = value.get('manifestSha256')
        if selected == SDK:
            final_observation(self.observe())
            return 'readers-held-128' if self.readers_pending() else '128'
        need(selected == LEGACY_SDK, 'unsupported_source_family_not_downgraded')
        observed = self.observe()
        need(observed['ok'] is True and observed['readOnly'] is True and observed['state'] == 'committed'
             and observed['manifestSha256'] == LEGACY_SDK and observed['nativeFilesVerified'] == 113,
             'actual_public113_parent')
        return 'readers-held-113' if self.readers_pending() else '113'

    def readers_pending(self):
        if self.own_reader_plan: return False
        plan = self.state / 'reader-plan.json'; complete = self.state / 'complete.json'
        if not plan.is_file(): return False
        if not complete.is_file(): return True
        value = self.O.document(self.O.read(complete, 131072))
        return value.get('readerPlanSha256') != sha(self.O.read(plan, 131072))

    def observe(self):
        value = self.source.observe_registered_source(self.base, self.upstream, sdk_root=self.package / 'sdk')
        if value.get('manifestSha256') == SDK:
            path = self.base.parent / 'functional-source-history' / SDK / 'owner.json'
            raw, mode = self.compat.regular(path)
            source_owner = self.compat.doc(raw)
            need(mode == 0o600 and source_owner.get('schema') == self.transition.SCHEMA
                 and source_owner.get('sdk') == SDK and source_owner.get('native') == NATIVE, 'actual128_source_owner')
            admit_source_owner(source_owner['owner'], own_transaction=self.own_reader_plan)
        return value

    def snapshot(self): return self.P.snapshot(self.upstream)
    def compare(self, before, after): return self.P.compare(before, after)

    def record(self, name, value):
        need(re.fullmatch('[a-z0-9-]+', name), 'record_name')
        if name == 'complete':
            value = {**value, 'readerPlanSha256': sha(self.O.read(self.state / 'reader-plan.json', 131072))}
        self.O.atomic(self.state / (name + '.json'), value)

    @contextlib.contextmanager
    def drained(self):
        units = self.host.units()
        with self.host.drain(units) as drained:
            units = self.host.units()
            pending = self.readers_pending()
            names = sorted(name for name, active in units.items()
                if active in self.O.RUNNING and name not in self.O.SERVICES
                and name not in drained['completedWorkers'])
            if pending:
                plan = self.O.document(self.O.read(self.state / 'reader-plan.json', 131072))
                need(plan['schema'] == SCHEMA and plan['native'] == NATIVE and plan['sdk'] == SDK
                     and set(plan['restore']) <= set(self.O.TIMERS) | {n for n in plan['restore'] if self.O.WORKER.fullmatch(n)},
                     'owned_reader_plan_scope')
                need(process(plan['owner']['pid']) != plan['owner'], 'old_reader_owner_still_live')
                need(self.P.sdk_enablement() == plan['sdkEnablement'], 'reader_enablement_intent_changed')
                self.restore_names = plan['restore']
            else:
                self.restore_names = names
                self.record('reader-plan', {'schema': SCHEMA, 'native': NATIVE, 'sdk': SDK,
                            'owner': process(os.getpid()), 'restore': names, 'sdkEnablement': self.P.sdk_enablement()})
            self.host.control('stop', list(self.O.TIMERS))
            self.host.control('stop', sorted(set(self.O.SERVICES) | {name for name, active in units.items()
                                      if self.O.WORKER.fullmatch(name) and active in self.O.BUSY}))
            self.quiescent()
            self.own_reader_plan = True
            try:
                with self.P.hold(self.upstream): yield
            finally:
                self.own_reader_plan = False

    def quiescent(self):
        units = self.host.units()
        need(all(active not in self.O.BUSY for active in units.values()), 'readers_not_quiescent')
        self.P.closed_units(sorted(set(self.O.TIMERS + self.O.SERVICES) |
                                  {name for name in units if self.O.WORKER.fullmatch(name)}))
        need(not os.path.lexists('/opt/xenoid-fleet/input-addon/prestart.json'), 'no_input_descriptor_activation')

    def bootstrap(self):
        original = self.host; deferred = self
        class NoEarlyRestore:
            def __getattr__(self, name): return getattr(original, name)
            def control(self, action, names):
                if action == 'start':
                    deferred.restore_names = sorted(set(deferred.restore_names) | set(names))
                else: original.control(action, names)
        return self.O.install(self.package, self.metadata, self.state / 'legacy-bootstrap', NoEarlyRestore())

    def promote(self, **guards):
        plan = self.owner.inspect(self.upstream, self.manifest)
        payload = {row['record']['path']: (self.family / 'nativebundle/source' / row['record']['path']).read_bytes()
                   for row in plan if row['change']}
        payload['@manager/qa_graphics.py'] = (self.family / self.manifest['rootfs_graphics_addon']['path']).read_bytes()
        return self.source.promote_registered_source(self.upstream, self.base, self.new_native, self.new_sdk,
            payload, self.parent, self.family / 'nativebundle', sdk_root=self.package / 'sdk',
            parent_evidence=None, **guards)

    def recover(self, **guards):
        return self.transition.recover_partial(self.upstream, self.base, SDK, self.compat, self.owner, **guards)

    def restore(self):
        self.host.control('start', [n for n in self.restore_names if n not in self.O.TIMERS])
        self.host.control('start', [n for n in self.restore_names if n in self.O.TIMERS])

    def after_restore(self, before):
        if not self.restore_names:
            self.compare(before, self.snapshot())
        else:
            # Authorized restored workers may immediately perform their own
            # ordinary iterations. No post-resume whole-data equality is claimed.
            need(self.P.sdk_enablement() == before['sdkEnablement'], 'restored_enablement_changed')


def process(pid):
    try: raw = Path('/proc', str(pid), 'stat').read_bytes()
    except FileNotFoundError: return None
    need(len(raw) <= 8192, 'process_bound')
    fields = raw[raw.rfind(b')') + 2:].split()
    need(len(fields) > 19, 'process_shape')
    if fields[0] in (b'Z', b'X'): return None
    return {'pid': pid, 'startTicks': fields[19].decode()}


def admit_source_owner(owner, *, own_transaction=False):
    need(type(owner) is dict and set(owner) == {'pid', 'startTicks'}
         and type(owner['pid']) is int and owner['pid'] > 1 and re.fullmatch('[0-9]+', owner['startTicks']),
         'source_owner_generation')
    observed = process(owner['pid'])
    need(observed != owner or (own_transaction and owner == process(os.getpid())),
         'source_publisher_still_active')


def checked_assets(manifest, directory):
    out = {}
    for role, row in manifest['archives'].items():
        need(re.fullmatch('[a-zA-Z0-9._-]+', row['file']) and 0 < row['bytes'] <= 128 * 1024**2, 'archive_scope')
        path = directory / row['file']; raw = path.read_bytes()
        need((sha(raw), len(raw)) == (row['sha256'], row['bytes']), 'declared_archive_pin')
        out[role] = raw
    need(set(out) == {'bootstrapSource', 'bootstrapSdk', 'canonical25Payload', 'functional128', 'fresh27Payload'}, 'exact_five_archives')
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path); parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--asset-root', required=True, type=Path)
    parser.add_argument('--install-only', action='store_true'); parser.add_argument('--check', action='store_true')
    parser.add_argument('--accept-android-licenses', action='store_true'); parser.add_argument('--recover-owned', action='store_true')
    args = parser.parse_args(); need(os.geteuid() == 0, 'root_required')
    m = release(args.manifest.read_bytes(), args.manifest_sha256, check=args.check)
    O = load('_unchanged_normal113_bootstrap', HERE / 'legacy-install-addon.py',
             ('f7ba1691f3cba5a708fb048b376d2ae039ca152b1152ab3d88a648a852423d9b', 60509))
    P = load('_normal_default_plain_preservation', HERE / 'preservation.py',
             (m['codeFiles']['preservation.py']['sha256'], m['codeFiles']['preservation.py']['bytes']))
    archives = checked_assets(m, args.asset_root)
    with tempfile.TemporaryDirectory(prefix='xenoid-functional-default-') as tmp:
        root = Path(tmp).resolve(strict=True); package = root / 'bootstrap'; package.mkdir(mode=0o700)
        for role, name, bound in (('bootstrapSource', 'source', 32), ('bootstrapSdk', 'sdk', 3), ('canonical25Payload', 'payload', 192)):
            O.extract(archives[role], package / name, maximum=bound * 1024**2)
        family = root / 'functional128'; O.extract(archives['functional128'], family, maximum=32 * 1024**2)
        fresh_payload = root / 'fresh27'; O.extract(archives['fresh27Payload'], fresh_payload, maximum=192 * 1024**2)
        F = load('_normal_future_only_default', HERE / 'fresh-default.py',
                 (m['codeFiles']['fresh-default.py']['sha256'], m['codeFiles']['fresh-default.py']['bytes']))
        fresh_manifest = HERE / 'fresh27-manifest.json'
        F.validate(family / 'nativebundle/source', fresh_payload, fresh_manifest)
        info = json.loads((package / 'source/distribution.json').read_bytes())
        metadata = {'nativeManifestSha256': LEGACY_NATIVE, 'sourceBaseTree': info['sourceBaseTree'],
                    'files': [{'path': name, 'sha256': m['archives'][role]['sha256'], 'bytes': m['archives'][role]['bytes']}
                              for role, name in (('bootstrapSource', O.SOURCE), ('bootstrapSdk', O.SDK), ('canonical25Payload', O.PAYLOAD))]}
        O.validate_package(package, metadata)
        need(sha((family / 'nativebundle/manifest.json').read_bytes()) == NATIVE
             and sha((family / 'sdk-manifest.json').read_bytes()) == SDK, 'full128_family_archive')
        if args.check:
            return {'schema': SCHEMA, 'ok': True, 'check': True, 'defaultActivated': False,
                    'runtimeCommandsExecuted': False, 'sourcePublicationOrDeviceCreationPerformed': False}
        prefix = Path('/opt/xenoid-fleet'); upstream = prefix / 'upstream'
        if not (prefix / 'xenoid-fleet').exists():
            need(sha(O.read(HERE / 'base-install-v54.sh', 2 * 1024**2)) ==
                 'c2c2360479a159072c060be1d80746d80a58d8fbfadc5a1571f337d30ce50a7d', 'original_v54_bootstrap_script')
            command = ['bash', str(HERE / 'base-install-v54.sh'), '--install-only']
            if args.accept_android_licenses: command.append('--accept-android-licenses')
            subprocess.run(command, check=True)
        cli, cli_ref = P.read(prefix / 'xenoid-fleet', 2 * 1024**2)
        need(sha(cli) == 'aa60d00c5eb1a076da171bd84abb917afb2e8f7ae44db27b0c7d6b66f321142a', 'exact_v54_cli')
        version = subprocess.run([str(prefix / 'xenoid-fleet'), '--version'], capture_output=True, timeout=15, check=True)
        need(version.stdout.strip() == b'xenoid-fleet v0.1.54', 'verified_v54_base_required')
        state = prefix / 'functional-default'
        O.private_directory(state); O.sync_directory(state); O.sync_directory(state.parent)
        with O.install_lock(state):
            host = Host(O, P, package, metadata, family, upstream, state)
            def fresh_default():
                # The original source transaction already owns these locks;
                # read-only128 reuse acquires them without stopping any reader.
                lease = contextlib.nullcontext() if host.own_reader_plan else P.hold(upstream)
                with lease:
                    before = host.snapshot()
                    preserve = lambda: host.compare(before, host.snapshot())
                    return F.install(upstream, fresh_payload, fresh_manifest,
                                     state / 'fresh-default', P.STATE / 'instances', assert_preserved=preserve)
            host.host.prerequisite(); result = transaction(host, recover=args.recover_owned, fresh_default=fresh_default)
        if result.get('hostSourceReady') is True and not args.install_only and not args.recover_owned:
            capacity = subprocess.run([str(prefix / 'xenoid-fleet'), 'capacity', '--json'], capture_output=True, timeout=30, check=True)
            value = json.loads(capacity.stdout); count = value.get('recommended_count')
            need(value.get('schema') == 'dev.xenoid.fleet.capacity/v1' and value.get('ok') is True
                 and type(count) is int and count >= 0 and (value.get('swap_capacity_ok') is True or count == 0), 'original_capacity_contract')
            if count:
                env = {k: v for k, v in os.environ.items() if k not in
                       ('XENOID_EXPECT_INSTANCE_ID', 'XENOID_INSTANCE', 'XENOID_FLEET_UPSTREAM')}
                subprocess.run([str(prefix / 'xenoid-fleet'), 'create', ','.join(str(i) for i in range(1, count + 1)), '--if-missing'], check=True, env=env)
            result['officialCreateAfterCommitted128Invoked'] = count > 0
        return result


if __name__ == '__main__':
    print(json.dumps(main(), sort_keys=True, separators=(',', ':')), flush=True)
