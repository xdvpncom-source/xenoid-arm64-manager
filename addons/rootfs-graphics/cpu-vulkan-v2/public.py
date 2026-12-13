"""Compose the verified CPU v1 installer and the additive v2 host transition."""
import argparse
import contextlib
import hashlib
import json
import os
import re
from pathlib import Path
import tempfile
import types

HERE = Path(__file__).absolute().parent
PARENT = 'a772e48b8a00820bc4ff344fe2fb934b14ea51c94bdf1c8b9372e18f7b44f7e1'
INSTALLER = '945bc1a30d10670969c4fc601e4f57fc19c75595a15e30ea1a10d0fce8581e90'
SOURCE = '00d419f7d657650780b2b4940aaed97e47dd557ffe724f2b0db2cab75e9fa4b4'
TAG = 'rootfs-graphics-cpu-vulkan-v2'
ASSET = 'xenoid-cpu-vulkan-v2-install.sh'
SOURCES = 'xenoid-cpu-pair-v2-sources.tar.xz'


def installer(folder):
    script = folder / 'install.py'
    raw = script.read_bytes()
    if hashlib.sha256(raw).hexdigest() != INSTALLER:
        raise RuntimeError('v2_program_pin')
    vk = types.ModuleType('_cpu_vulkan_v2')
    vk.__file__ = str(script)
    exec(compile(raw, str(script), 'exec'), vk.__dict__)
    return vk


def options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--install-only', action='store_true')
    parser.add_argument('--include-stopped-inheritors', action='store_true')
    parser.add_argument('--accept-android-licenses', action='store_true')
    group = parser.add_mutually_exclusive_group()
    for arg in ('check', 'recover-owned', 'rollback-successor'):
        group.add_argument('--' + arg, action='store_true')
    for name in ('rollback', 'recover'):
        group.add_argument('--' + name + '-cpu-default', dest='mode', action='store_const', const=name)
    for name in ('status', 'stage', 'select', 'rollback', 'recover'):
        group.add_argument('--' + name + '-vulkan-default', dest='vulkan', action='store_const',
                           const='select-default' if name == 'select' else name)
    parser.set_defaults(mode='install')
    args = parser.parse_args(argv)
    if args.include_stopped_inheritors and (args.check or args.recover_owned or args.rollback_successor
            or not (args.install_only or args.mode != 'install' or args.vulkan)):
        parser.error('Use --include-stopped-inheritors only with an explicit default operation or --install-only.')
    return args


def validate_package(vk, cpu, f, root, spec, delta):
    """Check all candidate bytes in a disposable tree before any host transaction."""
    new = vk.candidate(cpu, spec)
    payload = root / 'payload'
    original = (payload / vk.VK).read_bytes()
    updated = vk.rebuild(original, delta)
    vk.abi((payload / vk.DRI).read_bytes(), vk.DRI)
    vk.need(vk.abi(original, vk.VK) == vk.abi(updated, vk.VK), 'vulkan_abi_changed')
    with contextlib.contextmanager(f.graphics)(root / 'reader') as (g, _):
        # The verified native reader sees a complete v2 payload in the temporary
        # extraction tree. Return the v1 source there before calling its installer.
        try:
            (payload / vk.VK).write_bytes(updated)
            g._validate_payload(payload, new)
            __import__(g.__package__ + '.graphics_abi', fromlist=['validate_payload']).validate_payload(payload)
            manifest = root / 'vulkan-v2.json'
            g._write(manifest, new)
            vk.need(g._manifest_path(manifest) == new, 'native_v2_manifest')
        finally:
            (payload / vk.VK).write_bytes(original)
        g._validate_payload(payload, spec)


def default(vk, cpu, f, delta, host, fresh_v1, args):
    """Run inside the existing v4 transaction and the original install lock."""
    prefix = host.base.parent
    root, provider = host.upstream, host.P
    owner = prefix / 'functional-cpu-vulkan-v2'
    journal = owner / 'state.json'
    parent = prefix / 'functional-cpu-pair/state.json'
    if not vk.exists(journal):
        result = fresh_v1()
        if args.mode != 'install':
            return result
        vk.need(result['ok'] and result['patchId'] == cpu.CURRENT, 'v1_default')
    # Never ask the previous installer to overwrite or adopt a v2 pointer.
    # An interrupted transaction needs an explicit --recover-vulkan-default.
    lease = contextlib.nullcontext() if host.own_reader_plan else provider.hold(root)
    with lease, contextlib.contextmanager(f.graphics)(root) as (g, refs):
        before = host.snapshot()
        state = provider.scope()
        owned, _, registry, _ = state
        instances = provider.STATE / 'instances'
        registered = {c['instance'] for c in owned}
        registered.update(k for k, v in registry.get('leases', {}).items() if v.get('state') == 'committed')
        inheriting = cpu.inheritors(owned, registry, instances, f)
        stopped = registered - {c['instance'] for c in owned if c['running']}

        def preserve():
            host.compare(before, host.snapshot())
            vk.need(state == provider.scope() and cpu.inheritors(owned, registry, instances, f) == inheriting,
                    'host_scope_changed')
            for ref in refs.values():
                f.checked(ref)

        def action(mode):
            return vk.handoff(cpu, f, g, root, owner, parent, instances, registered, inheriting,
                              preserve, delta, mode, args.include_stopped_inheritors)

        with cpu.hold_stopped(instances, stopped, f):
            if args.mode == 'install':
                staged = action('stage')
                vk.need(staged['ok'] and staged['staged'], 'stage_incomplete')
                result = action('select-default')
                vk.need(result['ok'] and result['patchId'] == vk.NEW, 'selection_incomplete')
                return result
            # Explicit older-generation rollback only after verified v1 handback.
            # Archive the closed child before v1 publishes its own next receipt.
            status = action('status')
            vk.need(args.mode == 'rollback' and status['ok'] and status['patchId'] == cpu.CURRENT
                    and status['phase'] == 'complete', 'restore_vulkan_first')
            raw, ref = f.read(journal, 65536)
            vk.archive(f, g, owner / (vk.sha(raw) + '.json'), raw)
            preserve()
            f.checked(ref)
            journal.unlink()
            f.sync(owner)
    return fresh_v1()


def compose(vk, cpu, v4, f, spec, root, args, delta):
    """Keep the original v1 and v4 gates, ownership checks and official create tail."""
    original = v4.transaction

    def transaction(host, owner, manifest, *, fresh_default, recover=False, rollback=False):
        return original(host, owner, manifest,
                        fresh_default=lambda: default(vk, cpu, f, delta, host, fresh_default, args),
                        recover=recover, rollback=rollback)

    v4.transaction = transaction
    try:
        return cpu.execute(v4, f, spec, root, args)
    finally:
        v4.transaction = original


def run(folder, args):
    vk = installer(folder)
    vk.need(os.geteuid() == 0, 'root_required')
    cpu, f, provider, delta = vk.inputs(folder)
    descriptor = f.read(folder / 'cpu-pair-release.json', 4096)[0]
    parent = cpu.release(descriptor, PARENT, checking=False)
    vk.need(parent['qualification'] is not None, 'v1_qualification')
    if args.vulkan:
        os.umask(0o077)
        os.environ.clear()
        os.environ.update(PATH='/usr/sbin:/usr/bin:/sbin:/bin', HOME='/root', LANG='C')
        return vk.execute(cpu, f, provider, delta, args.vulkan, args.include_stopped_inheritors)

    with tempfile.TemporaryDirectory(prefix='xenoid-cpu-vulkan-') as name:
        root = Path(name).resolve(strict=True)
        v4, original, spec = cpu.prepare(root)
        validate_package(vk, cpu, original, root, spec, delta)
        result = compose(vk, cpu, v4, original, spec, root, args, delta)
        if args.check:
            return {**result, 'cpuDefaultChecked': True, 'cpuQualified': True,
                    'vulkanChecked': True, 'vulkanPatchId': vk.NEW, 'vulkanSourceSha256': SOURCE}
        return result


if __name__ == '__main__':
    try:
        outcome = run(HERE, options())
    except Exception as exc:
        # Keep host paths, registry details and individual allocations out of diagnostics.
        code = 'busy' if isinstance(exc, BlockingIOError) else type(exc).__name__
        if isinstance(exc, (ValueError, RuntimeError)) and re.fullmatch('[a-z0-9_]{2,100}', str(exc)):
            code = str(exc)
        outcome = {'ok': False, 'error': code}
    print(json.dumps(outcome, sort_keys=True))
    raise SystemExit(0 if outcome['ok'] else 1)
