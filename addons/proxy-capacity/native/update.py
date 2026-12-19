#!/usr/bin/env python3
"""Forward-only engine release. Use explicit rollback or recover after an interrupted write.

The controller verifies the loaded reader and passes that digest through the
authenticated installer. No service activation, proxy configuration, APK,
image, or guest lifecycle mutation belongs to this source transaction.
"""
import argparse
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import types
import zlib

BLOBS = {}
HOME = Path('/opt/xenoid-fleet')
ENGINE = 'scripts/xenoid-proxy-engine.py'
NATIVE_KEY = 'nativebundle/manifest.json'
SDK_KEY = 'sdk-manifest.json'
PREFIX = 'nativebundle/source/'


def need(ok, reason):
    if not ok:
        raise RuntimeError('engine_update_' + reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_blob(name):
    pin, data = BLOBS[name]
    raw = zlib.decompress(base64.b64decode(data, validate=True))
    need(sha(raw) == pin, 'embedded_pin')
    return raw


def module(name):
    obj = types.ModuleType('_pinned_' + name)
    obj.__file__ = str(Path(__file__).with_name(name + '.py'))
    exec(compile(read_blob(name), obj.__file__, 'exec', dont_inherit=True), obj.__dict__)
    return obj


def stamp(s):
    return (s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid, s.st_nlink, s.st_size,
            s.st_mtime_ns, s.st_ctime_ns)


# Two independent namespaces retain the historical owner and its original pins.
PREVIOUS = module('transition')
CURRENT = module('transition')
CURRENT.REVIEWED = sha(read_blob('report'))
CURRENT.SCHEMA = 'dev.xenoid.engine-source-transition/v1'
PRIOR = json.loads(read_blob('prior'))
REPORT = json.loads(read_blob('report'))
need(PREVIOUS.REVIEWED == sha(read_blob('prior')), 'prior_pin')


def configure(obj, home, report, entries, parent, registry, source, owner):
    obj.r, obj.t, obj.owner, obj.stamp = registry, source, owner, stamp
    obj.report, obj.entries, obj.parent = report, entries, parent
    obj.uid = os.geteuid()
    obj.home, obj.base, obj.upstream = home, home / 'panel-scripts', home / 'upstream'
    obj.sdk, obj.native = report['sdk'], report['native']
    obj.b = types.SimpleNamespace(
        NATIVE_KEY=NATIVE_KEY, SDK_KEY=SDK_KEY, PREFIX=PREFIX, WORKER=report['workerSha256'],
        PATHS=tuple(r['path'] for r in report['changes']),
        PARENT=report['parentNative'], PARENT_SDK=report['parentSdk'],
        CANARY_NATIVE=PRIOR['preservedCanary']['native'], CANARY_SDK=PRIOR['preservedCanary']['sdk'])
    for family, native, sdk in [(entries, obj.native, obj.sdk), (parent, obj.b.PARENT, obj.b.PARENT_SDK)]:
        need(sha(family[NATIVE_KEY][0]) == native and sha(family[SDK_KEY][0]) == sdk, 'family_pin')
    obj.t.SOURCE_PROFILES[obj.native] = dict(
        sdk=obj.sdk, parentNative=obj.b.PARENT, parentSdk=obj.b.PARENT_SDK,
        count=128, parentKind='functional', parentCount=128)
    obj.t.source_profile(obj.r, obj.native)
    obj.gfx, obj.sdk_pointer = obj.base / obj.r.POINTER, obj.base / obj.r.SDK_POINTER
    obj.history = home / 'functional-source-history'
    obj.operation = obj.history / obj.sdk
    obj.journals = obj.upstream / '.xenoid/native-source-bundles'
    obj.targets = [obj.upstream / p for p in obj.b.PATHS] + [obj.gfx, obj.sdk_pointer]
    obj.untouched = {obj.upstream / row['path'] for row in obj.r.doc(parent[NATIVE_KEY][0])['files']
                     if row['path'] not in obj.b.PATHS}
    for path in (home, obj.base, obj.upstream, obj.history, obj.journals):
        obj.directory(path)


class Update(CURRENT.Transition):
    def __init__(self, home):
        def metadata(prefix):
            return {NATIVE_KEY: (read_blob(prefix + 'native'), 0o644),
                    SDK_KEY: (read_blob(prefix + 'sdk'), 0o644)}

        reg, source, owner = module('reader'), module('source'), module('owner')
        need(sha(read_blob('reader')) == REPORT['readerSha256'], 'reader_pin')
        self.prior = PREVIOUS.Transition.__new__(PREVIOUS.Transition)
        old = metadata('old_')
        configure(self.prior, home, PRIOR, old, metadata('parent_'), reg, source, owner)
        new = metadata('')
        configure(self, home, REPORT, new, old, reg, source, owner)
        need(self.b.PATHS == (ENGINE,), 'scope')
        # Construct the bundle exclusively from the verified release row and
        # the 127 pinned, unmodified files already present on this host.
        for row in reg.doc(old[NATIVE_KEY][0])['files']:
            path = row['path']
            if path == ENGINE:
                item = (read_blob('old_engine'), 0o755)
                new[PREFIX + path] = (read_blob('engine'), 0o755)
            else:
                item = reg.regular(self.upstream / path, owner=self.uid)
                new[PREFIX + path] = item
            need(sha(item[0]) == row['sha256'] and len(item[0]) == row['bytes']
                 and item[1] == int(row['mode'], 8), 'parent_source')
            old[PREFIX + path] = item
        for name, row in reg.rows(reg.doc(old[NATIVE_KEY][0])).items():
            item = reg.regular(self.base / name, owner=self.uid)
            need(sha(item[0]) == row['sha256'] and len(item[0]) == row['bytes']
                 and item[1] == int(row['mode'], 8), 'manager_helpers')
            old[row['path']] = new[row['path']] = item

    def _canary_folders(self):
        # The immediate parent is v4. Its own observer verifies the older
        # optional canary chain, retained in our immutable history below.
        return ()

    def _admit(self):
        prior = self.prior
        op, _ = prior._latest()
        need(op is not None and not os.path.lexists(op / 'recovery'), 'expected_prior_commit')
        prior.t.closed_owner(prior.doc(op / 'source-write-intent.json')['owner'])
        rows = {r['path']: r for r in self.r.doc(prior.parent[NATIVE_KEY][0])['files']}
        for name in prior.b.PATHS:
            row = rows[name]
            raw = self.read(prior._receipt(op, self.upstream / name, 'before'))[0]
            need(sha(raw) == row['sha256'] and len(raw) == row['bytes'], 'prior_backup')
            prior.parent[PREFIX + name] = (raw, int(row['mode'], 8))
        seen = prior._observe(op)
        need(seen['sourceRestored'] is False and seen['nativeManifestSha256'] == self.b.PARENT
             and seen['manifestSha256'] == self.b.PARENT_SDK and seen['nativeFilesVerified'] == 128,
             'prior_observation')
        self._verify(False)
        return seen

    def _history(self):
        # Freeze v4's entire history except for the engine inode being
        # replaced. Its preimage and full physical identity are separately
        # captured by the inherited three-target write intent.
        earlier = PREVIOUS.Transition.__new__(PREVIOUS.Transition)
        earlier.__dict__.update(self.prior.__dict__)
        earlier.untouched = self.prior.untouched.difference(self.targets)
        protected = earlier._history()
        paths = self.untouched.copy()
        for folder in (self.prior.operation, self.journals / self.b.PARENT,
                       self.home / 'graphics-addon-overlays' / self.b.PARENT,
                       self.home / 'sdk-compat-overlays' / self.b.PARENT_SDK):
            self.directory(folder)
            for path in folder.rglob('*'):
                need(not path.is_symlink(), 'history_alias')
                if path.is_dir():
                    self.directory(path)
                else:
                    paths.add(path)
        need(len(paths) <= 4096 and not paths.intersection(self.targets), 'history_scope')
        refs = [self.read(path)[1] for path in sorted(paths)]
        need(sum(row['bytes'] for row in refs) <= 64 * 1024**2, 'history_size')
        return sha(self.t.enc([protected, refs]))

    def _verify(self, child):
        super()._verify(child)
        entries = self.entries if child else self.parent
        plan = self.owner.inspect(self.upstream, self.r.doc(entries[NATIVE_KEY][0]))
        need(len(plan) == 128 and not any(row['change'] for row in plan), 'source_plan')
        incoming = {name: entries['manager-qa/' + name][0].decode() for name in self.r.NAMES}
        incoming['script_host.py'] = read_blob('baseline').decode()
        selected = self.r.select_overlays(self.base, incoming, owner=self.uid)
        need(set(selected) == set(incoming) and all(
            item == self.r.regular(self.base / name, owner=self.uid)
            for name, item in selected.items()), 'overlay_selection')


def inspect_owned(provider):
    """Same ownership projection as preservation.py, with bounded 16-ID batches."""
    ids = provider.command(['docker', 'ps', '-aq', '--no-trunc', '--filter',
                            'label=dev.xenoid.owner=xenoid'], maximum=32768).decode().split()
    need(len(ids) <= 128 and len(set(ids)) == len(ids)
         and all(re.fullmatch('[a-f0-9]{64}', s) for s in ids), 'owned_cid_set')
    fmt = ('{"id":{{json .Id}},"image":{{json .Image}},'
           '"owner":{{json (index .Config.Labels "dev.xenoid.owner")}},'
           '"instance":{{json (index .Config.Labels "dev.xenoid.instance_id")}},'
           '"resource":{{json (index .Config.Labels "dev.xenoid.resource_tag")}},'
           '"name":{{json .Name}},"running":{{json .State.Running}},"pid":{{json .State.Pid}},'
           '"startedAt":{{json .State.StartedAt}},"mounts":{{json .Mounts}}}')
    values = []
    for i in range(0, len(ids), 16):
        batch = ids[i:i+16]
        raw = provider.command(['docker', 'inspect', '--format', fmt, *batch], maximum=256*1024)
        records = [json.loads(line) for line in raw.splitlines()]
        need(sorted(row['id'] for row in records) == sorted(batch)
             and all(row['owner'] == 'xenoid' for row in records), 'owned_inspect_set')
        for row in records:
            row['mounts'] = [{k: m.get(k) for k in ('Type', 'Name', 'Source', 'Destination')}
                             for m in row['mounts'] if m.get('Destination') == '/data']
        values.extend(records)
    return sorted(values, key=lambda row: row['id'])


@contextmanager
def empty_registry(p, update):
    """Use the native allocation lock to exclude a concurrent first lease."""
    folder = p.STATE
    folder.mkdir(mode=0o700, exist_ok=True)
    update.directory(folder)
    need(stat.S_IMODE(folder.lstat().st_mode) == 0o700, 'registry_mode')
    path = folder / 'registry.lock'
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        need(stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode) == 0o600 and s.st_nlink == 1
             and s.st_uid == 0 and os.path.samestat(s, path.lstat()), 'registry_lock')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def empty():
            p.END = time.monotonic() + 60
            owned, _, registry, _ = p.scope()
            need(os.path.samestat(s, path.lstat()) and not owned and not registry.get('leases')
                 and not registry.get('pending'), 'expected_empty_host')
            for root in (folder / 'instances', update.upstream / '.xenoid/instances'):
                if os.path.lexists(root):
                    update.directory(root)
                    need(not any(root.iterdir()), 'existing_instance_state')
            return True

        empty()
        yield empty
        empty()
    finally:
        os.close(fd)


def readers_complete(update):
    for name in ('functional-default', 'functional-successor-default'):
        folder = update.home / name
        # A v4 source commit need not have used the optional reader transition.
        # lexists keeps dangling links on the original validation path.
        if name == 'functional-successor-default' and not os.path.lexists(folder):
            continue
        update.directory(folder)
        plan, done = folder / 'reader-plan.json', folder / 'complete.json'
        if os.path.lexists(plan) or os.path.lexists(done):
            need(update.doc(done)['readerPlanSha256'] == sha(update.read(plan)[0]), 'reader_recovery')


@contextmanager
def guarded(update, expected, empty):
    p, outer = module('preservation'), module('outer')
    p.inspect_owned = lambda: inspect_owned(p)
    # systemd 255 returns an error on an unmatched unit glob. Validate
    # the complete inventory, including the legitimate empty-worker case.

    def sdk_enablement():
        command = ['systemctl', 'list-unit-files', '--all', '--no-pager', '--output=json']
        p.END = p.time.monotonic() + 60
        raw = p.command(command, maximum=1048576)
        rows = json.loads(raw)
        need(type(rows) is list and rows and all(type(r) is dict and
             type(r.get('unit_file')) is str for r in rows), 'unit_inventory')
        matching = [r for r in rows if r['unit_file'].startswith('xenoid-panel-script@')
                    and r['unit_file'].endswith('.service')]
        need(len(matching) <= 129, 'sdk_enablement_scope')
        return sorted(matching, key=lambda row: row['unit_file'])
    p.sdk_enablement = sdk_enablement
    host = outer.Host(update.upstream, outer.GRAPHICS_ADDON)
    initial = host.units()
    workers = sorted(name for name in initial if outer.WORKER.fullmatch(name))

    def quiet():
        readers_complete(update)
        rows = host.units()
        current = sorted(name for name in rows if outer.WORKER.fullmatch(name))
        need(not set(current).difference(workers), 'new_worker')
        if empty:
            need(not current and not workers, 'unexpected_workers')
        else:
            need(all(active not in outer.BUSY for active in rows.values()), 'pause_readers')
            # Timers have no PID properties. Prove the triggers inactive on
            # both sides of the actual service and worker PID checks.
            timers = set(outer.TIMERS)
            need(timers == {'xenoid-qa-graphics.timer','xenoid-qa-resources.timer'}, 'timer_inventory')
            def verify_timers():
                for timer in sorted(timers):
                    service = timer[:-6] + '.service'
                    need(service in outer.SERVICES, 'trigger_service')
                    raw = subprocess.run(['/usr/bin/systemctl', 'show', timer,
                        '--property=Id,ActiveState,SubState,LoadState,Triggers,Job,ControlPID,MainPID'],
                        check=True, capture_output=True, timeout=15, text=True)
                    lines = raw.stdout.strip().splitlines()
                    props = dict(x.split('=', 1) for x in lines)
                    need(not raw.stderr and len(lines) == len(props) and props == dict(
                        Id=timer, ActiveState='inactive', SubState='dead', LoadState='loaded',
                        Triggers=service, Job=''), 'timer_not_stopped')
            verify_timers()
            p.closed_units(sorted(set(outer.SERVICES) |
                                      set(workers)))
            verify_timers()
        return True

    quiet()
    with host.drain(initial), (empty_registry(p, update) if empty else p.hold(update.upstream)) as still_empty:
        quiet()
        before = p.snapshot(update.upstream)

        def preserved():
            if empty:
                still_empty()
            return p.compare(before, p.snapshot(update.upstream))

        yield dict(assert_reader=lambda digest: digest == expected, assert_preserved=preserved,
                   assert_quiescent=quiet)
        quiet()
        preserved()


def dispatch(update, action, reader_sha, empty):
    need(action in ('check', 'install', 'rollback', 'recover'), 'unknown_action')
    need(reader_sha == REPORT['readerSha256'], 'controller_reader_pin')
    readers_complete(update)
    old = None
    try:
        old = update.observe()
    except RuntimeError as err:
        if action != 'recover' or str(err) != 'host_transition_pending_recovery':
            raise
    if action == 'check':
        seen = old
    elif action == 'install' and old['manifestSha256'] == update.sdk and not empty:
        seen = old
    elif action == 'recover' and old is not None:
        # Never turn an ordinary retry into a committed release rollback.
        need(old.get('sourceRestored') and update._latest()[0] is not None, 'no_pending_write')
        seen = old
    else:
        if action == 'rollback':
            need(update._latest()[0] is not None, 'no_installation')
        with guarded(update, reader_sha, empty) as guards:
            seen = update.promote(**guards) if action == 'install' else update.abort(**guards)
            need(seen == update.observe(), 'observation_changed')
    active = seen['manifestSha256'] == update.sdk
    need(action == 'check' or active == (action == 'install'), 'incorrect_selection')
    return {k: seen[k] for k in ('ok', 'state', 'nativeManifestSha256', 'manifestSha256',
                                'sdkSha256', 'nativeFilesVerified')} | {
        'engineActive': active, 'changed': seen != old, 'readerSha256': reader_sha,
        'readOnly': action == 'check', 'runtimeControlsPerformed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'install', 'rollback', 'recover'])
    parser.add_argument('--reader-sha256', required=True)
    parser.add_argument('--require-empty', action='store_true')
    args = parser.parse_args()
    need(sys.platform == 'linux' and os.geteuid() == 0 and sys.flags.isolated, 'linux_root_isolated')
    os.environ.clear()
    os.environ.update(PATH='/usr/sbin:/usr/bin:/sbin:/bin', HOME='/root', LANG='C.UTF-8',
                      GIT_NO_LAZY_FETCH='1', GIT_OPTIONAL_LOCKS='0')
    os.umask(0o077)
    need(args.reader_sha256 == REPORT['readerSha256'], 'controller_reader_pin')
    need(not args.require_empty or args.action != 'check', 'empty_guard_write_only')
    path = HOME / 'functional-default/install.lock'
    need(path.resolve(strict=True) == path, 'lock_alias')
    with path.open('rb') as f:
        s = os.fstat(f.fileno())
        need(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and s.st_nlink == 1
             and stat.S_IMODE(s.st_mode) == 0o600 and os.path.samestat(s, path.lstat()), 'lock')
        fcntl.flock(f, (fcntl.LOCK_SH if args.action == 'check' else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        result = dispatch(Update(HOME), args.action, args.reader_sha256, args.require_empty)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        msg = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else ''
        code = msg if re.fullmatch('[a-zA-Z0-9_]{1,128}', msg) else type(exc).__name__
        print(json.dumps(dict(ok=False, error=code), sort_keys=True))
        sys.exit(1)
