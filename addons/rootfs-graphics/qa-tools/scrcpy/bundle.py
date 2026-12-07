"""Client-only build/package inside the owned pinned arm64 Docker container.

No Docker/host/ADB/device command is executed here. The parent owns container
creation/resource limits/cleanup and supplies verified read-only /assets.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tarfile

VERSION = '3.3.4'
LIB_ROOTS = (Path('/lib/aarch64-linux-gnu'), Path('/usr/lib/aarch64-linux-gnu'),
             Path('/lib'), Path('/usr/lib'), Path('/usr/local/lib'))
BUILD_PACKAGES = ('build-essential', 'meson', 'ninja-build', 'pkg-config',
                  'libsdl2-dev', 'libavcodec-dev', 'libavformat-dev',
                  'libavutil-dev', 'libswresample-dev')
MESON_OPTIONS = ('--buildtype=release', '--strip', '--prefix=/usr',
                 '--wrap-mode=nodownload', '-Dcompile_app=true',
                 '-Dcompile_server=false', '-Dusb=false', '-Dv4l2=false')
MAX_BUNDLE_BYTES = 512 * 1024**2


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def need(ok, reason):
    if not ok:
        raise RuntimeError('isolated_scrcpy_bundle_' + reason)


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'),
                       ensure_ascii=True, allow_nan=False) + '\n').encode()


def launcher_bytes():
    return b'''#!/bin/sh
set -eu
scrcpy_bundle_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
unset LD_LIBRARY_PATH LD_PRELOAD
ADB=/usr/bin/adb
export ADB
SCRCPY_SERVER_PATH="$scrcpy_bundle_root/share/scrcpy/scrcpy-server"
export SCRCPY_SERVER_PATH
exec "$scrcpy_bundle_root/libexec/ld-linux-aarch64.so.1" --library-path "$scrcpy_bundle_root/lib" "$scrcpy_bundle_root/libexec/scrcpy-client" "$@"
'''


def write_new(path, raw, mode=0o644):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    need(not os.path.lexists(path), 'output_exists_' + path.name)
    with path.open('xb') as stream:
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    path.chmod(mode)


def extract_source(archive, destination):
    """Regular source files/directories only, bounded and stripped one top dir."""
    destination = Path(destination); destination.mkdir(mode=0o700)
    seen = set(); tops = set(); total = 0
    with tarfile.open(archive, 'r:gz') as source:
        for item in source:
            path = Path(item.name)
            need(not path.is_absolute() and '..' not in path.parts and path.parts,
                 'source_archive_path')
            tops.add(path.parts[0]); need(len(tops) == 1, 'source_archive_top')
            need(item.isdir() or item.isreg(), 'source_archive_nonregular')
            if len(path.parts) == 1:
                need(item.isdir(), 'source_archive_root'); continue
            relative = Path(*path.parts[1:]); need(str(relative) not in seen,
                                                   'duplicate_source_member')
            seen.add(str(relative)); target = destination/relative
            if item.isdir():
                target.mkdir(parents=True, exist_ok=True); continue
            total += item.size
            need(item.size <= 16*1024**2 and total <= 128*1024**2,
                 'source_archive_size')
            stream = source.extractfile(item); need(stream is not None, 'source_member')
            raw = stream.read(item.size + 1); need(len(raw) == item.size, 'source_member_bytes')
            write_new(target, raw, 0o755 if item.mode & 0o111 else 0o644)
    return destination


def safe_name(name):
    need(isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_.+:-]+', name)
         and '/' not in name and name not in ('.', '..'), 'needed_basename')
    return name


def resolve_library(name):
    name = safe_name(name)
    direct = {p.resolve(strict=True) for root in LIB_ROOTS
              if (p := root/name).is_file()}
    if direct:
        need(len(direct) == 1 or len({sha(p.read_bytes()) for p in direct}) == 1,
             'ambiguous_standard_library_' + name)
        return sorted(direct, key=str)[0]
    candidates = set()
    for root in LIB_ROOTS[:2]:
        if root.exists():
            candidates.update(p.resolve(strict=True) for p in root.rglob(name) if p.is_file())
    need(bool(candidates), 'missing_transitive_library_' + name)
    need(len(candidates) == 1 or len({sha(p.read_bytes()) for p in candidates}) == 1,
         'ambiguous_transitive_library_' + name)
    return sorted(candidates, key=str)[0]


def copy_closure(client, output, parse_elf, resolver=resolve_library, *, loader=None):
    """Only exact DT_NEEDED closure, all aliases regular byte-identical copies."""
    output = Path(output); client = Path(client)
    first = parse_elf(client.read_bytes())
    interpreter = first.get('interpreter')
    need(interpreter == '/lib/ld-linux-aarch64.so.1', 'expected_aarch64_interpreter')
    loader = Path(loader or interpreter).resolve(strict=True)
    queue = [('libexec/scrcpy-client', client, 0o755),
             ('libexec/ld-linux-aarch64.so.1', loader, 0o755),
             ('lib/ld-linux-aarch64.so.1', loader, 0o755)]
    metadata = {}; sources = {}; total = 0
    while queue:
        relative, source, mode = queue.pop(0)
        raw = Path(source).read_bytes(); info = parse_elf(raw)
        need(info.get('machine') == 'AArch64', 'non_aarch64_dependency')
        if relative in metadata:
            need((output/relative).read_bytes() == raw, 'dependency_alias_collision'); continue
        total += len(raw)
        need(total <= MAX_BUNDLE_BYTES and len(metadata) < 512, 'dependency_closure_bound')
        write_new(output/relative, raw, mode)
        metadata[relative] = info; sources[relative] = str(Path(source).resolve(strict=True))
        if relative.startswith('lib/') and info.get('soname'):
            alias = 'lib/' + safe_name(info['soname'])
            if alias not in metadata:
                queue.append((alias, source, mode))
        for name in info['needed']:
            target = 'lib/' + safe_name(name)
            if target not in metadata:
                queue.append((target, resolver(name), 0o644))
    need(all('lib/' + needed in metadata for info in metadata.values()
             for needed in info['needed']), 'incomplete_transitive_closure')
    return metadata, sources


def run(argv, *, env=None, seconds=600):
    print(json.dumps({'buildCommand': argv}), flush=True)
    subprocess.run(argv, env=env, check=True, timeout=seconds)


def loader_resolution(output):
    output = Path(output).resolve()
    command = [str(output/'libexec/ld-linux-aarch64.so.1'), '--library-path',
               str(output/'lib'), '--list', str(output/'libexec/scrcpy-client')]
    env = dict(os.environ); env.pop('LD_LIBRARY_PATH', None); env.pop('LD_PRELOAD', None)
    result = subprocess.run(command, env=env, check=True, timeout=20,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    need(len(result.stdout) + len(result.stderr) <= 128*1024, 'loader_list_bound')
    paths = re.findall(r'(?:=>\s+|^\s*)(/\S+)\s+\(', result.stdout.decode(), re.M)
    need(bool(paths), 'loader_resolution_missing')
    for name in paths:
        path = Path(name).resolve(strict=True)
        need(output in path.parents, 'loader_resolved_outside_private_prefix_' + str(path))
    return {'argv': command, 'stdoutSha256': sha(result.stdout),
            'stderrSha256': sha(result.stderr), 'resolvedPaths': paths,
            'allResolvedElfPathsPrivate': True, 'clientCodeExecuted': False}


"""Pure reviewed timeout-patch bytes/provenance; no build or filesystem action."""
import hashlib,json
TIMEOUT_RELATIVE='app/src/util/timeout.c'
TIMEOUT_REVIEW='1c053d6d338565548c9afae1c8f03599e9a6328f5816aa96ea23dd98dd8a2a12'
TIMEOUT_BEFORE='864f2e0dc39343d0f7c4bbab9097480b8e417971e6631f223a365909571967d8'
TIMEOUT_AFTER='9d8e9d7a18fcabbfeefc950e7aeed198bec3b4bab10bca5cd45185f093a54178'
TIMEOUT_PATCH='8ed8dda76c45cb2cf0b4cbdb106528350dbadb21f4f97d4b156add2c636049b8'
TIMEOUT_ASSETS={'LICENSE': {'bytes': 11387, 'sha256': '5e6597827749877cca06765747bf29ed9205ed5021c6aec1ad42373711bcda05'}, 'NOTICE.txt': {'bytes': 567, 'sha256': 'd4c046ef704a47c326e090c2b2677504f321fe23b7dfe5b821d960c96f194db3'}, 'timeout-original.c': {'bytes': 1760, 'sha256': '864f2e0dc39343d0f7c4bbab9097480b8e417971e6631f223a365909571967d8'}, 'timeout-publication.patch': {'bytes': 758, 'sha256': '8ed8dda76c45cb2cf0b4cbdb106528350dbadb21f4f97d4b156add2c636049b8'}, 'timeout-source-manifest.json': {'bytes': 1520, 'sha256': '1c053d6d338565548c9afae1c8f03599e9a6328f5816aa96ea23dd98dd8a2a12'}, 'timeout-transform.py': {'bytes': 1482, 'sha256': '11982c597e711a02d28927235edecc05348c55931dad48c70fe5eb5c45eac64d'}, 'timeout.c': {'bytes': 1760, 'sha256': '9d8e9d7a18fcabbfeefc950e7aeed198bec3b4bab10bca5cd45185f093a54178'}}
TIMEOUT_OUTPUTS={'timeout-original.c': 'source/local-patches/timeout-original.c', 'timeout.c': 'source/local-patches/timeout.c', 'timeout-publication.patch': 'source/local-patches/timeout-publication.patch', 'timeout-transform.py': 'source/local-patches/timeout-transform.py', 'timeout-source-manifest.json': 'source/local-patches/reviewed-source-manifest.json', 'NOTICE.txt': 'licenses/scrcpy-timeout-NOTICE.txt', 'LICENSE': 'licenses/scrcpy-timeout-LICENSE'}
def timeout_need(ok,why):
 if not ok:raise ValueError('isolated_timeout_variant_'+why)
def timeout_sha(raw):return hashlib.sha256(raw).hexdigest()
def timeout_metadata():
 return {'schema':'dev.xenoid.scrcpy-timeout-publication-patch/v1','sourcePath':TIMEOUT_RELATIVE,
  'beforeSha256':TIMEOUT_BEFORE,'afterSha256':TIMEOUT_AFTER,'patchSha256':TIMEOUT_PATCH,
  'reviewedSourceManifestSha256':TIMEOUT_REVIEW,'changedSourcePaths':[TIMEOUT_RELATIVE],
  'officialSourceArchiveUnchanged':True,'appliedBeforeMesonSetup':True}
def timeout_validate_assets_table(table):
 timeout_need(type(table)is dict and set(table)==set(TIMEOUT_ASSETS),'exact_seven_reviewed_assets')
 result={}
 for name,pin in TIMEOUT_ASSETS.items():
  row=table[name];timeout_need(set(row)=={'body','sha256','bytes'}and type(row['body'])is str,'exact_asset_dto')
  raw=row['body'].encode();timeout_need(row['sha256']==pin['sha256']==timeout_sha(raw)and row['bytes']==pin['bytes']==len(raw),'reviewed_asset_bytes_'+name);result[name]=raw
 return result
def timeout_validate_bundle(manifest,files):
 expected=timeout_metadata();timeout_need(manifest.get('localPatches')==[expected],'declared_exact_local_patch')
 provenance=json.loads(files['source/provenance.json']);timeout_need(provenance.get('localPatches')==[expected],'matching_build_provenance')
 for asset,target in TIMEOUT_OUTPUTS.items():
  raw=files.get(target);pin=TIMEOUT_ASSETS[asset]
  timeout_need(type(raw)is bytes and len(raw)==pin['bytes']and timeout_sha(raw)==pin['sha256'],'retained_exact_source_license_or_notice_'+asset)
 timeout_need(timeout_sha(files['licenses/scrcpy-LICENSE'])==TIMEOUT_ASSETS['LICENSE']['sha256'],'unchanged_original_apache_license')
 return expected

"""One fixed source leaf in the NEW /work/source; never an installed client."""
import os,stat
from pathlib import Path
def timeout_asset_bytes(assets):
 root=Path(assets);timeout_need(root.resolve(strict=True)==root,'canonical_assets');result={}
 for name,pin in TIMEOUT_ASSETS.items():
  path=root/name;timeout_need(path.resolve(strict=True)==path,'regular_asset_path')
  fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
  try:
   a=os.fstat(fd);timeout_need(stat.S_ISREG(a.st_mode)and a.st_uid==os.geteuid()and a.st_nlink==1 and not a.st_mode&0o022 and a.st_size==pin['bytes'],'owned_bounded_asset')
   with os.fdopen(fd,'rb',closefd=False)as stream:raw=stream.read(pin['bytes']+1)
   b=os.fstat(fd);c=path.lstat();fields=('st_dev','st_ino','st_size','st_mode','st_uid','st_gid','st_nlink','st_mtime_ns','st_ctime_ns')
   timeout_need(path.resolve(strict=True)==path and all(getattr(a,k)==getattr(b,k)==getattr(c,k)for k in fields)and len(raw)==pin['bytes']and timeout_sha(raw)==pin['sha256'],'asset_changed_or_wrong_bytes');result[name]=raw
  finally:os.close(fd)
 return result
def timeout_apply_new_source(source,assets):
 # main() already proved empty NEW /work and /out mounts inside the owned
 # root arm64 container, then performed bounded regular-only source extraction.
 source=Path(source);timeout_need(source.resolve(strict=True)==source and source.is_dir(),'new_regular_extracted_source')
 bodies=timeout_asset_bytes(assets);target=source/TIMEOUT_RELATIVE
 timeout_need(target.resolve(strict=True)==target,'fixed_source_leaf_no_symlink');before=target.lstat()
 timeout_need(stat.S_ISREG(before.st_mode)and before.st_nlink==1 and before.st_uid==os.geteuid()and before.st_size==TIMEOUT_ASSETS['timeout-original.c']['bytes']and stat.S_IMODE(before.st_mode)==0o644,'new_owned_source_leaf')
 original=target.read_bytes();timeout_need(original==bodies['timeout-original.c']and timeout_sha(original)==TIMEOUT_BEFORE,'exact_original_334_timeout_preimage')
 after=bodies['timeout.c'];timeout_need(timeout_sha(after)==TIMEOUT_AFTER,'exact_reviewed_after_source')
 # A fixed O_EXCL temporary is sufficient in this throwaway, task-owned tree.
 # Unknown partial build directories are never replayed by the original owner.
 temporary=target.with_name('.timeout-publication.new');fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644)
 with os.fdopen(fd,'wb')as stream:stream.write(after);stream.flush();os.fchmod(stream.fileno(),0o644);os.fsync(stream.fileno());prepared=os.fstat(stream.fileno())
 current=target.lstat();fields=('st_dev','st_ino','st_size','st_mode','st_uid','st_gid','st_nlink','st_mtime_ns','st_ctime_ns')
 timeout_need(target.resolve(strict=True)==target and all(getattr(before,k)==getattr(current,k)for k in fields)and target.read_bytes()==original,'source_preimage_changed_before_replace')
 os.replace(temporary,target);directory=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
 try:os.fsync(directory)
 finally:os.close(directory)
 committed=target.lstat()
 timeout_need((committed.st_dev,committed.st_ino)==(prepared.st_dev,prepared.st_ino)and committed.st_nlink==1 and committed.st_size==len(after)and stat.S_IMODE(committed.st_mode)==0o644 and target.read_bytes()==after and target.resolve(strict=True)==target,'patched_source_readback')
 return timeout_metadata()
def timeout_retain_sources(output,assets,proof):
 timeout_need(proof==timeout_metadata(),'actual_reviewed_patch_report');bodies=timeout_asset_bytes(assets)
 for name,target in TIMEOUT_OUTPUTS.items():write_new(Path(output)/target,bodies[name])


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--spec', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--work', required=True, type=Path)
    args = parser.parse_args(argv)
    need(Path('/.dockerenv').is_file() and os.geteuid() == 0 and
         platform.machine() in ('aarch64', 'arm64'), 'owned_arm64_container_only')
    spec = json.loads(args.spec.read_bytes())
    operation = os.environ.get('XENOID_SCRCPY_BUILD_OP_ID', '')
    need(re.fullmatch('[a-z][a-z0-9-]{11,95}', operation) is not None and
         spec.get('operationId') == operation, 'owned_container_operation')
    from validate import validate_inputs, parse_elf, validate_bundle
    official = validate_inputs(spec)
    assets = args.spec.parent
    archive = assets/'source.tar.gz'; server = assets/'scrcpy-server'
    need(sha(archive.read_bytes()) == official['sourceArchiveSha256'] and
         sha(server.read_bytes()) == official['serverSha256'], 'actual_official_asset_bytes')
    output = args.output.resolve(strict=True); work = args.work.resolve(strict=True)
    need(output == Path('/out') and work == Path('/work') and
         not list(output.iterdir()) and not list(work.iterdir()), 'new_owned_mounts_only')
    env = dict(os.environ, DEBIAN_FRONTEND='noninteractive', PYTHONDONTWRITEBYTECODE='1')
    run(['apt-get', 'update'], env=env)
    run(['apt-get', 'install', '-y', '--no-install-recommends', *BUILD_PACKAGES], env=env)
    source = extract_source(archive, work/'source')
    timeout_patch = timeout_apply_new_source(source, assets)
    build = work/'build'; install = work/'install'
    run(['meson', 'setup', str(build), str(source), *MESON_OPTIONS], env=env)
    run(['ninja', '-C', str(build), '-j', '2'], env=env)
    run(['meson', 'install', '-C', str(build), '--no-rebuild', '--destdir', str(install)], env=env)
    elf, dependency_sources = copy_closure(install/'usr/bin/scrcpy', output, parse_elf)
    write_new(output/'bin/scrcpy', launcher_bytes(), 0o755)
    write_new(output/'share/scrcpy/scrcpy-server', server.read_bytes())
    write_new(output/'source/scrcpy-source.tar.gz', archive.read_bytes())
    timeout_retain_sources(output, assets, timeout_patch)
    package_info = subprocess.run(['dpkg-query', '-W', '-f',
        '${binary:Package}\t${Version}\t${source:Package}\t${source:Version}\n'],
        check=True, stdout=subprocess.PIPE, timeout=30).stdout.decode()
    provenance = {**official, 'operationId': operation,
                  'mesonOptions': list(MESON_OPTIONS), 'aptBuildPackages': list(BUILD_PACKAGES),
                  'installedPackageVersions': package_info.splitlines(),
                  'dependencyContainerPaths': dependency_sources,
                  'dockerResourcePolicyOwnedByParent': True,
                  'clientOnlyBuild': True, 'usbEnabled': False, 'v4l2Enabled': False}
    provenance['localPatches'] = [timeout_patch]
    write_new(output/'source/provenance.json', canonical(provenance))
    write_new(output/'licenses/scrcpy-LICENSE', (source/'LICENSE').read_bytes())
    for path in sorted(Path('/usr/share/doc').glob('*/copyright')):
        if path.is_file():
            write_new(output/'licenses/debian'/path.parent.name/'copyright', path.read_bytes())
    resolution = loader_resolution(output)
    write_new(output/'source/loader-resolution.json', canonical(resolution))
    cli = {}
    cli_env = dict(os.environ); cli_env.pop('LD_LIBRARY_PATH', None); cli_env.pop('LD_PRELOAD', None)
    for option in ('--version', '--help'):
        value = subprocess.run([str(output/'bin/scrcpy'), option], env=cli_env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=False)
        need(value.returncode == 0 and len(value.stdout) + len(value.stderr) <= 128*1024,
             'bounded_version_or_help_failed_' + option)
        text = (value.stdout + b'\n' + value.stderr).decode('utf-8', 'strict')
        if option == '--version':
            need(re.search(r'\bscrcpy\s+3[.]3[.]4\b', text) is not None, 'actual_client_version')
        else:
            need(all(re.search(r'(?<![\w-])' + re.escape(flag) + r'(?=[=\s,\[])', text)
                     for flag in ('--no-audio', '--no-playback', '--record', '--time-limit')),
                 'original_camera_cli_flags_missing')
        cli[option] = {'exitCode': value.returncode, 'stdoutBytes': len(value.stdout),
                       'stderrBytes': len(value.stderr), 'stdoutSha256': sha(value.stdout),
                       'stderrSha256': sha(value.stderr), 'stdout': value.stdout.decode(),
                       'stderr': value.stderr.decode(), 'captureComplete': True}
    write_new(output/'source/tool-cli-readiness.json', canonical({
        'versionAndHelpOnly': True, 'clientCodeExecuted': True,
        'adbCommandRequested': False, 'androidCalls': 0, 'cameraOrFullPassedClaimed': False,
        'commands': cli}))
    rows = {}; files = {}
    for path in sorted(output.rglob('*')):
        if not path.is_file(): continue
        need(not path.is_symlink(), 'nonregular_output')
        relative = str(path.relative_to(output)); raw = path.read_bytes()
        files[relative] = raw
        rows[relative] = {'sha256': sha(raw), 'bytes': len(raw),
                          'mode': oct(path.stat().st_mode & 0o777)}
    manifest = {'schema': 'dev.xenoid.isolated-scrcpy-bundle/v1',
                'version': VERSION, 'sourceCommit': official['sourceCommit'],
                'sourceArchiveSha256': official['sourceArchiveSha256'],
                'serverSha256': official['serverSha256'],
                'originalAdb': official['originalAdb'], 'files': rows,
                'elf': elf, 'closureComplete': True,
                'launcher': {'privateLoader': True, 'ldLibraryPathExported': False,
                             'binEntries': ['scrcpy']}}
    manifest['localPatches'] = [timeout_patch]
    validated = validate_bundle(manifest, files, launcher_bytes())
    write_new(output/'bundle-manifest.json', canonical(manifest))
    print(json.dumps({'bundleComplete': True, 'bundleManifestSha256':
        sha(canonical(manifest)), 'staticValidation': validated,
        'loaderResolutionPrivate': resolution['allResolvedElfPathsPrivate'],
        'cameraOrFullPassedClaimed': False, 'adbProcessExecuted': False}), flush=True)


if __name__ == '__main__':
    main()
