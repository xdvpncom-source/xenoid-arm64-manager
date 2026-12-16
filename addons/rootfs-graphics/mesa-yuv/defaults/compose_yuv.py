"""Install the YUV successor within the published CPU DS transaction."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
from contextlib import contextmanager

HERE = Path(__file__).absolute().parent
MODES = {'--' + n + '-yuv-default': ('select-default' if n == 'select' else n)
         for n in ('status', 'stage', 'select', 'rollback', 'recover')}


def module(path):
    # The outer entry verifies the entire private staging directory.
    mod = types.ModuleType(path.stem)
    mod.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), 'exec'), vars(mod))
    return mod


def select_args(parent, public, argv):
    selected = [a for a in argv if a in MODES]
    if not selected:
        mode, args, include = parent.options(public, argv)
        return None, mode, args, include
    other = [a for a in argv if a not in MODES]
    if len(selected) != 1 or other not in ([], ['--include-stopped-inheritors']):
        raise ValueError('conflicting_yuv_arguments')
    return MODES[selected[0]], None, None, bool(other)


def verify_package(yuv, prebuilt, ds, parent, public, vk, cpu, f, root, spec, delta, patch):
    parent.validate(ds, public, vk, cpu, f, root, spec, delta, patch)
    payload = root / 'payload'
    old = ds.candidate(cpu, vk.candidate(cpu, spec))
    originals = {k: (payload / k).read_bytes() for k in prebuilt.INPUTS}
    prior = dict(originals)
    prior[vk.VK] = ds.rebuild(vk.rebuild(originals[vk.VK], delta), patch)
    with contextmanager(f.graphics)(root / 'reader') as (g, _):
        candidate = yuv.candidate(prebuilt, g, old)
        binaries = yuv.decode(prebuilt, vk, old, candidate, lambda key, row: prior[key])
        try:
            for k, data in binaries.items():
                (payload / k).write_bytes(data)
            g._validate_payload(payload, candidate)
            __import__(g.__package__ + '.graphics_abi', fromlist=['validate_payload']).validate_payload(payload)
            manifest = root / 'mesa-yuv.json'
            g._write(manifest, candidate)
            yuv.need(g._manifest_path(manifest) == candidate, 'native_yuv_manifest')
        finally:
            for k, data in originals.items():
                (payload / k).write_bytes(data)
        g._validate_payload(payload, spec)


def compose(yuv, prebuilt, ds, parent, public, vk, cpu, v4, f, spec, root, args, delta, patch):
    """Wrap the pinned parent's fresh_default, so create cannot precede selection."""
    original = v4.transaction

    def transaction(host, owner, manifest, *, fresh_default, recover=False, rollback=False):
        receipt = host.base.parent / yuv.OWNER / 'state.json'
        older = args.mode != 'install' or args.recover_owned or args.rollback_successor
        yuv.need(not older or not yuv.exists(receipt), 'restore_yuv_first')

        def default():
            if not yuv.exists(receipt):
                result = fresh_default()
                if older:
                    return result
                yuv.need(result['ok'] and result['patchId'] == yuv.PRIOR, 'ds_required')
            return yuv.invoke(prebuilt, ds, vk, cpu, f, host.P, delta, patch, 'install',
                              host=host, include=args.include_stopped_inheritors)

        return original(host, owner, manifest, fresh_default=default, recover=recover, rollback=rollback)

    v4.transaction = transaction
    try:
        return parent.compose(ds, public, vk, cpu, v4, f, spec, root, args, delta, patch)
    finally:
        v4.transaction = original


def run(folder, argv, parent):
    ds = module(folder / 'ds.py')
    ds.need(os.geteuid() == 0, 'root_required')
    ds.trusted(folder, True)
    yuv = module(folder / 'handoff.py')
    prebuilt = module(folder / 'prebuilt.py')
    public = parent.module(folder / 'public.py', ds.PREVIOUS_PUBLIC)
    ds.need(public.INSTALLER == ds.PRIOR_INSTALLER, 'parent_installer_pin')
    vk = public.installer(folder)
    cpu, f, provider, delta = vk.inputs(folder)
    descriptor = f.read(folder / 'cpu-pair-release.json', 4096)[0]
    ds.need(cpu.release(descriptor, public.PARENT, checking=False)['qualification'] is not None,
            'v1_qualification')
    patch = f.read(folder / 'v2-ds.bsdiff', 93201)[0]
    ds.need(ds.sha(patch) == ds.DELTA, 'ds_delta_pin')
    mode, earlier, args, include = select_args(parent, public, argv)
    release = subprocess.check_output(['/usr/bin/systemctl', '--version'], timeout=15)
    noble = module(folder / 'noble.py') if release.split()[:2] == [b'systemd', b'255'] else None
    if noble:
        noble.adapt_status(provider)
    if mode or earlier or args.vulkan:
        os.umask(0o077)
        os.environ.clear()
        os.environ.update(PATH='/usr/sbin:/usr/bin:/sbin:/bin', HOME='/root', LANG='C')
        if mode:
            return yuv.invoke(prebuilt, ds, vk, cpu, f, provider, delta, patch, mode,
                              include=include)
        ds.need(not yuv.exists(provider.ROOT.parent / yuv.OWNER / 'state.json'), 'restore_yuv_first')
        return ds.invoke(vk, cpu, f, provider, delta, patch, earlier or args.vulkan,
                         older=not earlier, include=include)
    with tempfile.TemporaryDirectory(prefix='xenoid-mesa-yuv-') as name:
        root = Path(name).resolve(strict=True)
        v4, original, spec = noble.prepare(root, cpu.prepare) if noble else cpu.prepare(root)
        verify_package(yuv, prebuilt, ds, parent, public, vk, cpu, original, root, spec, delta, patch)
        result = compose(yuv, prebuilt, ds, parent, public, vk, cpu, v4, original, spec,
                         root, args, delta, patch)
        if args.check:
            return {**result, 'cpuDefaultChecked': True, 'cpuQualified': True,
                    'vulkanChecked': True, 'vulkanPatchId': yuv.NEW, 'vulkanParentPatchId': ds.NEW,
                    'dsSourceSha256': parent.ARCHIVE_PIN, 'yuvManifestSha256': yuv.MANIFEST,
                    'prebuiltLibraries': 3}
        return result


if __name__ == '__main__':
    parent = module(HERE / 'compose.py')
    try:
        outcome = run(HERE, sys.argv[1:], parent)
    except Exception as exc:
        outcome = parent.error_result(exc)
    print(json.dumps(outcome, sort_keys=True))
    raise SystemExit(0 if outcome['ok'] else 1)
