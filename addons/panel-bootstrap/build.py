"""Build the panel package in a new directory from this checkout, without network access."""
import argparse
import base64
import hashlib
from pathlib import Path
import runpy
import zlib

HERE = Path(__file__).resolve().parent
HOST = runpy.run_path(str(HERE / 'host.py'))


def pack():
    assets = {}
    for name, pin in HOST['PINS'].items():
        path = HERE.parent / ('rootfs-graphics/mesa-yuv/defaults/entry.sh' if name == 'entry.sh' else name)
        data = path.read_bytes()
        if path.is_symlink() or hashlib.sha256(data).hexdigest() != pin:
            raise RuntimeError('unverified_input')
        assets[name] = base64.b64encode(data).decode('ascii')
    expected = dict(patchId=HOST['YUV'], native=HOST['NATIVE'], sdk=HOST['SDK'], nativeCount=128,
                    boot=HOST['PINS']['boot-health/boot_health.py'],
                    ram=HOST['PINS']['model-ram/xenoid-model-ram'])
    host = (HERE / 'host.py').read_bytes() + f'\nsys.exit(main({assets!r}, False))\n'.encode()
    compile(host, 'host.py', 'exec')
    payload = base64.b64encode(zlib.compress(host, level=9))
    pin = hashlib.sha256(host).hexdigest()
    result = (HERE / 'panel.py').read_bytes() + (
        f'\nBODY = {payload!r}\nDIGEST = {pin!r}\nEXPECTED = {expected!r}\n').encode()
    compile(result, 'panel.py', 'exec')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    out = parser.parse_args().output
    package = pack()
    out.mkdir(mode=0o700)
    for name, raw in [('panel.py', package), ('install.py', (HERE / 'install.py').read_bytes())]:
        with (out / name).open('xb') as f:
            f.write(raw)
        print(hashlib.sha256(raw).hexdigest(), name)
