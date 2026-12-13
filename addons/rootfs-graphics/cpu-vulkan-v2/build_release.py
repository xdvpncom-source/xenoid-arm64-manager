"""Assemble the small offline v2 installer from verified release inputs."""
import argparse
import io
import os
from pathlib import Path
import tarfile
import types

HERE = Path(__file__).resolve().parent
installer = types.ModuleType('_cpu_vulkan')
installer.__file__ = str(HERE / 'install.py')
program = Path(installer.__file__).read_bytes()
exec(compile(program, installer.__file__, 'exec'), installer.__dict__)
need, sha = installer.need, installer.sha
PARENT_TOOLS = 'd5f0155bec27396f23082e6bce393d385a892152661ddbe6ab40440b1be1d4e4'


def build(archive, delta, out):
    tools = archive.read_bytes()
    need(sha(tools) == PARENT_TOOLS, 'archive_hash')
    files = {'cpu-pair.py': (HERE.parent / 'cpu-pair/install.py').read_bytes(),
             'lvp-v1-layout.bsdiff': delta.read_bytes()}
    with tarfile.open(fileobj=io.BytesIO(tools)) as parent:
        for name in ('fresh-default.py', 'preservation.py'):
            files[name] = parent.extractfile('v3/' + name).read()
    need({k: sha(v) for k, v in files.items()} == installer.PINS, 'release_hash')
    files['install.py'] = program
    files['SHA256SUMS'] = ''.join(sha(files[k]) + '  ' + k + '\n' for k in sorted(files)).encode()
    out.mkdir(mode=0o700)
    for name, data in files.items():
        with (out / name).open('xb') as stream:
            os.fchmod(stream.fileno(), 0o700 if name == 'install.py' else 0o600)
            stream.write(data)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tools', type=Path, required=True)
    parser.add_argument('--delta', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    build(args.tools, args.delta, args.out)
