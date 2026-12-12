"""Registryv3: existing two graphics overlays plus exact optional SDK compatibility."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

SCHEMA = "dev.xenoid.manager-graphics-overlay/v1"
NAMES = {"qa_graphics.py": "rootfs_graphics_addon", "qa_host_memory.py": "rootfs_graphics_host_memory_addon"}
POINTER = ".graphics-addon-overlay.json"


def need(value, code):
    if not value:
        raise RuntimeError("manager_graphics_overlay_" + code)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def doc(raw):
    def unique(items):
        value = {}
        for key, item in items:
            need(key not in value, "duplicate_json_key")
            value[key] = item
        return value
    value = json.loads(raw, object_pairs_hook=unique)
    need(isinstance(value, dict), "invalid_document")
    return value


def regular(path, *, owner=0, maximum=2 * 1024 * 1024):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno()); raw = stream.read(maximum + 1); after = os.fstat(stream.fileno())
    need(stat.S_ISREG(before.st_mode) and before.st_uid == owner and before.st_nlink == 1
         and not before.st_mode & 0o022 and len(raw) == before.st_size <= maximum, "untrusted_file")
    fields = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    need(fields(before) == fields(after), "file_changed")
    return raw, stat.S_IMODE(before.st_mode)


def directory(path, *, owner=0):
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and not path.is_symlink() and info.st_uid == owner
         and not info.st_mode & 0o022, "untrusted_directory")


def rows(manifest):
    need(manifest.get("schema") == "dev.xenoid.fleet.native-source-bundle/v1", "manifest_schema")
    selected = {}
    for name, key in NAMES.items():
        row = manifest.get(key)
        need(isinstance(row, dict) and set(row) == {"path", "bytes", "mode", "sha256", "before_sha256"}
             and row["path"] == "manager-qa/" + name and row["mode"] == "0644"
             and type(row["bytes"]) is int and 0 < row["bytes"] <= 1024 * 1024
             and isinstance(row["sha256"], str) and re.fullmatch("[a-f0-9]{64}", row["sha256"])
             and isinstance(row["before_sha256"], list) and row["before_sha256"]
             and all(isinstance(pin, str) and re.fullmatch("[a-f0-9]{64}", pin) for pin in row["before_sha256"]),
             "manifest_row_invalid")
        selected[name] = row
    return selected


def _graphics_select_overlays(base, incoming, *, owner=0):
    """Read registered candidates before deployment; missing registration is unchanged."""
    pointer = base / POINTER
    if not os.path.lexists(pointer):
        return {}
    directory(base, owner=owner)
    raw, mode = regular(pointer, owner=owner)
    need(mode == 0o600, "pointer_mode")
    value = doc(raw)
    need(set(value) == {"schema", "nativeManifestSha256"} and value["schema"] == SCHEMA
         and isinstance(value["nativeManifestSha256"], str)
         and re.fullmatch("[a-f0-9]{64}", value["nativeManifestSha256"]), "pointer_invalid")
    root = base.parent / "graphics-addon-overlays"
    directory(root, owner=owner)
    package = root / value["nativeManifestSha256"]
    directory(package, owner=owner)
    raw, _ = regular(package / "native-manifest.json", owner=owner)
    need(sha(raw) == value["nativeManifestSha256"], "manifest_pin_mismatch")
    selected = rows(doc(raw)); result = {}
    for name, row in selected.items():
        need(isinstance(incoming.get(name), str), "baseline_missing")
        baseline_pin = sha(incoming[name].encode())
        need(baseline_pin in [row["sha256"], *row["before_sha256"]], "baseline_not_recognized")
        raw, mode = regular(package / name, owner=owner)
        need(sha(raw) == row["sha256"] and len(raw) == row["bytes"] and mode == int(row["mode"], 8),
             "payload_pin_mismatch")
        if os.path.lexists(base / name):
            current, current_mode = regular(base / name, owner=owner)
            need(sha(current) in [row["sha256"], *row["before_sha256"]] and current_mode in (0o644, 0o755),
                 "installed_file_unrecognized")
        result[name] = (raw, mode)
    return result


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)


def publish(path, raw, mode):
    fd, temporary = tempfile.mkstemp(prefix=".overlay-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw); stream.flush(); os.fchmod(stream.fileno(), mode); os.fsync(stream.fileno())
        os.replace(temporary, path); sync(path.parent)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def register(base, native_raw, payloads, *, owner=0, check=False):
    """Caller holds base/.installer-lock; called only after source install verification."""
    directory(base, owner=owner)
    manifest = doc(native_raw); selected = rows(manifest); pin = sha(native_raw)
    need(set(payloads) == set(NAMES), "payload_names")
    for name, row in selected.items():
        need(sha(payloads[name]) == row["sha256"] and len(payloads[name]) == row["bytes"], "payload_pin_mismatch")
        raw, mode = regular(base / name, owner=owner)
        need(raw == payloads[name] and mode == int(row["mode"], 8), "installed_payload_not_verified")
    record = (json.dumps({"schema": SCHEMA, "nativeManifestSha256": pin}, sort_keys=True) + "\n").encode()
    pointer = base / POINTER
    if os.path.lexists(pointer):
        existing, mode = regular(pointer, owner=owner)
        need(mode == 0o600, "pointer_mode")
        prior = doc(existing)
        need(set(prior) == {"schema", "nativeManifestSha256"} and prior["schema"] == SCHEMA, "pointer_invalid")
    if check:
        return {"ok": True, "check": True, "nativeManifestSha256": pin}
    root = base.parent / "graphics-addon-overlays"
    if not root.exists(): root.mkdir(mode=0o700); sync(root.parent)
    directory(root, owner=owner)
    package = root / pin
    if not package.exists():
        temporary = Path(tempfile.mkdtemp(prefix=".overlay-", dir=root))
        try:
            publish(temporary / "native-manifest.json", native_raw, 0o600)
            for name, row in selected.items(): publish(temporary / name, payloads[name], int(row["mode"], 8))
            sync(temporary); temporary.rename(package); sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    for name, wanted in {"native-manifest.json": native_raw, **payloads}.items():
        raw, mode = regular(package / name, owner=owner)
        expected_mode = 0o600 if name == "native-manifest.json" else int(selected[name]["mode"], 8)
        need(raw == wanted and mode == expected_mode, "retained_payload_changed")
    publish(pointer, record, 0o600)
    return {"ok": True, "check": False, "nativeManifestSha256": pin}

REGISTRY_VERSION=3
SDK_SCHEMA='dev.xenoid.manager-sdk-compat-overlay/v1'
SDK_POINTER='.sdk-compat-overlay.json'
SDK_NATIVE='6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f'
SDK_BEFORE='e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f'
SDK_AFTER='73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356'
SDK_BYTES=246619
SDK_PATCH='30ceb02fa2ca1b6b7df3a0196fffb480821b544b4cee1a8811bfae1dc0675dbb'
SDK_MANIFEST='7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'


def sdk_manifest(raw):
    need(sha(raw)==SDK_MANIFEST,'sdk_manifest_pin_mismatch')
    value=doc(raw)
    need(value=={'schema':'dev.xenoid.manager-sdk-compat/v1','nativeManifestSha256':SDK_NATIVE,'path':'script_host.py','mode':'0755','bytes':SDK_BYTES,'beforeSha256':SDK_BEFORE,'afterSha256':SDK_AFTER,'patchSha256':SDK_PATCH},'sdk_manifest_invalid')
    return value


def _sdk_package(base,*,owner=0):
    pointer=base/SDK_POINTER
    if not os.path.lexists(pointer):return None
    raw,mode=regular(pointer,owner=owner);need(mode==0o600,'sdk_pointer_mode');value=doc(raw)
    need(value=={'schema':SDK_SCHEMA,'manifestSha256':SDK_MANIFEST},'sdk_pointer_invalid')
    # SDK compatibility is paired with exactly the unchanged graphics bundle.
    graphics,mode=regular(base/POINTER,owner=owner)
    need(mode==0o600 and doc(graphics)=={'schema':SCHEMA,'nativeManifestSha256':SDK_NATIVE},'sdk_graphics_registration_changed')
    root=base.parent/'sdk-compat-overlays';directory(root,owner=owner);package=root/SDK_MANIFEST;directory(package,owner=owner)
    raw,mode=regular(package/'manifest.json',owner=owner);need(mode==0o600,'sdk_manifest_mode');sdk_manifest(raw)
    raw,mode=regular(package/'script_host.py',owner=owner)
    need(sha(raw)==SDK_AFTER and len(raw)==SDK_BYTES and mode==0o755,'sdk_payload_pin_mismatch')
    return raw,mode


def select_overlays(base,incoming,*,owner=0):
    result=_graphics_select_overlays(base,incoming,owner=owner)
    selected=_sdk_package(base,owner=owner)
    if selected is None:return result
    # The controller's SCRIPT_DIR stays the originale6 source. Only explicitly
    # registered hosts receive the candidate; no global baseline replacement.
    need(isinstance(incoming.get('script_host.py'),str)and sha(incoming['script_host.py'].encode())==SDK_BEFORE,'sdk_controller_baseline_changed')
    if os.path.lexists(base/'script_host.py'):
        current,mode=regular(base/'script_host.py',owner=owner)
        need(sha(current)in{SDK_BEFORE,SDK_AFTER}and mode==0o755,'sdk_installed_file_unrecognized')
    result['script_host.py']=selected
    return result


def register_sdk(base,native_raw,payload,*,owner=0,check=False):
    """Caller holds the existing installer lock and has verified no readers."""
    directory(base,owner=owner);sdk_manifest(native_raw);need(sha(payload)==SDK_AFTER and len(payload)==SDK_BYTES,'sdk_payload_pin_mismatch')
    current,mode=regular(base/'script_host.py',owner=owner);need(current==payload and mode==0o755,'sdk_installed_payload_not_verified')
    graphics,mode=regular(base/POINTER,owner=owner);need(mode==0o600 and doc(graphics)=={'schema':SCHEMA,'nativeManifestSha256':SDK_NATIVE},'sdk_graphics_registration_changed')
    pointer=base/SDK_POINTER
    if os.path.lexists(pointer):_sdk_package(base,owner=owner)
    if check:return{'ok':True,'check':True,'manifestSha256':SDK_MANIFEST,'sdkSha256':SDK_AFTER}
    root=base.parent/'sdk-compat-overlays'
    if not root.exists():root.mkdir(mode=0o700);sync(root.parent)
    directory(root,owner=owner);package=root/SDK_MANIFEST
    if not package.exists():
        temporary=Path(tempfile.mkdtemp(prefix='.sdk-compat-',dir=root))
        try:
            publish(temporary/'manifest.json',native_raw,0o600);publish(temporary/'script_host.py',payload,0o755);sync(temporary);temporary.rename(package);sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    raw,mode=regular(package/'manifest.json',owner=owner);need(raw==native_raw and mode==0o600,'sdk_retained_manifest_changed')
    raw,mode=regular(package/'script_host.py',owner=owner);need(raw==payload and mode==0o755,'sdk_retained_payload_changed')
    record=(json.dumps({'schema':SDK_SCHEMA,'manifestSha256':SDK_MANIFEST},sort_keys=True)+'\n').encode();publish(pointer,record,0o600)
    _sdk_package(base,owner=owner)
    return{'ok':True,'check':False,'manifestSha256':SDK_MANIFEST,'sdkSha256':SDK_AFTER,'registryVersion':3}


# Versioned binding only: both packages contain the exact same SDK73a bytes.
# The preceding v3 source is retained verbatim; its public selectors below are
# replaced with exact two-family readers, not a configurable pin allowlist.
LEGACY_SDK_NATIVE = SDK_NATIVE
LEGACY_SDK_MANIFEST = SDK_MANIFEST
SDK_NATIVE = '32b6920a892440932200b5f50d6a11efa37f983185d943f208979de130914312'
SDK_MANIFEST = 'fcfae495489e752fcf3e8187b051510e2bf7d6cdcba7cb38176fb2d76a152eab'
REGISTRY_VERSION = 4


def family(manifest_sha):
    native = {LEGACY_SDK_MANIFEST: LEGACY_SDK_NATIVE, SDK_MANIFEST: SDK_NATIVE}.get(manifest_sha)
    need(native is not None, 'sdk_manifest_pin_mismatch')
    return {'native': native, 'manifest': manifest_sha}


def sdk_manifest(raw):
    selected = family(sha(raw))
    value = doc(raw)
    need(value == {'schema': 'dev.xenoid.manager-sdk-compat/v1',
        'nativeManifestSha256': selected['native'], 'path': 'script_host.py',
        'mode': '0755', 'bytes': SDK_BYTES, 'beforeSha256': SDK_BEFORE,
        'afterSha256': SDK_AFTER, 'patchSha256': SDK_PATCH}, 'sdk_manifest_invalid')
    return value


def sdk_pointer(base, *, owner=0):
    path = base / SDK_POINTER
    if not os.path.lexists(path):
        return None
    raw, mode = regular(path, owner=owner)
    value = doc(raw)
    need(mode == 0o600 and set(value) == {'schema', 'manifestSha256'}
         and value['schema'] == SDK_SCHEMA, 'sdk_pointer_invalid')
    family(value['manifestSha256'])
    return raw


def retained_sdk(base, manifest_sha, *, owner=0):
    """Authenticate a historical SDK package without relabeling its native binding."""
    selected = family(manifest_sha)
    root = base.parent / 'sdk-compat-overlays'; directory(root, owner=owner)
    package = root / manifest_sha; directory(package, owner=owner)
    raw, mode = regular(package / 'manifest.json', owner=owner)
    need(mode == 0o600 and sha(raw) == selected['manifest'], 'sdk_manifest_pin_mismatch')
    sdk_manifest(raw)
    payload, mode = regular(package / 'script_host.py', owner=owner)
    need(sha(payload) == SDK_AFTER and len(payload) == SDK_BYTES and mode == 0o755,
         'sdk_payload_pin_mismatch')
    return payload, mode


def _sdk_package(base, *, owner=0):
    pointer = sdk_pointer(base, owner=owner)
    if pointer is None:
        return None
    selected = family(doc(pointer)['manifestSha256'])
    graphics, mode = regular(base / POINTER, owner=owner)
    need(mode == 0o600 and doc(graphics) == {'schema': SCHEMA,
        'nativeManifestSha256': selected['native']}, 'sdk_graphics_registration_changed')
    return retained_sdk(base, selected['manifest'], owner=owner)


def register_sdk(base, native_raw, payload, *, owner=0, check=False, previous_manifest_sha256=None):
    """Publish an exact family; a cross-family move must name its prior pointer.

    The versioned installer separately verifies the original operation/backup
    chain before using the explicit previous-manifest argument.
    """
    directory(base, owner=owner); value = sdk_manifest(native_raw)
    selected = family(sha(native_raw))
    need(sha(payload) == SDK_AFTER and len(payload) == SDK_BYTES, 'sdk_payload_pin_mismatch')
    current, mode = regular(base / 'script_host.py', owner=owner)
    need(current == payload and mode == 0o755, 'sdk_installed_payload_not_verified')
    graphics, mode = regular(base / POINTER, owner=owner)
    need(mode == 0o600 and doc(graphics) == {'schema': SCHEMA,
        'nativeManifestSha256': value['nativeManifestSha256']}, 'sdk_graphics_registration_changed')
    prior = sdk_pointer(base, owner=owner)
    if prior is not None:
        prior_pin = doc(prior)['manifestSha256']
        if prior_pin != selected['manifest']:
            need(prior_pin == previous_manifest_sha256
                 and (prior_pin, selected['manifest']) == (LEGACY_SDK_MANIFEST, SDK_MANIFEST),
                 'sdk_native_transition_required')
            retained_sdk(base, prior_pin, owner=owner)
        else:
            _sdk_package(base, owner=owner)
    else:
        need(previous_manifest_sha256 is None, 'sdk_previous_pointer_missing')
    if check:
        return {'ok': True, 'check': True, 'manifestSha256': selected['manifest'], 'sdkSha256': SDK_AFTER}
    root = base.parent / 'sdk-compat-overlays'
    if not root.exists(): root.mkdir(mode=0o700); sync(root.parent)
    directory(root, owner=owner); package = root / selected['manifest']
    if not package.exists():
        temporary = Path(tempfile.mkdtemp(prefix='.sdk-compat-v4-', dir=root))
        try:
            publish(temporary / 'manifest.json', native_raw, 0o600)
            publish(temporary / 'script_host.py', payload, 0o755)
            sync(temporary); temporary.rename(package); sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    retained_sdk(base, selected['manifest'], owner=owner)
    record = (json.dumps({'schema': SDK_SCHEMA, 'manifestSha256': selected['manifest']}, sort_keys=True)+'\n').encode()
    publish(base / SDK_POINTER, record, 0o600)
    _sdk_package(base, owner=owner)
    return {'ok': True, 'check': False, 'manifestSha256': selected['manifest'],
            'sdkSha256': SDK_AFTER, 'registryVersion': REGISTRY_VERSION}


# Exact source-QA successor. Retain all v4 source above and both historical
# families; cross-family writes still require an authenticated prior pointer.
PREVIOUS_SDK_NATIVE = SDK_NATIVE
PREVIOUS_SDK_MANIFEST = SDK_MANIFEST
SDK_NATIVE = 'c2eecb0f8641cf3e5d6bb4208de10a6b65bdbdcc372d6111b539012415bb153a'
SDK_MANIFEST = '341f369733c5bd0e6a301386c43d85484b834c18efc11fa9b29d7cfc380e86bf'
REGISTRY_VERSION = 5

def family(manifest_sha):
    native = {LEGACY_SDK_MANIFEST: LEGACY_SDK_NATIVE,
        PREVIOUS_SDK_MANIFEST: PREVIOUS_SDK_NATIVE, SDK_MANIFEST: SDK_NATIVE}.get(manifest_sha)
    need(native is not None, 'sdk_manifest_pin_mismatch')
    return {'native': native, 'manifest': manifest_sha}

def register_sdk(base, native_raw, payload, *, owner=0, check=False, previous_manifest_sha256=None):
    """Publish an exact family; a cross-family move must name its prior pointer.

    The versioned installer separately verifies the original operation/backup
    chain before using the explicit previous-manifest argument.
    """
    directory(base, owner=owner); value = sdk_manifest(native_raw)
    selected = family(sha(native_raw))
    need(sha(payload) == SDK_AFTER and len(payload) == SDK_BYTES, 'sdk_payload_pin_mismatch')
    current, mode = regular(base / 'script_host.py', owner=owner)
    need(current == payload and mode == 0o755, 'sdk_installed_payload_not_verified')
    graphics, mode = regular(base / POINTER, owner=owner)
    need(mode == 0o600 and doc(graphics) == {'schema': SCHEMA,
        'nativeManifestSha256': value['nativeManifestSha256']}, 'sdk_graphics_registration_changed')
    prior = sdk_pointer(base, owner=owner)
    if prior is not None:
        prior_pin = doc(prior)['manifestSha256']
        if prior_pin != selected['manifest']:
            need(prior_pin == previous_manifest_sha256
                 and selected['manifest'] == SDK_MANIFEST and prior_pin in {LEGACY_SDK_MANIFEST, PREVIOUS_SDK_MANIFEST},
                 'sdk_native_transition_required')
            retained_sdk(base, prior_pin, owner=owner)
        else:
            _sdk_package(base, owner=owner)
    else:
        need(previous_manifest_sha256 is None, 'sdk_previous_pointer_missing')
    if check:
        return {'ok': True, 'check': True, 'manifestSha256': selected['manifest'], 'sdkSha256': SDK_AFTER}
    root = base.parent / 'sdk-compat-overlays'
    if not root.exists(): root.mkdir(mode=0o700); sync(root.parent)
    directory(root, owner=owner); package = root / selected['manifest']
    if not package.exists():
        temporary = Path(tempfile.mkdtemp(prefix='.sdk-compat-v5-', dir=root))
        try:
            publish(temporary / 'manifest.json', native_raw, 0o600)
            publish(temporary / 'script_host.py', payload, 0o755)
            sync(temporary); temporary.rename(package); sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    retained_sdk(base, selected['manifest'], owner=owner)
    record = (json.dumps({'schema': SDK_SCHEMA, 'manifestSha256': selected['manifest']}, sort_keys=True)+'\n').encode()
    publish(base / SDK_POINTER, record, 0o600)
    _sdk_package(base, owner=owner)
    return {'ok': True, 'check': False, 'manifestSha256': selected['manifest'],
            'sdkSha256': SDK_AFTER, 'registryVersion': REGISTRY_VERSION}


# Fixed functional prestart families; every original v5 byte above is retained.
# No new SDK worker/source installer, service or runtime APIs are introduced.
FUNCTIONAL_FAMILIES = {'75a26f3f34eb55211de2adab13667b4b8177b4f6d625bb7dde3f1d7069467dec': {'native': '2c58d98bd3160c35d389c2958b056a9bc7744a3a9a155fae88764a2039843fdb', 'parent': '7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'}, 'b14f8cbe4aac62401698b4628efceb49ce853fac562d6eb176570966b0fc473f': {'native': 'a1fe83627a4ad0823ce3ebdc344b0d0784eb59824301216a070ebe3aa379a03f', 'parent': '341f369733c5bd0e6a301386c43d85484b834c18efc11fa9b29d7cfc380e86bf'}}
_FUNCTIONAL_V5_FAMILY = family
_FUNCTIONAL_V5_REGISTER_SDK = register_sdk

def family(manifest_sha):
    if manifest_sha in FUNCTIONAL_FAMILIES:
        row = FUNCTIONAL_FAMILIES[manifest_sha]
        return {'native': row['native'], 'manifest': manifest_sha}
    return _FUNCTIONAL_V5_FAMILY(manifest_sha)

def register_sdk(base, native_raw, payload, *, owner=0, check=False, previous_manifest_sha256=None):
    need(sha(native_raw) not in FUNCTIONAL_FAMILIES, 'functional_requires_typed_registration')
    return _FUNCTIONAL_V5_REGISTER_SDK(base, native_raw, payload, owner=owner, check=check,
                                      previous_manifest_sha256=previous_manifest_sha256)

def register_functional(base, sdk_raw, payload, *, owner=0, check=False, previous_manifest_sha256):
    """Publish exact metadata after caller verified source, QA bytes and backups.

    Existing installer lock and reader quiescence are caller requirements. Only
    the matching original family or exact reuse is admitted; SDK73 stays exact.
    """
    base = Path(base); directory(base, owner=owner)
    pin = sha(sdk_raw); need(pin in FUNCTIONAL_FAMILIES, 'functional_manifest_pin')
    target = FUNCTIONAL_FAMILIES[pin]; value = sdk_manifest(sdk_raw)
    need(value['nativeManifestSha256'] == target['native'], 'functional_native_binding')
    need(sha(payload) == SDK_AFTER and len(payload) == SDK_BYTES, 'sdk_payload_pin_mismatch')
    current, mode = regular(base / 'script_host.py', owner=owner)
    need(current == payload and mode == 0o755, 'sdk_installed_payload_not_verified')
    graphics, mode = regular(base / POINTER, owner=owner)
    need(mode == 0o600 and doc(graphics) == {'schema': SCHEMA, 'nativeManifestSha256': target['native']},
         'sdk_graphics_registration_changed')
    prior = sdk_pointer(base, owner=owner); need(prior is not None, 'functional_existing_registration_required')
    prior_pin = doc(prior)['manifestSha256']
    need(prior_pin == previous_manifest_sha256 and prior_pin in {target['parent'], pin}, 'functional_parent_mismatch')
    retained_sdk(base, prior_pin, owner=owner)
    root = base.parent / 'sdk-compat-overlays'; directory(root, owner=owner); package = root / pin
    if os.path.lexists(package):
        directory(package, owner=owner)
        need({p.name for p in package.iterdir()} == {'manifest.json', 'script_host.py'}, 'functional_package_scope')
        retained_sdk(base, pin, owner=owner)
    if check:
        return {'ok': True, 'check': True, 'manifestSha256': pin, 'nativeManifestSha256': target['native'],
                'sdkSha256': SDK_AFTER, 'sdkChanges': 0, 'registrationChanges': int(prior_pin != pin)}
    if not os.path.lexists(package):
        temporary = Path(tempfile.mkdtemp(prefix='.functional-sdk-', dir=root))
        try:
            publish(temporary / 'manifest.json', sdk_raw, 0o600)
            publish(temporary / 'script_host.py', payload, 0o755)
            sync(temporary); temporary.rename(package); sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    retained_sdk(base, pin, owner=owner)
    need(sdk_pointer(base, owner=owner) == prior, 'functional_pointer_raced')
    after, mode = regular(base / 'script_host.py', owner=owner)
    need(after == current and mode == 0o755, 'sdk_installed_payload_not_verified')
    after, mode = regular(base / POINTER, owner=owner)
    need(after == graphics and mode == 0o600, 'sdk_graphics_registration_changed')
    pointer = (json.dumps({'schema': SDK_SCHEMA, 'manifestSha256': pin}, sort_keys=True) + '\n').encode()
    if prior != pointer: publish(base / SDK_POINTER, pointer, 0o600)
    _sdk_package(base, owner=owner)
    return {'ok': True, 'check': False, 'manifestSha256': pin, 'nativeManifestSha256': target['native'],
            'sdkSha256': SDK_AFTER, 'sdkChanges': 0, 'registrationChanges': int(prior != pointer)}

# Exact public126 source family; existing v5/115/116 entries and SDK73 are retained.
FUNCTIONAL_FAMILIES = {**FUNCTIONAL_FAMILIES, 'b7293a346cc54acb7331626bf3e9d312011749d196367f24ba756fa274f1d4a8': {'native': '0c3fdcf7d2aa1c86511ac23a55d66bb6ac28e80d45d08319a90a79f79da15d6a', 'parent': '7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'}}

# Separate held QA-only family; all existing115/116/126 implementations above remain exact.
_QA_PREVIOUS_FAMILIES = dict(FUNCTIONAL_FAMILIES)
FUNCTIONAL_FAMILIES = dict(FUNCTIONAL_FAMILIES)
FUNCTIONAL_FAMILIES['5d362d369b13c701c8469dfe2b2f71a3ce8caff1dfafab02844cd496eb9de871'] = {'native': '3ba56589cbf3eb27a7b5f2e64466696f691d06cd46f86c53d7b4c3cb2abfb211', 'parent': 'b14f8cbe4aac62401698b4628efceb49ce853fac562d6eb176570966b0fc473f'}

FUNCTIONAL_FAMILIES={**FUNCTIONAL_FAMILIES,'996adad4531d6f84551de5ae431f9bd486bdd4f5b3ac20ce84287e1db3b4e488':{'native': '08906f46c448a336cf617eebbf0ab1c48e7c890333c6c996b53beba0bc4957f1', 'parent': '7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'}}

# Exact compatible graphics successor; original families/bootstrap unchanged.
FUNCTIONAL_FAMILIES={**FUNCTIONAL_FAMILIES,'ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019':{'native': '0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965', 'parent': '5d362d369b13c701c8469dfe2b2f71a3ce8caff1dfafab02844cd496eb9de871'}}

COMPATIBLE_ROOT113_CHILD_SDK='ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019'
COMPATIBLE_ROOT113_PARENT_SDK='7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'
def _compatible113_register_functional(base, sdk_raw, payload, *, owner=0, check=False, previous_manifest_sha256):
    """Publish exact metadata after caller verified source, QA bytes and backups.

    Existing installer lock and reader quiescence are caller requirements. Only
    the matching original family or exact reuse is admitted; SDK73 stays exact.
    """
    base = Path(base); directory(base, owner=owner)
    pin = sha(sdk_raw); need(pin in FUNCTIONAL_FAMILIES, 'functional_manifest_pin')
    need(pin==COMPATIBLE_ROOT113_CHILD_SDK,'compatible113_sdk_only'); target={**FUNCTIONAL_FAMILIES[pin],'parent':COMPATIBLE_ROOT113_PARENT_SDK}; value = sdk_manifest(sdk_raw)
    need(value['nativeManifestSha256'] == target['native'], 'functional_native_binding')
    need(sha(payload) == SDK_AFTER and len(payload) == SDK_BYTES, 'sdk_payload_pin_mismatch')
    current, mode = regular(base / 'script_host.py', owner=owner)
    need(current == payload and mode == 0o755, 'sdk_installed_payload_not_verified')
    graphics, mode = regular(base / POINTER, owner=owner)
    need(mode == 0o600 and doc(graphics) == {'schema': SCHEMA, 'nativeManifestSha256': target['native']},
         'sdk_graphics_registration_changed')
    prior = sdk_pointer(base, owner=owner); need(prior is not None, 'functional_existing_registration_required')
    prior_pin = doc(prior)['manifestSha256']
    need(prior_pin == previous_manifest_sha256 and prior_pin in {target['parent'], pin}, 'functional_parent_mismatch')
    retained_sdk(base, prior_pin, owner=owner)
    root = base.parent / 'sdk-compat-overlays'; directory(root, owner=owner); package = root / pin
    if os.path.lexists(package):
        directory(package, owner=owner)
        need({p.name for p in package.iterdir()} == {'manifest.json', 'script_host.py'}, 'functional_package_scope')
        retained_sdk(base, pin, owner=owner)
    if check:
        return {'ok': True, 'check': True, 'manifestSha256': pin, 'nativeManifestSha256': target['native'],
                'sdkSha256': SDK_AFTER, 'sdkChanges': 0, 'registrationChanges': int(prior_pin != pin)}
    if not os.path.lexists(package):
        temporary = Path(tempfile.mkdtemp(prefix='.functional-sdk-', dir=root))
        try:
            publish(temporary / 'manifest.json', sdk_raw, 0o600)
            publish(temporary / 'script_host.py', payload, 0o755)
            sync(temporary); temporary.rename(package); sync(root)
        finally:
            if temporary.exists():
                import shutil
                shutil.rmtree(temporary)
    retained_sdk(base, pin, owner=owner)
    need(sdk_pointer(base, owner=owner) == prior, 'functional_pointer_raced')
    after, mode = regular(base / 'script_host.py', owner=owner)
    need(after == current and mode == 0o755, 'sdk_installed_payload_not_verified')
    after, mode = regular(base / POINTER, owner=owner)
    need(after == graphics and mode == 0o600, 'sdk_graphics_registration_changed')
    pointer = (json.dumps({'schema': SDK_SCHEMA, 'manifestSha256': pin}, sort_keys=True) + '\n').encode()
    if prior != pointer: publish(base / SDK_POINTER, pointer, 0o600)
    _sdk_package(base, owner=owner)
    return {'ok': True, 'check': False, 'manifestSha256': pin, 'nativeManifestSha256': target['native'],
            'sdkSha256': SDK_AFTER, 'sdkChanges': 0, 'registrationChanges': int(prior != pointer)}
_COMPATIBLE113_PRIOR_REGISTER=register_functional
def register_functional(base,sdk_raw,payload,*,owner=0,check=False,previous_manifest_sha256):
 if sha(sdk_raw)==COMPATIBLE_ROOT113_CHILD_SDK and previous_manifest_sha256 in(COMPATIBLE_ROOT113_PARENT_SDK,COMPATIBLE_ROOT113_CHILD_SDK):
  return _compatible113_register_functional(base,sdk_raw,payload,owner=owner,check=check,previous_manifest_sha256=previous_manifest_sha256)
 return _COMPATIBLE113_PRIOR_REGISTER(base,sdk_raw,payload,owner=owner,check=check,previous_manifest_sha256=previous_manifest_sha256)
