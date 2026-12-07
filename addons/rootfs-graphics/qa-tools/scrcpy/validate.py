"""Pure checks of official input pins and a future isolated regular-file bundle.

No Docker, network, process execution, filesystem mutation or qualification of
the original camera/full gates occurs here. File bodies are supplied by caller.
"""
import copy
import hashlib
import json
from pathlib import PurePosixPath
import re
import struct

VERSION = '3.3.4'
COMMIT = 'fb6381f5b9bb96f3fa823d899f4c32de2ec84ab3'
SOURCE_SHA = '598ba485f764308a48ccaac3b62f9dbb108faa1b0c293194235d3e1d3c3cd4d2'
SOURCE_BYTES = 465718
SERVER_SHA = '8588238c9a5a00aa542906b6ec7e6d5541d9ffb9b5d0f6e1bc0e365e2303079e'
SERVER_BYTES = 90980
BUILDER_DIGEST = 'sha256:cd04f18ea6639206fcecf4c148bde909cd08098e1d0569117c2af59242059558'
BUILDER_CONFIG_DIGEST = 'sha256:7cf0c39cbf1f2d11eee47faaec04414d407cec919beca31f81b1ce9f9e75b8ce'
BUILDER_DESCRIPTOR = {'mediaType': 'application/vnd.oci.image.manifest.v1+json',
                      'digest': BUILDER_DIGEST, 'size': 424}
# Exact source-bound engine observation from actual v2 readback1f14/final744d.
# This diffID was NOT independently rehashed from raw official config bytes.
OBSERVED_ENGINE_ROOTFS_DIFF_IDS = [
    'sha256:aa73cd41dfa9a0ae611beb63a869d6a014956ce82ce395d7d6cf83015b185e60']
ADB_SHA = '9c4c531f3f4bd9a9edf608b99803e65fb111e4198743345c76ae9a416035674b'
CLIENT = 'libexec/scrcpy-client'
LOADER = 'libexec/ld-linux-aarch64.so.1'
SERVER = 'share/scrcpy/scrcpy-server'
SOURCE = 'source/scrcpy-source.tar.gz'


def need(condition, reason):
    if not condition:
        raise ValueError('isolated_scrcpy_' + reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def official_inputs():
    return {'version': VERSION, 'sourceCommit': COMMIT,
            'sourceArchiveUrl': 'https://codeload.github.com/Genymobile/scrcpy/tar.gz/' + COMMIT,
            'sourceArchiveSha256': SOURCE_SHA,
            'serverUrl': 'https://github.com/Genymobile/scrcpy/releases/download/v3.3.4/scrcpy-server-v3.3.4',
            'serverSha256': SERVER_SHA,
            'builderImage': 'docker.io/library/ubuntu@' + BUILDER_DIGEST,
            'builderPlatform': 'linux/arm64',
            'originalAdb': {'path': '/usr/bin/adb', 'sha256': ADB_SHA}}


def validate_inputs(spec):
    expected = official_inputs()
    need(all(spec.get(key) == value for key, value in expected.items()), 'official_input_pins')
    return copy.deepcopy(expected)


def validate_builder_image(image, *, expected_manifest, expected_config):
    """Bind both official OCI identities and the observed engine representation.

    Docker's containerd image store may expose the manifest digest as Id;
    classic stores expose the config digest. Neither is a mutable tag here.
    Raw config bytes are not asserted to have been rehashed during this run.
    """
    need(expected_manifest == BUILDER_DIGEST and expected_config == BUILDER_CONFIG_DIGEST,
         'expected_official_oci_tuple')
    descriptor = image.get('Descriptor')
    need(isinstance(descriptor, dict) and all(descriptor.get(k) == value
         for k, value in BUILDER_DESCRIPTOR.items()), 'official_image_descriptor')
    platform = descriptor.get('platform')
    if platform is not None:
        need(platform.get('os') == 'linux' and platform.get('architecture') == 'arm64' and
             platform.get('variant') in (None, 'v8'), 'official_descriptor_platform')
    repos = image.get('RepoDigests')
    allowed_repos = {name + '@' + BUILDER_DIGEST for name in
                     ('ubuntu', 'library/ubuntu', 'docker.io/library/ubuntu')}
    need(isinstance(repos, list) and bool(repos) and
         all(isinstance(value, str) for value in repos) and
         any(value in allowed_repos for value in repos), 'official_ubuntu_repo_digest')
    need(image.get('Architecture') == 'arm64' and image.get('Os') == 'linux',
         'official_image_platform')
    need(image.get('RootFS') == {'Type': 'layers', 'Layers': OBSERVED_ENGINE_ROOTFS_DIFF_IDS},
         'source_bound_engine_rootfs_coherence')
    ids = [BUILDER_DIGEST, BUILDER_CONFIG_DIGEST]
    need(image.get('Id') in ids, 'official_image_id_representation')
    return {'validatedImmutableBuilderImage': True,
            'expectedManifestDigest': BUILDER_DIGEST, 'expectedConfigDigest': BUILDER_CONFIG_DIGEST,
            'observedEngineImageId': image['Id'], 'allowedEngineImageIds': ids,
            'descriptor': copy.deepcopy(descriptor), 'rootfsDiffIds': list(OBSERVED_ENGINE_ROOTFS_DIFF_IDS),
            'rootfsEvidence': 'exact-source-bound-v2-engine-observation',
            'officialManifestConfigTupleVerified': True,
            'officialConfigBytesRehashedDuringThisRun': False}


def validate_container_image_id(image_id, proof):
    """No arbitrary image ID or tag is allowed after the full image proof."""
    need(proof.get('validatedImmutableBuilderImage') is True and
         proof.get('expectedManifestDigest') == BUILDER_DIGEST and
         proof.get('expectedConfigDigest') == BUILDER_CONFIG_DIGEST and
         proof.get('allowedEngineImageIds') == [BUILDER_DIGEST, BUILDER_CONFIG_DIGEST] and
         proof.get('observedEngineImageId') in (BUILDER_DIGEST, BUILDER_CONFIG_DIGEST) and
         proof.get('rootfsDiffIds') == OBSERVED_ENGINE_ROOTFS_DIFF_IDS and
         all(proof.get('descriptor', {}).get(key) == value
             for key, value in BUILDER_DESCRIPTOR.items()), 'builder_image_proof_required')
    need(image_id in proof['allowedEngineImageIds'], 'container_pinned_image_id')
    return image_id


def validate_new_prefix(prefix, prior_lstat):
    """Caller must supply a real lexists/lstat observation, including dangling links."""
    need(isinstance(prefix, str) and
         re.fullmatch(r'/var/tmp/root-private-scrcpy-[0-9]{10,24}(?:/tool-prefix)?', prefix) is not None,
         'new_private_prefix')
    need(prior_lstat is None, 'prefix_already_exists')
    return prefix


def _relative(name):
    need(isinstance(name, str) and name and '\x00' not in name and '\\' not in name,
         'bundle_path_type')
    path = PurePosixPath(name)
    need(not path.is_absolute() and '..' not in path.parts and str(path) == name and
         name.split('/')[0] in ('bin', 'lib', 'libexec', 'share', 'source', 'licenses'),
         'bundle_relative_path')
    return path


def _mode(value):
    if isinstance(value, str):
        need(re.fullmatch(r'(?:0o)?[0-7]{3,4}', value) is not None, 'bundle_mode_text')
        value = int(value[2:] if value.startswith('0o') else value, 8)
    need(type(value) is int and value in (0o600, 0o644, 0o700, 0o755), 'bundle_regular_mode')
    return value


def parse_elf(raw):
    """Read ELF64 LE program/dynamic headers without executing the object."""
    need(type(raw) is bytes and len(raw) >= 64 and raw[:4] == b'\x7fELF' and
         raw[4:7] == b'\x02\x01\x01', 'elf64_le')
    header = struct.unpack_from('<HHIQQQIHHHHHH', raw, 16)
    kind, machine, version, _, phoff, _, _, ehsize, phsize, phnum, _, _, _ = header
    need(kind in (2, 3) and machine == 183 and version == 1 and ehsize == 64 and
         phsize == 56 and 0 < phnum <= 256 and phoff >= 64 and
         phoff + phsize * phnum <= len(raw), 'aarch64_elf_headers')
    loads, dynamic, interp = [], None, None
    for index in range(phnum):
        ptype, flags, offset, virtual, _, file_size, memory_size, _ = struct.unpack_from(
            '<IIQQQQQQ', raw, phoff + index * phsize)
        need(offset <= len(raw) and file_size <= len(raw) - offset and file_size <= memory_size,
             'elf_segment_bounds')
        if ptype == 1:
            loads.append((virtual, offset, file_size))
        elif ptype == 2:
            need(dynamic is None and file_size % 16 == 0, 'elf_dynamic_segment')
            dynamic = (offset, file_size)
        elif ptype == 3:
            need(interp is None and 1 < file_size <= 256 and raw[offset + file_size - 1] == 0,
                 'elf_interpreter')
            interp = raw[offset:offset + file_size - 1].decode('ascii')
    need(loads and dynamic is not None, 'elf_dynamic_required')
    entries = []
    for at in range(dynamic[0], dynamic[0] + dynamic[1], 16):
        tag, value = struct.unpack_from('<qQ', raw, at)
        entries.append((tag, value))
        if tag == 0:
            break
    need(entries and entries[-1][0] == 0, 'elf_dynamic_terminated')
    tables = [value for tag, value in entries if tag == 5]
    lengths = [value for tag, value in entries if tag == 10]
    need(len(tables) == len(lengths) == 1 and 0 < lengths[0] <= len(raw), 'elf_string_table')
    address, length = tables[0], lengths[0]
    mapped = [offset + address - virtual for virtual, offset, size in loads
              if virtual <= address and address - virtual <= size and length <= size - (address - virtual)]
    need(len(mapped) == 1, 'elf_string_table_mapping')
    strings = raw[mapped[0]:mapped[0] + length]

    def text(index):
        need(index < len(strings), 'elf_string_offset')
        end = strings.find(b'\x00', index)
        need(end >= index and end - index <= 512, 'elf_string_terminated')
        return strings[index:end].decode('ascii')

    needed = [text(value) for tag, value in entries if tag == 1]
    need(len(needed) == len(set(needed)) and all(re.fullmatch(r'[A-Za-z0-9_.+-]+', name)
                                               for name in needed), 'elf_needed_names')
    names = [text(value) for tag, value in entries if tag == 14]
    need(len(names) <= 1, 'elf_soname_count')
    result = {'machine': 'AArch64', 'needed': needed}
    if names:
        need(re.fullmatch(r'[A-Za-z0-9_.+-]+', names[0]) is not None, 'elf_soname_name')
        result['soname'] = names[0]
    if interp:
        result['interpreter'] = interp
    return result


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

def validate_bundle(manifest, files, expected_launcher):
    """Validate supplied regular bytes; not an installation or runtime verdict."""
    need(manifest.get('schema') == 'dev.xenoid.isolated-scrcpy-bundle/v1' and
         manifest.get('version') == VERSION and manifest.get('sourceCommit') == COMMIT and
         manifest.get('sourceArchiveSha256') == SOURCE_SHA and
         manifest.get('serverSha256') == SERVER_SHA and
         manifest.get('originalAdb') == official_inputs()['originalAdb'], 'bundle_provenance')
    rows = manifest['files']
    need(isinstance(rows, dict) and set(rows) == set(files) and
         8 <= len(rows) <= 1024, 'bundle_exact_inventory')
    total = 0
    for name, row in rows.items():
        path = _relative(name)
        raw = files[name]
        need(type(raw) is bytes and row.get('type', 'regular') == 'regular' and
             len(raw) == row['bytes'] and sha(raw) == row['sha256'], 'bundle_file_hash')
        mode = _mode(row['mode'])
        if path.parts[0] == 'bin':
            need(name == 'bin/scrcpy' and mode == 0o755, 'bin_only_scrcpy')
        total += len(raw)
    need(total <= 512 * 1024 ** 2 and {'bin/scrcpy', CLIENT, LOADER, SERVER, SOURCE,
         'source/provenance.json'}.issubset(files), 'bundle_required_paths_and_bound')
    need(any(name.startswith('licenses/') and files[name] for name in files), 'bundle_licenses')
    need(type(expected_launcher) is bytes and files['bin/scrcpy'] == expected_launcher and
         expected_launcher.startswith(b'#!/bin/sh\n') and
         b'--library-path' in expected_launcher and b'/usr/bin/adb' in expected_launcher and
         b'export LD_' not in expected_launcher, 'exact_private_launcher')
    need(sha(files[SERVER]) == SERVER_SHA and len(files[SERVER]) == SERVER_BYTES and
         sha(files[SOURCE]) == SOURCE_SHA and len(files[SOURCE]) == SOURCE_BYTES,
         'official_assets_actual_bytes')
    validate_inputs(json.loads(files['source/provenance.json']))
    need(manifest.get('closureComplete') is True and manifest.get('launcher') == {
         'privateLoader': True, 'ldLibraryPathExported': False, 'binEntries': ['scrcpy']},
         'bundle_isolation_contract')
    actual_elf = {name: parse_elf(raw) for name, raw in files.items() if raw.startswith(b'\x7fELF')}
    need(CLIENT in actual_elf and LOADER in actual_elf and
         set(manifest['elf']) == set(actual_elf), 'exact_elf_inventory')
    for name, actual in actual_elf.items():
        need(name == CLIENT or name == LOADER or name.startswith('lib/'), 'elf_private_path')
        need(manifest['elf'][name] == actual, 'actual_elf_metadata')
        for needed in actual['needed']:
            target = 'lib/' + needed
            need(target in actual_elf, 'missing_transitive_needed_' + needed)
        if name.startswith('lib/') and actual.get('soname'):
            alias = 'lib/' + actual['soname']
            need(alias in files and files[alias] == files[name], 'soname_regular_alias')
    need(files.get('lib/ld-linux-aarch64.so.1') == files[LOADER], 'matching_private_loader_alias')
    timeout_validate_bundle(manifest, files)
    return {'schema': 'dev.xenoid.isolated-scrcpy-bundle-validation/v1',
            'bundleBytesAndDependencyClosureVerified': True, 'version': VERSION,
            'sourceCommit': COMMIT, 'serverSha256': SERVER_SHA, 'fileCount': len(files),
            'bytes': total, 'elfCount': len(actual_elf), 'binEntries': ['scrcpy'],
            'hostAdbSha256': ADB_SHA, 'hostExecutionPerformed': False,
            'cameraOrFullPassedClaimed': False, 'installationPerformed': False}
