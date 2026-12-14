"""Reproduce the DS host integration exclusively from pinned local inputs."""
import argparse
import base64
import hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD_ENTRY = '8005f04f4e2058ce54485546cce4681106f8cb86af1f5d0d176b28e495d14762'
OLD_ROOT = '888544ca8012ebf9927028f7a76f79fd94f8bab2940e6fddd7ea863229649483'
DELTA = '4334d5f88a629dca96249975684b33ad11e4cc29fc6c15fb5ba9d414d35ce210'
ARCHIVE_PIN = '0e2e61136403d0c13c32b80a7d59c17f050dad11a927a8a0405e71d925b3f20d'
SOURCE = {
    'MESA-NOTICE.md': 'f06aba4eeb324597c67df4756daf46a3c50d36203bc331c8d7d794da0ebd4b7d',
    'driver.json': '586d5a3d84fad4d749e9b588b8fefde53b4d84683b955b6860903d3f238c3e90',
    'patches/0007-lavapipe-host-depth-stencil.patch': 'c627126ac520f7b14c3731e2b74afe4d147c7bda887fdce3a6e3d780fdfc3fb7',
    'patches/0008-lavapipe-host-image-to-image-ds.patch': '16081d2090129f87f73b8203ba3328d95d76fa192a8ccf3129b21f122d39f7fd',
    'patches/0009-lavapipe-queue-image-ds.patch': '9628c6a6e53f74ea7f89486a8c0158d7cd6bde5d743fab3b14c8a2b181846851',
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(ok, code):
    if not ok:
        raise ValueError(code)


def unpack(rendered):
    start = b"base64 --decode > v2-ds.bsdiff <<'XENOID_DELTA'\n"
    require(rendered.count(start) == 1, 'delta_missing')
    data = rendered.split(start, 1)[1].split(b'\nXENOID_DELTA\n', 1)[0].replace(b'\n', b'')
    patch = base64.b64decode(data, validate=True)
    require(sha(patch) == DELTA, 'pinned_delta_required')
    return patch


def build(previous, entry, patch):
    require(sha(previous) == OLD_ROOT and sha(entry) == OLD_ENTRY, 'pinned_v2_entry_required')
    require(sha(patch) == DELTA, 'pinned_delta_required')
    for name, pin in SOURCE.items():
        require(sha((HERE / name).read_bytes()) == pin, 'ds_source_pin')
    prior, end = entry.decode().split("sha256sum --check --status <<'XENOID_SUMS'\n")
    sums, tail = end.split('\nXENOID_SUMS\n')
    prior, payload = prior.split('cat > cpu-pair-release.json', 1)
    prior = prior.replace('cpu-vulkan-v2/public_release.py', 'cpu-vulkan-ds/build.py')
    prior = prior.replace('CPU Vulkan v2 host default', 'CPU Vulkan DS host default')
    prior = prior.replace('  --include-stopped-inheritors Include committed, stopped, unrecorded selections.',
            '''  --status-ds-default         Check the DS transition and current ownership.
  --stage-ds-default          Stage the DS driver with no pointer switch.
  --select-ds-default         Select a previously staged DS driver.
  --recover-ds-default        Resume a recorded DS transition.
  --rollback-ds-default       Return to v2 and verify its original installer.
  --include-stopped-inheritors  Opt in to verified stopped leases without a graphics record.
  Pair the opt-in with an explicit default operation or --install-only.
  Stopped devices stay stopped and follow a selected or restored host default.
  Older default operations apply only after DS handback.''')
    prior += '# DS source and licenses: xenoid-cpu-pair-ds-sources.tar.xz  ' + ARCHIVE_PIN + '\n'
    prior += 'cat > cpu-pair-release.json' + payload
    files = {'v2-ds.bsdiff': patch, 'ds.py': (HERE / 'ds.py').read_bytes(),
             'compose.py': (HERE / 'compose.py').read_bytes(),
             'MESA-NOTICE.md': (HERE / 'MESA-NOTICE.md').read_bytes()}
    for name, raw in files.items():
        sums += '\n' + sha(raw) + '  ' + name
        if name.endswith('.bsdiff'):
            prior += "base64 --decode > " + name + " <<'XENOID_DELTA'\n"
            prior += base64.encodebytes(raw).decode() + 'XENOID_DELTA\n'
        else:
            require(raw.endswith(b'\n') and b'XENOID_FILE' not in raw.splitlines(), 'heredoc')
            prior += "cat > " + name + " <<'XENOID_FILE'\n" + raw.decode() + 'XENOID_FILE\n'
    rendered = (prior + "sha256sum --check --status <<'XENOID_SUMS'\n" + sums +
                '\nXENOID_SUMS\n' + tail.replace('$stage/public.py', '$stage/compose.py')).encode()
    require(len(rendered) <= 524288, 'entry_size')
    head, body = previous.decode().split('# Complete source128 before')
    dispatch, base = body.split('\n\nrelease=v0.1.54')
    dispatch = dispatch.replace('CPU Vulkan v2 for new devices', 'CPU Vulkan DS for new devices')
    dispatch = dispatch.replace('Optional with explicit pointer operations: --include-stopped-inheritors.',
                 'Vulkan DS: --status-ds-default, --stage-ds-default, --select-ds-default, --recover-ds-default, --rollback-ds-default.\n'
                 'Use --include-stopped-inheritors only with an explicit default operation or --install-only.\n'
                 'Eligible stopped leases follow the selected or restored default without starting.')
    dispatch = dispatch.replace('cpu-vulkan-v2', 'cpu-vulkan-ds').replace(OLD_ENTRY, sha(rendered))
    root = (head + '# Complete source128 before' + dispatch + '\n\nrelease=v0.1.54' + base).encode()
    return root, rendered


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous', type=Path, required=True)
    parser.add_argument('--entry', type=Path, required=True)
    parser.add_argument('--delta', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    a = parser.parse_args()
    root, rendered = build(a.previous.read_bytes(), a.entry.read_bytes(), a.delta.read_bytes())
    # No in-place updates. Publication is a separate, qualified step.
    a.output.mkdir(mode=0o700)
    for name, raw in (('install.sh', root), ('xenoid-cpu-vulkan-ds-install.sh', rendered)):
        (a.output / name).write_bytes(raw)
