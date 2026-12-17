"""Panel hook for the engine-only successor. The builder appends public payloads."""
import base64
import hashlib
import importlib
import json
from pathlib import Path
import re
import zlib

PREBUILT = '09cad85eaa34199e28d3e8ae0486c239b49a45d42bf230d7b857ba3da8c1ef2c'
DESCRIPTOR = 'c4c40ddf340b310bf3937296e1a3639cc5594dfcc16ee42545275351a5c8c4f4'
POINTER = '/opt/xenoid-fleet/panel-scripts/.graphics-addon-overlay.json'
QUERY = """import json, os, stat, sys
p=sys.argv[1]
if not os.path.lexists(p):
    print(json.dumps({'native': None}))
else:
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
        st=os.fstat(f.fileno())
        if not (stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                stat.S_IMODE(st.st_mode)==0o600 and st.st_size<=4096):
            raise RuntimeError('invalid_pointer')
        v=json.load(f)
    if v.get('schema')!='dev.xenoid.manager-graphics-overlay/v1':
        raise RuntimeError('invalid_pointer')
    print(json.dumps({'native':v['nativeManifestSha256']}))
"""


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def legacy():
    module = importlib.import_module('panel_prebuilt_' + PREBUILT)
    require(sha(Path(module.__file__).read_bytes()) == PREBUILT, 'capacity_client_pin')
    return module


def reader_digest():
    from device_scripts import INSTALL
    head = '"""Registryv3:'
    require(INSTALL.count(head) == 1, 'capacity_reader_unknown')
    start = INSTALL.index(head)
    actual = sha(INSTALL[start:start + READER_SIZE].encode())
    require(actual == RELEASE['readerSha256'], 'capacity_reader_digest')
    return actual


def payload(name):
    pin, data = PAYLOADS[name]
    raw = zlib.decompress(base64.b64decode(data, validate=True))
    require(sha(raw) == pin, 'capacity_payload_changed')
    return raw


def run(ssh, source, args=(), timeout=2100):
    result = ssh.root(['/usr/bin/python3', '-IB', '-', *args], stdin=source,
                      timeout=timeout, capture=65536)
    try:
        data = json.loads(result.stdout)
        if not isinstance(data, dict):
            raise ValueError()
    except (ValueError, TypeError):
        raise RuntimeError('capacity_invalid_result') from None
    if result.code or data.get('ok', True) is not True:
        reason = data.get('error')
        safe = reason if isinstance(reason, str) and re.fullmatch('[a-zA-Z0-9_-]{1,100}', reason) else 'failed'
        raise RuntimeError('capacity_' + safe)
    return data


def updated(ssh):
    pin = run(ssh, QUERY.encode(), [POINTER], 30)['native']
    require(pin is None or isinstance(pin, str) and re.fullmatch('[0-9a-f]{64}', pin),
            'capacity_bad_pointer')
    return pin == RELEASE['native']


def verify_updated(ssh, log):
    log.check()
    result = run(ssh, payload('status'))
    require(result.get('ok') is True and all(result.get(k) == v for k, v in EXPECTED.items()),
            'capacity_source_readback')
    legacy().check_qa_timer(ssh, log)
    log.write('Verified the concurrent proxy engine, 128 sources, Mesa YUV and boot helpers.\n', force=True)
    return result


def ensure_graphics_host(host_id, ssh, log, **kwargs):
    require(type(host_id) is int and host_id > 0 and kwargs['descriptor_sha256'] == DESCRIPTOR,
            'capacity_bootstrap_unknown')
    reader_digest()
    if not updated(ssh):
        return legacy().ensure_graphics_host(host_id, ssh, log, **kwargs)
    return verify_updated(ssh, log)


def prepare(ssh, log, *, trial=False, audit=False):
    """Ordinary creation can switch source only on an empty, prebuilt host."""
    reader = reader_digest()
    receipt = legacy().prepare(ssh, log, trial=trial, audit=audit)
    if not trial and not audit and receipt.get('mode') in ('seed', 'cached'):
        require(receipt.get('ok') is True and receipt.get('compiled') == 0
                and receipt.get('targets') == 26 and receipt.get('files') == 35,
                'capacity_cache_not_ready')
        if not updated(ssh):
            log.check()
            log.write('Installing verified proxy control on the empty host.\n', force=True)
            result = run(ssh, payload('transition'),
                         ['install', '--reader-sha256', reader, '--require-empty'])
            require(result.get('ok') is True and result.get('engineActive') is True,
                    'capacity_transition_unconfirmed')
        verify_updated(ssh, log)
    return receipt


def auto_capacity(ssh, report):
    recommended = report['recommended_count']
    if recommended <= 100 or not updated(ssh):
        return min(recommended, 100)
    cpu = report['max_by_cpu']
    memory = report['max_by_memory']
    swap = report['host']['swap_total_bytes']
    budget = report['per_device']['swap_limit_bytes']
    require(all(type(v) is int and v >= 0 for v in (recommended, cpu, memory, swap, budget))
            and report['swap_capacity_ok'] is True, 'capacity_unverified')
    return min(recommended, cpu, memory, swap // budget if budget else recommended, 124)
