"""Public host entry for the functional CPU Vulkan depth/stencil addition."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import types

HERE = Path(__file__).absolute().parent
ARCHIVE_PIN = '0e2e61136403d0c13c32b80a7d59c17f050dad11a927a8a0405e71d925b3f20d'
MODES = {'--' + n + '-ds-default': ('select-default' if n == 'select' else n)
         for n in ('status', 'stage', 'select', 'rollback', 'recover')}


def module(path, pin=None):
    raw = path.read_bytes()
    if pin and hashlib.sha256(raw).hexdigest() != pin:
        raise RuntimeError('parent_program_pin')
    mod = types.ModuleType(path.stem)
    mod.__file__ = str(path)
    exec(compile(raw, str(path), 'exec'), mod.__dict__)
    return mod


def validate(ds, public, vk, cpu, f, root, spec, delta, patch):
    """Exercise both pinned deltas in a disposable tree and restore the original payload."""
    public.validate_package(vk, cpu, f, root, spec, delta)
    payload = root / 'payload'
    original = (payload / vk.VK).read_bytes()
    prior = vk.rebuild(original, delta)
    candidate = ds.candidate(cpu, vk.candidate(cpu, spec))
    updated = ds.rebuild(prior, patch)
    ds.need(vk.abi(prior, vk.VK) == vk.abi(updated, vk.VK), 'vulkan_abi_changed')
    with contextlib.contextmanager(f.graphics)(root / 'reader') as (g, _):
        try:
            (payload / vk.VK).write_bytes(updated)
            g._validate_payload(payload, candidate)
            __import__(g.__package__ + '.graphics_abi', fromlist=['validate_payload']).validate_payload(payload)
            manifest = root / 'vulkan-ds.json'
            g._write(manifest, candidate)
            ds.need(g._manifest_path(manifest) == candidate, 'native_ds_manifest')
        finally:
            (payload / vk.VK).write_bytes(original)
        g._validate_payload(payload, spec)


def compose(ds, public, vk, cpu, v4, f, spec, root, args, delta, patch):
    """Run in the existing v4 transaction before its official create tail."""
    original = v4.transaction

    def transaction(host, owner, manifest, *, fresh_default, recover=False, rollback=False):
        journal = host.base.parent / ds.OWNER / 'state.json'
        older = args.mode != 'install' or args.recover_owned or args.rollback_successor
        ds.need(not older or not ds.exists(journal), 'restore_ds_first')
        ds.need(older or not args.include_stopped_inheritors or args.install_only,
                'explicit_pointer_operation')

        def default():
            if not ds.exists(journal):
                result = public.default(vk, cpu, f, delta, host, fresh_default, args)
                if older:
                    return result
                ds.need(result['ok'] and result['patchId'] == ds.PRIOR, 'parent_not_verified')
            else:
                ds.need(not older, 'restore_ds_first')
            return ds.invoke(vk, cpu, f, host.P, delta, patch, 'install', host=host,
                             include=args.include_stopped_inheritors)

        return original(host, owner, manifest, fresh_default=default, recover=recover, rollback=rollback)

    v4.transaction = transaction
    try:
        return cpu.execute(v4, f, spec, root, args)
    finally:
        v4.transaction = original


def options(public, argv):
    selected = [a for a in argv if a in MODES]
    if not selected:
        args = public.options(argv)
        return None, args, args.include_stopped_inheritors
    flag = '--include-stopped-inheritors'
    other = [a for a in argv if a not in MODES]
    if len(selected) != 1 or other not in ([], [flag]):
        raise ValueError('conflicting_ds_arguments')
    return MODES[selected[0]], None, bool(other)


def error_result(exc):
    if isinstance(exc, BlockingIOError):
        # Preserve the old error code. Report only the bounded lock category,
        # never a host path, identifier, process, traceback or exception text.
        scope = 'unknown'
        step = exc.__traceback__
        while step:
            name = step.tb_frame.f_code.co_name
            scope = {'install_lock': 'install', 'hold': 'running',
                     'hold_stopped': 'stopped'}.get(name, scope)
            step = step.tb_next
        return {'ok': False, 'error': 'busy', 'lockScope': scope}
    code = type(exc).__name__
    if isinstance(exc, (ValueError, RuntimeError)) and re.fullmatch('[a-z0-9_]{2,100}', str(exc)):
        code = str(exc)
    return {'ok': False, 'error': code}


def run(folder, argv):
    # The outer pinned entry authenticates all inputs before this code starts.
    ds = module(folder / 'ds.py')
    ds.need(os.geteuid() == 0, 'root_required')
    ds.trusted(folder, True)
    public = module(folder / 'public.py', ds.PREVIOUS_PUBLIC)
    ds.need(public.INSTALLER == ds.PRIOR_INSTALLER, 'parent_installer_pin')
    vk = public.installer(folder)
    cpu, f, provider, delta = vk.inputs(folder)
    descriptor = f.read(folder / 'cpu-pair-release.json', 4096)[0]
    parent = cpu.release(descriptor, public.PARENT, checking=False)
    ds.need(parent['qualification'] is not None, 'v1_qualification')
    patch = f.read(folder / 'v2-ds.bsdiff', 93201)[0]
    ds.need(ds.sha(patch) == ds.DELTA, 'ds_delta_pin')
    mode, args, include = options(public, argv)
    if mode or args.vulkan:
        os.umask(0o077)
        os.environ.clear()
        os.environ.update(PATH='/usr/sbin:/usr/bin:/sbin:/bin', HOME='/root', LANG='C')
        return ds.invoke(vk, cpu, f, provider, delta, patch, mode or args.vulkan,
                         older=not mode, include=include)
    with tempfile.TemporaryDirectory(prefix='xenoid-cpu-vulkan-') as name:
        root = Path(name).resolve(strict=True)
        v4, original, spec = cpu.prepare(root)
        validate(ds, public, vk, cpu, original, root, spec, delta, patch)
        result = compose(ds, public, vk, cpu, v4, original, spec, root, args, delta, patch)
        if args.check:
            return {**result, 'cpuDefaultChecked': True, 'cpuQualified': True,
                    'vulkanChecked': True, 'vulkanPatchId': ds.NEW, 'vulkanParentPatchId': vk.NEW,
                    'vulkanSourceSha256': ARCHIVE_PIN, 'dsDeltaSha256': ds.DELTA, 'dsDriverSha256': ds.VULKAN}
        return result


if __name__ == '__main__':
    try:
        outcome = run(HERE, sys.argv[1:])
    except Exception as exc:
        outcome = error_result(exc)
    print(json.dumps(outcome, sort_keys=True))
    raise SystemExit(0 if outcome['ok'] else 1)
