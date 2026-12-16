"""Generate a private staging directory from the controller's jobs.py and the cache client.

Run offline as patch_panel.py JOBS_PY PANEL_PY NEW_DIR. The resulting jobs.py
contains the operator's panel code and must stay out of public releases.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re


DS_ONLY = 'b84b74505f8fb1e20e4aa2979c96c8df7ed598932650747487bb0e2640c1786a'
HAL_VERSIONS = {
    '71043994b57b943d187b0878f4678fa0722d8c839ee1e139ad60cba150aa2aa7',
    '8737b95b317597f72261efdf02109f0f949ab3fc4e17b014e682e04bd0bd6e9d',
}
HAL_BLOCK = re.compile(
    rb'^ {16}if not host.get\("devices"\):\n'
    rb' {20}from panel_hal_[0-9a-f]{64} import prepare as prepare_hal_cache\n'
    rb' {20}prepare_hal_cache\(ssh, log\)\n', re.MULTILINE)
GRAPHICS = (b'ensure_graphics_host(host["id"], ssh, log, '
            b'descriptor_sha256=GRAPHICS_BOOTSTRAP_DESCRIPTOR_SHA256, error=RemoteError)\n')
CREATE_SHA = '4b6636148f20b63104c7e7975b3b72911de2f5e42c57f49e415fe978041739b6'
CREATE_ADAPTER = '''    class PrebuiltUpstream(fleet["Upstream"]):
        def require(self, device_id, arguments):
            if arguments[:1] == ["up"] and "--skip-build" not in arguments:
                arguments = [*arguments, "--skip-build"]
            return super().require(device_id, arguments)

    upstream = PrebuiltUpstream()
'''

# Executed in the controller. Only the pinned, in-memory creation script
# changes. Other jobs and the installed Fleet executable keep their behavior.
HELPERS = f'''


def _prebuilt_create_source(source):
    line = '    upstream = fleet["Upstream"]()\\n'
    if hashlib.sha256(source.encode()).hexdigest() != {CREATE_SHA!r} or source.count(line) != 1:
        raise RemoteError("Unsupported panel creation script")
    return source.replace(line, {CREATE_ADAPTER!r})


def _managed_cache(receipt, graphics):
    if not isinstance(receipt, dict) or receipt.get("ok") is not True:
        raise RemoteError("Invalid prebuilt cache receipt")
    if receipt.get("mode") == "existing":
        return False
    if receipt.get("mode") not in ("seed", "cached"):
        raise RemoteError("Unconfirmed prebuilt cache")
    settings = validate_qa_graphics({{}} if graphics is None else graphics)
    if settings.get("renderer_label") != "Mali-G78":
        raise RemoteError("Prebuilt devices require the default reported renderer (Mali-G78)")
    return True
'''.encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def replace_once(raw, old, new):
    if raw.count(old) != 1:
        raise RuntimeError('unexpected_panel_call_site')
    return raw.replace(old, new)


def patch_capacity(jobs):
    """Keep Fleet's resource recommendation separate from the panel's ID limit."""
    jobs = replace_once(jobs, b'def _device_capacity(self, ssh, requested, log):',
                        b'def _device_capacity(self, ssh, requested, log, *, install=False):')
    jobs = replace_once(jobs, b'self._device_capacity(ssh, required_devices, log)',
                        b'self._device_capacity(ssh, required_devices, log, install=True)')
    jobs = replace_once(jobs, b'or not 0 <= recommended <= 100):', b'or recommended < 0):')
    return replace_once(jobs, b'        count = recommended if requested == "auto" else requested\n',
                        b'        minimum = 0 if install else 1\n'
                        b'        if requested != "auto" and (type(requested) is not int or not minimum <= requested <= 100):\n'
                        b'            raise RemoteError(f"Device count must be auto or an integer from {minimum} to 100")\n'
                        b'        count = min(recommended, 100) if requested == "auto" else requested\n')


def render(base, client, *, legacy=False, pre_capacity=False):
    """Return (client filename, new jobs bytes) without importing either input."""
    if sha(base) in HAL_VERSIONS:
        base = HAL_BLOCK.sub(b'', base, count=1)
    if sha(base) != DS_ONLY:
        raise RuntimeError('unsupported_panel_jobs')
    name = 'panel_prebuilt_' + sha(client)
    compile(client, name, 'exec')
    functions = {n.name for n in ast.parse(client).body if isinstance(n, ast.FunctionDef)}
    for required in ('prepare', 'prepare_tools'):
        if required not in functions:
            raise RuntimeError('missing_' + required)

    module = name.encode('ascii')
    install = b'\n        command = INSTALL_COMMAND'
    tools = (b'\n        if not host.get("devices") and not host.get("installed"):\n'
             b'            from ' + module + b' import prepare_tools\n'
             b'            prepare_tools(ssh, log)')
    jobs = replace_once(base, install, tools + install)

    # Installation may call _create_devices in the same job. Scope the
    # deduplication to that call, never to the host, SSH connection or process.
    sig = b'qa_graphics=None):\n'
    nested = b'parameters.get("proxy_default"), parameters.get("qa_graphics"))\n'
    if legacy:  # Only for recognizing and restoring a previous deployment.
        jobs = replace_once(jobs, sig, b'qa_graphics=None, *, from_install=False):\n')
        jobs = replace_once(jobs, nested, nested[:-2] + b', from_install=(action == "install"))\n')
    else:
        jobs = replace_once(jobs, sig, b'qa_graphics=None, *, prebuilt=None):\n')
        jobs = replace_once(jobs, nested, nested[:-2] + b', prebuilt=prebuilt if action == "install" else None)\n')
        source = b'["-c", PANEL_DEVICE_CREATE, INSTALL_VERSION,'
        jobs = replace_once(jobs, source, b'["-c", create_source, INSTALL_VERSION,')
        jobs += HELPERS
    for level in (16, 8):
        indent = b' ' * level
        site = b'\n' + indent + GRAPHICS
        guard = (b'not from_install and ' if legacy else b'prebuilt is None and ') if level == 8 else b''
        hook = indent + b'prebuilt = False\n' if level == 16 and not legacy else b''
        hook += (indent + b'if ' + guard + b'not host.get("devices"):\n'
                 + indent + b'    from ' + module + b' import prepare as prepare_prebuilt\n')
        if legacy:
            hook += indent + b'    prepare_prebuilt(ssh, log)\n'
        else:
            profile = b'parameters.get("qa_graphics")' if level == 16 else b'qa_graphics'
            hook += indent + b'    prebuilt = _managed_cache(prepare_prebuilt(ssh, log), ' + profile + b')\n'
            if level == 8:
                hook += (indent + b'create_source = (_prebuilt_create_source(PANEL_DEVICE_CREATE) '
                         b'if prebuilt else PANEL_DEVICE_CREATE)\n')
        jobs = replace_once(jobs, site, site + hook)
    if not legacy and 'ensure_graphics_host' in functions:
        previous = (b'from panel_ds_80517ca8a27fe69e18d9e504b5209c713d4522d12037512a8547ce2fcccf5050'
                    b' import ensure_graphics_host')
        jobs = replace_once(jobs, previous, b'from ' + module + b' import ensure_graphics_host')
    if not legacy and not pre_capacity:
        jobs = patch_capacity(jobs)
    compile(jobs, 'jobs.py', 'exec')
    return name + '.py', jobs


def stage(source, panel, output):
    original = source.read_bytes()
    client = panel.read_bytes()
    name, updated = render(original, client)
    output.mkdir(mode=0o700)
    for filename, raw in ((name, client), ('jobs.py', updated)):
        with (output / filename).open('xb') as f:
            f.write(raw)
    return dict(previous=sha(original), jobs=sha(updated), client=name, sha256=sha(client))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for arg in ('jobs', 'panel', 'output'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    print(json.dumps(stage(args.jobs, args.panel, args.output), sort_keys=True))
