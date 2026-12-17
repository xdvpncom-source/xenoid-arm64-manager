"""Reproduce the standalone engine-only update from a pinned Git checkout."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import zlib

ROOT = Path(__file__).resolve().parent
ENGINE = 'scripts/xenoid-proxy-engine.py'
OLD = '6dd2758df035c657a38831a84a9a2a865d45b1288745209f246dd04cd1d7b436'
NEW = 'cc28ef990c8b7c813f28a434a7245577db882344b0a3cd469d547eb56709cd8f'
PINS = {
    'functional-default/preservation.py': '8ba979149bd26f132951b035a07b311f3689cbd00e1c5f37ed711baa83646cea',
    'install-addon.py': 'f7ba1691f3cba5a708fb048b376d2ae039ca152b1152ab3d88a648a852423d9b',
    'qa/script_host.py': 'e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f',
    'functional-successor/candidate.json': '2ca56331dc2580083a39049646904d48326a9827dd586b4c382f2be2b3b619d6',
    'functional-successor/transition.py': '1bed044a09f9f050230a5cb6e58112e5e5c7f8d523f9c702f8b4e82a93806d66',
    'nativebundle/apply.py': 'a99fa2abbef1fe72de2c8bceb542b7996662b3b078b0e668df56c548b65d6183',
    'sdk-compat/source_transition.py': '50283ae3f4b792070347d4ef360926b0f294a6e6b13f938329c12dff9b5fdfbf',
    'sdk-compat/overlay_registry_v3.py': '96dba76be9b2dccdaaf7bc20a0e74a12c66181fe8f2481f170c86bee9e42ee5e',
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(v):
    return (json.dumps(v, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def pinned(raw, digest):
    if sha(raw) != digest:
        raise ValueError('input_digest_changed_' + digest)
    return raw


def release(root, candidate):
    def git(name, pin=None):
        path = 'addons/rootfs-graphics/' + name if name not in ('nativebundle/source/' + ENGINE, 'qa/script_host.py') else name
        raw = subprocess.check_output(['git', '-C', str(root), 'show', 'HEAD:' + path],
                                      env={**os.environ, 'GIT_NO_LAZY_FETCH': '1'})
        return pinned(raw, pin or PINS[name])

    prev = json.loads(git('functional-successor/candidate.json'))
    parent_native = git('functional-source/native/' + prev['parentNative'], prev['parentNative'])
    parent_sdk = git('functional-source/sdk/' + prev['parentSdk'], prev['parentSdk'])
    manifest = json.loads(parent_native)
    rows = {r['path']: r for r in manifest['files']}
    for row in prev['changes']:
        item = rows[row['path']]
        if row['beforeSha256'] != item['sha256']:
            raise ValueError('wrong_ancestor')
        item.update(before_sha256=[item['sha256']], sha256=row['afterSha256'], bytes=row['bytes'])
    old_native = pinned(canonical(manifest), prev['native'])
    old_sdk = pinned(canonical(dict(json.loads(parent_sdk), nativeManifestSha256=prev['native'])), prev['sdk'])
    new_raw = pinned(candidate.read_bytes(), NEW)
    old_raw = git('nativebundle/source/' + ENGINE, OLD)
    compile(new_raw, ENGINE, 'exec')
    if len(rows) != 128 or rows[ENGINE]['mode'] != '0755' or rows[ENGINE]['sha256'] != OLD:
        raise ValueError('unexpected_engine')
    rows[ENGINE].update(before_sha256=[OLD], sha256=NEW, bytes=len(new_raw))
    native = canonical(manifest)
    sdk = canonical(dict(json.loads(old_sdk), nativeManifestSha256=sha(native)))
    reader = git('sdk-compat/overlay_registry_v3.py')

    def extend(data, release, parent):
        binding = {release['sdk']: {'native': release['native'], 'parent': parent}}
        return data + b'\nFUNCTIONAL_FAMILIES = {**FUNCTIONAL_FAMILIES, **' + canonical(binding).strip() + b'}\n'

    reader += b'\n# Source128 host update. The SDK worker stays byte-identical.'
    reader = pinned(extend(reader, prev['preservedCanary'], prev['parentSdk']), prev['parentReaderSha256'])
    reader = pinned(extend(reader, prev, prev['parentSdk']), prev['readerSha256'])
    report = dict(schema='dev.xenoid.proxy-engine-release/v1', native=sha(native), sdk=sha(sdk),
                  workerSha256=prev['workerSha256'], parentNative=prev['native'], parentSdk=prev['sdk'],
                  parentReaderSha256=prev['readerSha256'], sourceFiles=128,
                  changes=[dict(path=ENGINE, beforeSha256=OLD, afterSha256=NEW, bytes=len(new_raw))])
    reader = extend(reader, report, prev['sdk'])
    report.update(readerSha256=sha(reader))
    return dict(native=native, sdk=sdk, old_native=old_native, old_sdk=old_sdk, reader=reader,
                parent_native=parent_native, parent_sdk=parent_sdk, old_engine=old_raw, engine=new_raw,
                report=canonical(report), prior=canonical(prev),
                transition=git('functional-successor/transition.py'), owner=git('nativebundle/apply.py'),
                source=git('sdk-compat/source_transition.py'), outer=git('install-addon.py'),
                preservation=git('functional-default/preservation.py'), baseline=git('qa/script_host.py'))


def build(repo, candidate, out):
    blobs = release(repo, candidate)
    out.mkdir(parents=True, exist_ok=True)
    for key, name in [('reader', 'reader.py'), ('report', 'candidate.json')]:
        (out / name).write_bytes(blobs[key])
    bundle = {}
    for key, raw in sorted(blobs.items()):
        bundle[key] = (sha(raw), base64.b64encode(zlib.compress(raw, 9)).decode())
    raw = (ROOT / 'update.py').read_bytes().replace(b'BLOBS = {}', b'BLOBS = ' + repr(bundle).encode())
    compile(raw, 'engine_update.py', 'exec')
    (out / 'engine_update.py').write_bytes(raw)
    print(json.dumps({**json.loads(blobs['report']), 'updateSha256': sha(raw)}, sort_keys=True))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('repository', type=Path)
    p.add_argument('candidate', type=Path)
    p.add_argument('output', type=Path)
    a = p.parse_args()
    build(a.repository, a.candidate, a.output)
