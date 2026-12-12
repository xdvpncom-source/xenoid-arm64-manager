#!/usr/bin/env python3
"""Build the exact fresh27 release archive from caller-supplied verified bytes.

Outputs are release assets, never tracked source or an installed payload.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
def sha(raw): return hashlib.sha256(raw).hexdigest()
def build(base, input_output, neutral_vulkan, neutral_gallium):
    manifest_raw = (HERE / 'fresh27-manifest.json').read_bytes()
    if sha(manifest_raw) != '63234058e7ac2fe83a2cddd364e44e7f4521171601664855b3d3324a66680ec4':
        raise ValueError('fresh27_manifest_changed')
    manifest = json.loads(manifest_raw)
    overrides = {'system/bin/xenoid-input': Path(input_output) / 'xenoid-input',
                 'system/etc/permissions/xenoid-multitouch.xml': Path(input_output) / 'xenoid-multitouch.xml',
                 'vendor/lib64/hw/vulkan.lvp.so': Path(neutral_vulkan),
                 'vendor/lib64/libgallium_dri.so': Path(neutral_gallium)}
    entries = {}
    for row in manifest['files']:
        path = overrides.get(row['path'], Path(base) / row['path'])
        raw = path.read_bytes()
        if (sha(raw), len(raw)) != (row['sha256'], row['bytes']):
            raise ValueError('fresh27_input_pin_' + row['path'].replace('/', '_'))
        entries[row['path']] = (raw, int(row['mode'], 8))
    if len(entries) != 27: raise ValueError('fresh27_exact_file_count')
    path = HERE.parent / 'functional-source/build_distribution.py'
    if sha(path.read_bytes()) != 'de39116c1cb2280571de825302524168f16b9b6f87a855f12e61a98f8e08b980':
        raise ValueError('fresh27_original_archive_encoder')
    spec = importlib.util.spec_from_file_location('_same_source_release_archive', path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    raw = module.archive(entries)
    row = {'file': 'xenoid-fresh27-payload.tar.gz', 'sha256': sha(raw), 'bytes': len(raw),
           'url': 'https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v3/xenoid-fresh27-payload.tar.gz'}
    return raw, row

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base-payload', type=Path, required=True)
    p.add_argument('--input-output', type=Path, required=True)
    p.add_argument('--neutral-vulkan', type=Path, required=True)
    p.add_argument('--neutral-gallium', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args(); raw, row = build(a.base_payload, a.input_output, a.neutral_vulkan, a.neutral_gallium)
    a.output.mkdir(mode=0o700, parents=False, exist_ok=False)
    with (a.output / row['file']).open('xb') as f: f.write(raw)
    with (a.output / 'fresh27-archive.json').open('x') as f: json.dump(row, f, sort_keys=True, indent=2); f.write('\n')
    print(json.dumps({'ok': True, 'archive': row, 'files': 27, 'installedOrActivated': False}, sort_keys=True))
if __name__ == '__main__': main()
