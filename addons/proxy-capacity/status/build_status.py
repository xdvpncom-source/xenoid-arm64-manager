"""Reproduce the read-only, populated-host YUV check from its pinned entry.

The caller supplies the approved pair from the pinned forward release and
continues to run panel-bootstrap/host.py's complete verify_sources() both
before and after this check. All changes below affect temporary files only.
"""
import base64
import hashlib
import re
import textwrap

ENTRY = '563fe0953e0ec983a1588c2ac7f798ae709d5a0c3a12b675a5b2278639169e54'
PARENT_NATIVE = '6c9d44264a34988de42a048ddb921fb4fc6b5ee1ceab6e1abca7a4324c584ee6'
PARENT_SDK = '166fbaa638c48bb14335bef8abd2790c03c5e5b88724ce43d5bb1f9baf605427'

FAMILY = '''
def forward_sources():
    """Keep the live family and its bindings fixed throughout both snapshots."""
    home = ROOT.parent
    scripts = home / 'panel-scripts'
    package = home / 'graphics-addon-overlays' / NATIVE
    sdk = home / 'sdk-compat-overlays' / SDK
    refs = []

    def checked(path, mode, digest=None, limit=1024**2):
        data, ref = read(path, limit)
        need(stat.S_IMODE(ref['full9'][2]) == mode, 'forward_mode')
        need(digest is None or ref['sha256'] == digest, 'forward_digest')
        refs.append(ref)
        return data

    need(json.loads(checked(scripts / '.graphics-addon-overlay.json', 0o600)) == {
        'schema': 'dev.xenoid.manager-graphics-overlay/v1',
        'nativeManifestSha256': NATIVE}, 'forward_native_pointer')
    need(json.loads(checked(scripts / '.sdk-compat-overlay.json', 0o600)) == {
        'schema': 'dev.xenoid.manager-sdk-compat-overlay/v1',
        'manifestSha256': SDK}, 'forward_sdk_pointer')
    manifest = json.loads(checked(package / 'native-manifest.json', 0o600, NATIVE))
    binding = json.loads(checked(sdk / 'manifest.json', 0o600, SDK))
    need(binding['nativeManifestSha256'] == NATIVE and binding['path'] == 'script_host.py',
         'forward_sdk_binding')
    for folder in (scripts, sdk):
        checked(folder / 'script_host.py', 0o755, binding['afterSha256'], binding['bytes'])
    for field in ('rootfs_graphics_addon', 'rootfs_graphics_host_memory_addon'):
        row = manifest[field]
        for folder in (scripts, package):
            checked(folder / Path(row['path']).name, int(row['mode'], 8), row['sha256'], row['bytes'])
    paths = {r['path'] for r in manifest['files']}
    need(len(paths) == len(manifest['files']) == 128, 'forward_source_count')
    data, ref = read(ROOT / '.xenoid/native-source-bundles' / NATIVE / 'journal.json', 16*1024**2)
    refs.append(ref)
    journal = json.loads(data)
    need(journal['manifest_sha256'] == NATIVE and journal['complete'] is True
         and len(journal['completed']) == 128 and set(journal['completed']) == paths,
         'forward_native_journal')
    for row in manifest['files']:
        relative = Path(row['path'])
        need(not relative.is_absolute() and '..' not in relative.parts
             and relative.as_posix() == row['path'], 'forward_native_path')
        checked(ROOT / relative, int(row['mode'], 8), row['sha256'], row['bytes'])
    return refs


'''


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('status_entry_layout')
    return text.replace(old, new)


def _source(text, name):
    mark = f"cat > {name} <<'XENOID_FILE'\n"
    if text.count(mark) != 1:
        raise ValueError('status_entry_member')
    return text.split(mark)[1].split('XENOID_FILE\n', 1)[0]


def _provider(original, native, sdk):
    # Keep the existing 32-container inspect bound for each Docker invocation.
    # Every batch and the aggregate inventory must match the initial ID set.
    p = _once(original, 'maximum=32768).decode().split();need(len(ids)<=32 and all(',
              'maximum=65536).decode().split();need(len(ids)==len(set(ids))<=1000 and all(')
    p = _once(p, """ values=[json.loads(line)for line in command(['docker','inspect','--format',fmt,*ids],maximum=256*1024).splitlines()]""",
              """ values=[]
 for start in range(0,len(ids),32):
  chunk=ids[start:start+32]
  part=[json.loads(line)for line in command(['docker','inspect','--format',fmt,*chunk],maximum=256*1024).splitlines()]
  need(len(part)==len(chunk) and {c['id']for c in part}==set(chunk),'owned_inspect_chunk')
  values.extend(part)""")
    p = _once(p, 'raw, registry_ref = read(path, 1024**2)',
              'raw, registry_ref = read(path, 16*1024**2)')
    p = _once(p, "reference(STATE / 'registry.json', 1024**2)",
              "reference(STATE / 'registry.json', 16*1024**2)")
    p = _once(p, 'len(rows) <= 129', 'len(rows) <= 1001')
    p = _once(p, 'len(names) <= 132', 'len(names) <= 1004')
    p = _once(p, 'maximum=131072)', 'maximum=1048576)')
    p = _once(p, 'maximum=262144)', 'maximum=1048576)')
    p = _once(p, "END = time.monotonic() + 300\n    need(not any(",
              "END = time.monotonic() + 600\n    need(not any(")
    # Poll the contended guest while retaining the sorted prefix. Restarting
    # every time a monitor acquired one of 124 locks could starve the reader.
    # A single deadline covers all guests. On expiry unwind every held lock.
    p = _once(p, '    _, _, _, bindings = scope()',
              '    _, _, _, bindings = scope()\n    lock_deadline = time.monotonic() + 30')
    p = _once(p, '            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n        yield',
              """            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= lock_deadline:
                        raise
                    time.sleep(0.1)
            need(stamp(path.lstat()) == stamp(info) == stamp(os.fstat(fd)), 'operation_lock_changed')
        need(bindings == scope()[3], 'binding_changed_while_waiting')
        yield""")
    p = _once(p, 'def snapshot(upstream):',
              f'NATIVE = {native!r}\nSDK = {sdk!r}\n' + FAMILY + 'def snapshot(upstream):')
    p = _once(p, "    owned, registry_ref, registry, bindings = scope()",
              "    sources = forward_sources()\n    owned, registry_ref, registry, bindings = scope()")
    p = _once(p, "'registryRef': registry_ref, 'runningOwned': rows,",
              "'registryRef': registry_ref, 'runningOwned': rows, 'forwardSources': sources,")
    return p


def build_status(entry: bytes, native: str, sdk: str) -> bytes:
    """Build the status-only program for the release pinned by the caller."""
    if type(entry) is not bytes or _sha(entry) != ENTRY:
        raise ValueError('status_entry_digest')
    pins = (native, sdk)
    if (not all(type(p) is str and re.fullmatch('[a-f0-9]{64}', p) for p in pins)
            or len({native, sdk, PARENT_NATIVE, PARENT_SDK}) != 4):
        raise ValueError('status_forward_digest')
    text = entry.decode()
    start = text.index('if [[ ${1:-} == --help ]]; then')
    end = text.index('[[ $EUID == 0 ]]')
    text = _once(text, text[start:end], '[[ $# == 1 && $1 == --status-yuv-default ]] || exit 2\n')
    text = _once(text, 'python3 -I -B "$stage/compose_yuv.py" "$@"',
                 'python3 -I -B "$stage/compose_yuv.py" --status-yuv-default')
    hashes = {}
    for name in ('preservation.py', 'install.py', 'public.py', 'ds.py'):
        old = _source(text, name)
        if name == 'preservation.py':
            new = _provider(old, native, sdk)
        else:
            deps = {'install.py': ('preservation.py',), 'public.py': ('install.py',),
                    'ds.py': ('public.py', 'install.py')}
            new = old
            for other in deps[name]:
                new = _once(new, *hashes[other])
        compile(new, name, 'exec')
        hashes[name] = before, after = _sha(old.encode()), _sha(new.encode())
        text = _once(text, old, new)
        text = _once(text, before + '  ' + name + '\n', after + '  ' + name + '\n')
    # The systemd 255 adapter reads the complete service inventory and applies
    # its own separate, equivalent SDK enablement bound.
    marker = "base64 -d > noble.py <<'YUV_BASE64'\n"
    encoded = text.split(marker)[1].split('YUV_BASE64\n', 1)[0]
    original = base64.b64decode(encoded)
    noble = _once(original, b'len(matching) <= 129', b'len(matching) <= 1001')
    compile(noble, 'noble.py', 'exec')
    text = _once(text, encoded, '\n'.join(textwrap.wrap(base64.b64encode(noble).decode(), 76)) + '\n')
    text = _once(text, _sha(original) + '  noble.py\n', _sha(noble) + '  noble.py\n')
    return text.encode()
