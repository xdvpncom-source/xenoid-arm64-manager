"""Check, apply or restore the native APK recovery controller hook.

Run the staged copy with the controller Python -IB after verifying SHA256SUMS.
Only the control service restarts. Android workers remain running.
"""
import argparse
from contextlib import closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import tempfile
import time
import urllib.request


STAGE = Path(__file__).resolve().parent
CURRENT = Path('/opt/xenoid-fleet-panel/current')
DATABASE = Path('/var/lib/xenoid-fleet-control/fleet.sqlite3')
SERVICES = ('xenoid-fleet-control.service',)
HEALTH_URL = 'http://127.0.0.1:8789/'
ROUTING_SOURCE = STAGE / 'routing.py'
PREVIOUS_MANIFEST_SHA = '1be3e41479e63087ed3ca90bc6b5731633a09586ad042777929bb8f326e5d0a4'
PREVIOUS_JOBS_SHA = '0ba346e6682b1a92764a16c64f50bd7bf35fdd872472b639c97581f6ccdcf596'
PREVIOUS_V2_MANIFEST_SHA = '4459aea1964c452dafb1a476cef4a563c92720f6b3eb41cc518ae095481468df'
PREVIOUS_V2_JOBS_SHA = '44383bf6e83da0d6bf02b09afacb49e13ffcc2895fd1affa751e63ca919cf102'


def need(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def trusted(path, directory=False, mode=None):
    st = path.lstat()
    kind = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode) and st.st_nlink == 1
    need(kind and st.st_uid == os.geteuid() and not st.st_mode & 0o022
         and path.resolve(strict=True) == path, 'untrusted_path')
    need(mode is None or stat.S_IMODE(st.st_mode) == mode, 'unexpected_permissions')
    return st


def read(path, pin=None, mode=None):
    before = trusted(path, mode=mode)
    need(before.st_size <= 8 * 1024**2, 'oversize_source')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        need(os.path.samestat(before, os.fstat(stream.fileno())), 'file_changed')
        raw = stream.read(before.st_size + 1)
    after = trusted(path, mode=mode)
    need(os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns
         and len(raw) == before.st_size, 'file_changed')
    need(pin is None or sha(raw) == pin, 'digest_mismatch')
    return raw


def publish(path, raw, expected=None, mode=0o644):
    """Create immutable artifacts or atomically replace a byte-verified file."""
    if expected is not None or not os.path.lexists(path):
        trusted(path.parent, directory=True)
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.apk-native-recovery-')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fchmod(fd, mode)
                os.fsync(stream.fileno())
            if expected is None:
                os.link(temporary, path)
            else:
                need(read(path, mode=mode) == expected, 'controller_changed')
                os.replace(temporary, path)
                temporary = None
        finally:
            if temporary is not None:
                os.unlink(temporary)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    need(read(path, mode=mode) == raw, 'stored_content_mismatch')


def busy():
    """External loop workers do not prevent a controller-only deployment."""
    with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True, timeout=5)) as db:
        return bool(db.execute(
            "SELECT EXISTS(SELECT 1 FROM jobs WHERE status IN ('queued', 'running'))"
        ).fetchone()[0])


def control(action):
    need(action in ('start', 'stop'), 'invalid_service_action')
    services = SERVICES if action == 'start' else tuple(reversed(SERVICES))
    for service in services:
        subprocess.run(['/usr/bin/systemctl', action, service], check=True, timeout=120)


def health(panel):
    deadline = time.monotonic() + 30
    while True:
        try:
            subprocess.run(['/usr/sbin/runuser', '-u', 'xenoid-fleetctl', '--',
                            str(panel / 'venv/bin/python'), '-B', '-c',
                            'from control_wire import request; request("apk.list", {})'],
                           cwd=panel, check=True, timeout=8, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            with urllib.request.urlopen(HEALTH_URL, timeout=4) as response:
                body = response.read(2 * 1024**2)
                need(response.status == 200 and b'<html' in body.lower()
                     and b'<form' in body.lower(), 'panel_not_healthy')
            return
        except (OSError, RuntimeError, subprocess.SubprocessError):
            need(time.monotonic() < deadline, 'panel_not_healthy')
            time.sleep(1)


def load_patch():
    trusted(STAGE, directory=True)
    source = read(STAGE / 'patch.py')
    namespace = {'__name__': 'apk_native_recovery_patch', '__file__': str(STAGE / 'patch.py')}
    exec(compile(source, namespace['__file__'], 'exec'), namespace)
    pins = namespace['PINNED']
    need(isinstance(pins, dict) and set(pins) == {'jobs.py'}, 'invalid_pins')
    need(re.fullmatch(r'[a-f0-9]{64}', pins['jobs.py']), 'invalid_pin_digest')
    dependencies = namespace['DEPENDENCIES']
    need(isinstance(dependencies, dict) and dependencies, 'invalid_dependencies')
    return namespace, source


def dependency_paths(panel, dependencies):
    result = {}
    for name, digest in dependencies.items():
        path = Path(name)
        need((not path.is_absolute() and path.parent == Path('.'))
             or path.is_absolute() and path.parent in (CURRENT, panel), 'invalid_dependency_path')
        need(re.fullmatch(r'(?:panel_apk_(?:recovery|install_mode)_[a-f0-9]{64}|apk_replacement)\.py',
                          path.name) and re.fullmatch(r'[a-f0-9]{64}', digest), 'invalid_dependency')
        target = panel / path.name
        need(target not in result, 'duplicate_dependency')
        result[target] = digest
    return result


def check_cache(panel, paths):
    cache = panel / '__pycache__'
    if os.path.lexists(cache):
        trusted(cache, directory=True)
    for name in paths:
        if not name.endswith('.py'):
            continue
        stem = Path(name).stem
        need(not os.path.lexists(panel / (stem + '.pyc'))
             and not any(cache.glob(stem + '.*.pyc')), 'unexpected_cached_code')


def reviewed_manifest(panel, history, pins, filename, manifest_sha, jobs_sha, version):
    """Verify a deployment selected by a finite, reviewed source fingerprint."""
    path = history / filename
    if not os.path.lexists(path):
        return None
    raw = read(path, manifest_sha, 0o600)
    prior = json.loads(raw)
    need(type(prior) is dict and prior.get('version') == version and prior.get('baseline') == pins,
         'unsupported_previous_manifest')
    targets = prior.get('target')
    need(type(targets) is dict and len(targets) == 3
         and targets.get('jobs.py') == jobs_sha, 'unsupported_previous_targets')
    prefixes = set()
    for name, digest in targets.items():
        if name == 'jobs.py':
            continue
        match = re.fullmatch(r'(panel_apk_(?:native_recovery|install_mode)_)([a-f0-9]{64})\.py', name)
        need(match and match[2] == digest, 'unsupported_previous_artifact')
        prefixes.add(match[1])
        read(panel / name, digest, 0o644)
    need(prefixes == {'panel_apk_native_recovery_', 'panel_apk_install_mode_'},
         'unsupported_previous_scope')
    need(type(prior.get('dependencies')) is dict and prior['dependencies'],
         'unsupported_previous_dependencies')
    for dependency, digest in dependency_paths(panel, prior['dependencies']).items():
        read(dependency, digest, 0o644)
    return prior


def previous_manifest(panel, history, pins):
    """Recognize the reviewed v1 deployment and preserve its original manifest."""
    return reviewed_manifest(panel, history, pins, 'manifest.json',
                             PREVIOUS_MANIFEST_SHA, PREVIOUS_JOBS_SHA, 1)


def previous_manifests(panel, history, pins):
    candidates = (
        previous_manifest(panel, history, pins),
        reviewed_manifest(panel, history, pins,
                          'manifest-' + PREVIOUS_V2_MANIFEST_SHA + '.json',
                          PREVIOUS_V2_MANIFEST_SHA, PREVIOUS_V2_JOBS_SHA, 2),
    )
    return tuple(candidate for candidate in candidates if candidate is not None)


def switch(panel, action):
    patch, patch_source = load_patch()
    pins = patch['PINNED']
    dependencies = dependency_paths(panel, patch['DEPENDENCIES'])
    history = panel / '.apk-native-recovery-history'
    has_history = os.path.lexists(history)
    if has_history:
        trusted(history, directory=True, mode=0o700)
    original = {name: read(panel / name, mode=0o644) for name in pins}
    bases = {name: read(history / (digest + '.before'), digest, 0o600)
             if os.path.lexists(history / (digest + '.before')) else original[name]
             for name, digest in pins.items()}
    need(all(sha(bases[name]) == digest for name, digest in pins.items()), 'unsupported_panel')
    controller_source = read(STAGE / 'controller.py')
    probe_source = read(STAGE / 'probe.py')
    routing_source = read(ROUTING_SOURCE)
    compile(probe_source, 'probe.py', 'exec')
    rendered = patch['render'](bases, controller_source, probe_source, routing_source)
    need(isinstance(rendered, dict) and all(type(raw) is bytes for raw in rendered.values()),
         'invalid_render')
    for name, raw in rendered.items():
        need(name in pins or re.fullmatch(r'panel_apk_(?:native_recovery|install_mode)_[a-f0-9]{64}\.py',
                                         name), 'invalid_output_name')
        compile(raw, name, 'exec')
    updated = {**bases, **rendered}
    replacements = {name: updated[name] for name in pins if updated[name] != bases[name]}
    immutable = {name: raw for name, raw in rendered.items() if name not in pins}
    need(set(replacements) == {'jobs.py'} and len(immutable) == 2, 'unexpected_patch_scope')
    prefixes = set()
    for name, raw in immutable.items():
        match = re.fullmatch(r'(panel_apk_(?:native_recovery|install_mode)_)([a-f0-9]{64})\.py', name)
        need(match and match[2] == sha(raw), 'invalid_artifact_digest')
        prefixes.add(match[1])
    need(prefixes == {'panel_apk_native_recovery_', 'panel_apk_install_mode_'},
         'unexpected_module_scope')
    manifest = json.dumps(dict(version=2, baseline=pins,
                              dependencies=patch['DEPENDENCIES'],
                              target={name: sha(raw) for name, raw in updated.items()},
                              controller=sha(controller_source), probe=sha(probe_source),
                              routing=sha(routing_source), patch=sha(patch_source)),
                          sort_keys=True, separators=(',', ':')).encode() + b'\n'
    manifest_path = history / ('manifest-' + sha(manifest) + '.json')
    if os.path.lexists(manifest_path):
        need(read(manifest_path, mode=0o600) == manifest, 'history_changed')
    priors = previous_manifests(panel, history, pins)
    current = original == {name: updated[name] for name in pins}
    known_previous = any(sha(original['jobs.py']) == prior['target']['jobs.py'] for prior in priors)
    installed = any(original[name] != bases[name] for name in pins)
    if installed:
        need(has_history and (known_previous or current and os.path.lexists(manifest_path)),
             'missing_history')
        for digest in pins.values():
            read(history / (digest + '.before'), digest, 0o600)
    for name in pins:
        need(original[name] in (bases[name], updated[name]) or known_previous, 'controller_changed')
    for name, raw in immutable.items():
        if current or os.path.lexists(panel / name):
            read(panel / name, sha(raw), 0o644)

    def verify_dependencies():
        for path, digest in dependencies.items():
            read(path, digest, 0o644)

    def verify_artifacts(required=False):
        for name, raw in immutable.items():
            if required or os.path.lexists(panel / name):
                read(panel / name, sha(raw), 0o644)

    def verify_history():
        for digest in pins.values():
            read(history / (digest + '.before'), digest, 0o600)
        if action == 'apply' or current:
            need(read(manifest_path, mode=0o600) == manifest, 'history_changed')
        need(previous_manifests(panel, history, pins) == priors, 'history_changed')

    verify_dependencies()
    checked_names = [*updated, *(path.name for path in dependencies)]
    for prior in priors:
        checked_names.extend(prior['target'])
    check_cache(panel, checked_names)
    health(panel)
    occupied = busy()
    target = bases if action == 'rollback' else updated
    target_existing = {name: target[name] for name in pins}
    changed = action != 'check' and original != target_existing
    if changed:
        need(not occupied, 'controller_busy')
        if action == 'apply':
            history.mkdir(mode=0o700, exist_ok=True)
            trusted(history, directory=True, mode=0o700)
            for name, digest in pins.items():
                publish(history / (digest + '.before'), bases[name], mode=0o600)
            publish(manifest_path, manifest, mode=0o600)
            for name, raw in immutable.items():
                publish(panel / name, raw)
        need(CURRENT.resolve(strict=True) == panel and not busy(), 'controller_changed_or_busy')

        def contents():
            return {name: read(panel / name, mode=0o644) for name in pins}

        stop_attempted = False
        starting = False
        try:
            stop_attempted = True
            control('stop')
            need(not busy(), 'controller_busy')
            need(CURRENT.resolve(strict=True) == panel and contents() == original, 'controller_changed')
            verify_dependencies()
            verify_history()
            verify_artifacts(action == 'apply' or current)
            check_cache(panel, checked_names)
            for name in replacements:
                if original[name] != target_existing[name]:
                    publish(panel / name, target_existing[name], expected=original[name])
            need(contents() == target_existing, 'panel_readback')
            starting = True
            control('start')
            health(panel)
            need(CURRENT.resolve(strict=True) == panel and contents() == target_existing,
                 'controller_changed')
            verify_dependencies()
            verify_history()
            verify_artifacts(action == 'apply' or current)
        except BaseException:
            if starting:
                need(not busy(), 'recovery_busy')
                control('stop')
                if busy():
                    control('start')
                    health(panel)
                    raise RuntimeError('recovery_busy')
            if stop_attempted:
                found = contents()
                need(all(found[name] in (original[name], target_existing[name]) for name in pins),
                     'controller_changed')
                for name in reversed(tuple(replacements)):
                    if found[name] != original[name]:
                        publish(panel / name, original[name], expected=found[name])
                control('start')
                health(panel)
            raise
    actual = target_existing if changed else original
    return dict(ok=True, current=actual == {name: updated[name] for name in pins},
                changed=changed, healthy=True, busy=occupied,
                previous=any(sha(actual['jobs.py']) == prior['target']['jobs.py'] for prior in priors),
                files={name: sha(raw) for name, raw in actual.items()}, manifest=sha(manifest))


def deploy(action):
    need(action in ('check', 'apply', 'rollback'), 'bad_action')
    panel = CURRENT.resolve(strict=True)
    before = trusted(panel, directory=True)
    fd = os.open(panel, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        need(os.path.samestat(before, os.fstat(fd)), 'controller_changed')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return switch(panel, action)
    finally:
        os.close(fd)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('action', choices=['check', 'apply', 'rollback'])
    need(os.geteuid() == 0, 'root_required')
    print(json.dumps(deploy(parser.parse_args().action)))
