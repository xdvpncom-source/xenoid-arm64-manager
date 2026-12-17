"""Create the controller module, host transition and compatible reader offline."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import runpy
import zlib

ROOT = Path(__file__).resolve().parent
HOST = ROOT.parent / 'panel-bootstrap' / 'host.py'
HOST_PIN = 'da2bdea79baacb0df68ada09e3824738b493b4281009268c06479d9cdd7519b1'


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def payload(raw):
    return sha(raw), base64.b64encode(zlib.compress(raw, 9))


def build_status(release):
    host = HOST.read_bytes()
    if sha(host) != HOST_PIN:
        raise ValueError('unsupported_host_bootstrap')
    cfg = runpy.run_path(str(HOST))
    pins = cfg['PINS'].copy()
    assets = {}
    for key, pin in pins.items():
        name = 'rootfs-graphics/mesa-yuv/defaults/entry.sh' if key == 'entry.sh' else key
        raw = (ROOT.parent / name).read_bytes()
        if sha(raw) != pin:
            raise ValueError('bootstrap_input_changed')
        if key == 'entry.sh':
            make = runpy.run_path(str(ROOT / 'status/build_status.py'))['build_status']
            raw = make(raw, release['native'], release['sdk'])
            pins[key] = sha(raw)
        assets[key] = base64.b64encode(raw).decode('ascii')
    values = dict(NATIVE=release['native'], SDK=release['sdk'], PINS=pins)
    status = host + b'\n' + ''.join(f'{key} = {value!r}\n' for key, value in values.items()).encode()
    status += f'sys.exit(main({assets!r}, True))\n'.encode()
    compile(status, 'status.py', 'exec')
    expected = dict(patchId=cfg['YUV'], native=release['native'], nativeCount=128, sdk=release['sdk'],
                    boot=pins['boot-health/boot_health.py'], ram=pins['model-ram/xenoid-model-ram'])
    return status, expected


def build(out):
    out.mkdir(mode=0o700)
    candidate = runpy.run_path(str(ROOT / 'concurrency/build_engine.py'))['build']()
    target = out / 'xenoid-proxy-engine.py'
    target.write_bytes(candidate)
    native = runpy.run_path(str(ROOT / 'native/build.py'))
    native['build'](ROOT.parents[1], target, out)
    report = (out / 'candidate.json').read_bytes()
    if report != (ROOT / 'native/candidate.json').read_bytes():
        raise ValueError('unapproved_source_pair')
    release = json.loads(report)
    reader = (out / 'reader.py').read_bytes()
    if sha(reader) != release['readerSha256']:
        raise ValueError('reader_pin')
    status, expected = build_status(release)
    assets = dict(status=payload(status), transition=payload((out / 'engine_update.py').read_bytes()))
    data = (ROOT / 'panel.py').read_bytes()
    for key, val in dict(EXPECTED=expected, PAYLOADS=assets, RELEASE=release, READER_SIZE=len(reader.decode())).items():
        data += f'\n{key} = {val!r}\n'.encode()
    compile(data, 'panel.py', 'exec')
    (out / 'panel.py').write_bytes(data)
    (out / 'deploy.py').write_bytes((ROOT / 'deploy.py').read_bytes())
    print(json.dumps({p.name:sha(p.read_bytes()) for p in sorted(out.iterdir())}, sort_keys=True))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
