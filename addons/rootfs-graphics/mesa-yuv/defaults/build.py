"""Build the single-file installer offline from the exact published DS entry."""
import base64
import hashlib
from pathlib import Path
import sys
import textwrap

HERE = Path(__file__).resolve().parent
PKG = HERE.parent / 'pkg'
DS = HERE.parents[1] / 'cpu-vulkan-ds/entry.sh'
NOBLE = HERE.parents[2] / 'panel-bootstrap/noble.py'
PARENT = 'bc43a1fbe6142c2997f0a1c766a7215bd6332b5e6a080f209c9ba1c7fa95e916'
ENTRIES = {
    'handoff.py': HERE / 'handoff.py',
    'compose_yuv.py': HERE / 'compose_yuv.py',
    'noble.py': NOBLE,
    'prebuilt.py': PKG / 'prebuilt.py',
    'candidate.json': PKG / 'candidate.json',
    **{'deltas/' + name + '.bsdiff': PKG / 'deltas' / (name + '.bsdiff')
       for name in ('libEGL_mesa.so', 'libgallium_dri.so', 'vulkan.lvp.so')}
}


def build():
    source = DS.read_bytes()
    if hashlib.sha256(source).hexdigest() != PARENT:
        raise ValueError('incorrect_ds_installer')
    anchor = "sha256sum --check --status <<'XENOID_SUMS'\n"
    body, tail = source.decode().split(anchor)
    body = body.replace('cpu-vulkan-ds/build.py', 'mesa-yuv/defaults/build.py')
    body = body.replace('and CPU Vulkan DS host default', 'and prebuilt Mesa YUV host default')
    body = body.replace('  --status-ds-default', '''  --status-yuv-default        Verify the current DS or YUV selection.
  --stage-yuv-default         Prepare YUV libraries from the pinned DS payload.
  --select-yuv-default        Select the staged YUV payload for future instances.
  --recover-yuv-default       Resume an interrupted YUV transition.
  --rollback-yuv-default      Hand back ownership to DS.
  Restore the DS selection before using any earlier generation's operations.
  --status-ds-default''')
    body += 'mkdir -m 700 deltas\n'
    pins = []
    for name, path in ENTRIES.items():
        raw = path.read_bytes()
        if path.is_symlink() or not raw:
            raise ValueError('unsafe_entry')
        if name.endswith('.py'):
            compile(raw, name, 'exec')
        pins.append(hashlib.sha256(raw).hexdigest() + '  ' + name + '\n')
        encoded = '\n'.join(textwrap.wrap(base64.b64encode(raw).decode(), 76))
        body += f"base64 -d > {name} <<'YUV_BASE64'\n{encoded}\nYUV_BASE64\n"
    tail = tail.replace('"$stage/compose.py"', '"$stage/compose_yuv.py"')
    return (body + anchor + ''.join(pins) + tail).encode()


if __name__ == '__main__':
    result = build()
    with Path(sys.argv[1]).open('xb') as f:
        f.write(result)
    print(hashlib.sha256(result).hexdigest())
