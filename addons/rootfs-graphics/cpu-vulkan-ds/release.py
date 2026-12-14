"""Reproduce the DS source, host asset and checksums from audited local inputs."""
import argparse
import io
import json
import lzma
from pathlib import Path, PurePosixPath
import re
import tarfile
import types

HERE = Path(__file__).resolve().parent
TAG = 'rootfs-graphics-cpu-vulkan-ds'
ARCHIVE = 'xenoid-cpu-pair-ds-sources.tar.xz'
ENTRY = 'xenoid-cpu-vulkan-ds-install.sh'
PARENT = '00d419f7d657650780b2b4940aaed97e47dd557ffe724f2b0db2cab75e9fa4b4'
PARENT_MANIFEST = '2039f2086d8c7d0513be32b38ee967b393cf1dba4598454260955db961de6683'
MANIFEST = 'a0821eb87cea543f7c9b8408f3cd940a2e8d1671a2fe52d92273b9088aa3882c'
ID = 'e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf'
VK = 'vendor/lib64/hw/vulkan.lvp.so'
builder = types.ModuleType('_ds_build')
builder.__file__ = str(HERE / 'build.py')
exec(compile(Path(builder.__file__).read_bytes(), builder.__file__, 'exec'), builder.__dict__)
sha, need = builder.sha, builder.require


def checksums(files):
    return ''.join(sha(files[k]) + '  ' + k + '\n' for k in sorted(files)).encode()


def canonical(obj):
    return (json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def read_archive(raw):
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:xz') as archive:
        for member in archive:
            k = member.name
            need(member.isreg() and not member.pax_headers and not member.linkname and
                 not member.uid and not member.gid and not member.mtime and
                 member.mode == (0o755 if k == 'build-android.sh' else 0o644), 'file_metadata')
            need(not PurePosixPath(k).is_absolute() and '..' not in PurePosixPath(k).parts
                 and str(PurePosixPath(k)) == k and re.fullmatch('[a-zA-Z0-9._/-]+', k)
                 and k not in files and len(files) < 100 and member.size < 8 * 1024**2, 'file_name')
            data = archive.extractfile(member).read()
            text = data.decode('utf-8')
            need('\0' not in text and not re.search(
                r'/Users/|/home/|/private/|/var/folders/|/root/|/opt/xenoid-fleet|BEGIN [\w ]+PRIVATE KEY|github_pat_|ghp_',
                text), 'nonpublic_text')
            files[k] = data
    signed = files.pop('SHA256SUMS')
    need(checksums(files) == signed, 'internal_checksums')
    return files


def apply(files, patch, allowed):
    """Apply the exact numbered unified hunks in memory, without offsets or fuzz."""
    lines = patch.splitlines(keepends=True)
    pos = 0
    while pos < len(lines):
        header = lines[pos]
        need(header.startswith(b'--- a/') and lines[pos+1] == b'+++ b/' + header[6:], 'patch_path')
        key = header[6:].decode('ascii').rstrip('\n')
        need(key in allowed, 'patch_scope')
        path = 'overlay/' + key
        old = files[path].splitlines(keepends=True)
        pos += 2
        cursor, result = 0, []
        while pos < len(lines) and not lines[pos].startswith(b'--- a/'):
            match = re.fullmatch(rb'@@ -(\d+),(\d+) \+(\d+),(\d+) @@\n', lines[pos])
            need(match, 'hunk_range')
            first, count, new, size = map(int, match.groups())
            need(cursor <= first - 1 <= len(old), 'hunk_offset')
            result.extend(old[cursor:first-1])
            cursor, pos = first - 1, pos + 1
            need(len(result) == new - 1, 'hunk_target')
            while pos < len(lines) and not lines[pos].startswith((b'@@ ', b'--- a/')):
                op, data = lines[pos][:1], lines[pos][1:]
                need(op in (b' ', b'+', b'-'), 'hunk_kind')
                if op != b'+':
                    need(cursor < len(old) and old[cursor] == data, 'hunk_context')
                    cursor += 1
                if op != b'-':
                    result.append(data)
                pos += 1
            need(cursor == first - 1 + count and len(result) == new - 1 + size, 'hunk_size')
        files[path] = b''.join(result + old[cursor:])


def archive(files):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w', format=tarfile.USTAR_FORMAT) as tar:
        for name, data in sorted({**files, 'SHA256SUMS': checksums(files)}.items()):
            item = tarfile.TarInfo(name)
            item.size, item.mode = len(data), 0o755 if name == 'build-android.sh' else 0o644
            item.mtime = item.uid = item.gid = 0
            item.uname = item.gname = ''
            tar.addfile(item, io.BytesIO(data))
    return lzma.compress(output.getvalue(), format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC64, preset=6)


def sources(parent):
    need(sha(parent) == PARENT, 'previous_source_pin')
    files = read_archive(parent)
    old = files.copy()
    for path in ('review/0005-lavapipe-image-compression-control.patch', 'review/0006-lavapipe-linear-layout.patch'):
        del files[path]  # The v2 changes are already present in its complete source overlay.
    additions = {name:(HERE / name).read_bytes() for name in builder.SOURCE}
    need({k:sha(v) for k,v in additions.items()} == builder.SOURCE, 'ds_source_pin')
    source = json.loads(additions['driver.json'])
    def verify(expected):
        need(len(expected) == 4 and all(sha(files['overlay/' + k]) == v for k,v in expected.items()),
             'overlay_pin')
    verify(source['baseFiles'])
    for name in sorted(additions):
        if name.startswith('patches/'):
            apply(files, additions[name], source['baseFiles'])
        files['review/' + Path(name).name] = additions[name]
    verify(source['patchedFiles'])
    need({k[8:] for k in old if k.startswith('overlay/') and files[k] != old[k]}
         == set(source['baseFiles']) == set(source['patchedFiles']), 'changed_source_scope')
    need(sha(files['candidate.json']) == PARENT_MANIFEST, 'manifest_parent')
    manifest = json.loads(files['candidate.json'])
    rows = [r for r in manifest['files'] if r['path'] == VK]
    need(len(manifest['files']) == 27 and len(rows) == 1 and rows[0]['sha256'] == source['originalSha256'],
         'driver_parent')
    rows[0].update(bytes=11860528, sha256=source['candidateSha256'])
    del manifest['id']
    manifest['id'] = sha(canonical(manifest))
    files['candidate.json'] = canonical(manifest)
    need(manifest['id'] == ID and sha(files['candidate.json']) == MANIFEST, 'ds_manifest')
    start = old['BUILD.md'].split(b'The two incremental review patches')[0]
    start = start.replace(b'All six patches', b'All nine patches')
    files['BUILD.md'] = start + (HERE / 'DS-BUILD.md').read_bytes()
    need(all(files[k] == old[k] for k in old if k.startswith('base-notices/')), 'notices')
    encoded = archive(files)
    need(read_archive(encoded) == files, 'source_roundtrip')
    return encoded


def assets(parent, previous, prior_entry, candidate):
    archive = sources(parent)
    need(sha(archive) == builder.ARCHIVE_PIN, 'source_archive_pin')
    root, entry = builder.build(previous, prior_entry, builder.unpack(candidate))
    need(entry == candidate and sha(entry).encode() in root and
         (ARCHIVE + '  ' + sha(archive)).encode() in entry and (TAG + '/' + ENTRY).encode() in root,
         'ds_distribution_mismatch')
    result = {ENTRY: entry, ARCHIVE: archive}
    return {**result, 'SHA256SUMS': checksums(result)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('sources', 'previous', 'entry', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    files = assets(args.sources.read_bytes(), args.previous.read_bytes(), args.entry.read_bytes(),
                   (HERE / 'entry.sh').read_bytes())
    args.output.mkdir(mode=0o700)
    for name, data in files.items():
        dest = args.output / name
        with dest.open('xb') as stream:
            stream.write(data)
        dest.chmod(0o755 if name == ENTRY else 0o644)
        need(dest.read_bytes() == data, 'written_asset')
    print(files['SHA256SUMS'].decode(), end='')
