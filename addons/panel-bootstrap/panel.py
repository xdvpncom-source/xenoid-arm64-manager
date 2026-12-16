"""Creation hook. The installer injects an immutable host program and its digest."""
import hashlib
import json
import re
import zlib
import base64

DESCRIPTOR = 'c4c40ddf340b310bf3937296e1a3639cc5594dfcc16ee42545275351a5c8c4f4'


def ensure_graphics_host(host_id, ssh, log, *, descriptor_sha256, error=RuntimeError):
    if descriptor_sha256 != DESCRIPTOR or type(host_id) is not int or host_id <= 0:
        raise error('unknown_panel_bootstrap')
    if CANARY is not None and host_id != CANARY:
        from graphics_host_bootstrap_v2 import ensure_graphics_host as original
        return original(ssh, log, descriptor_sha256=descriptor_sha256, error=error)
    raw = zlib.decompress(base64.b64decode(BODY, validate=True))
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise error('ds_bootstrap_changed')
    log.check()
    log.write('Checking the Mesa YUV default and its CPU Vulkan DS parent before creation.\n', force=True)
    job = ssh.root(['/usr/bin/python3', '-I', '-B', '-'], stdin=raw, timeout=2100, capture=65536)
    try:
        result = json.loads(job.stdout)
        if not isinstance(result, dict):
            raise ValueError()
    except (ValueError, TypeError):
        raise error('ds_bootstrap_unreadable') from None
    if job.code or result.get('ok') is not True:
        reason = result.get('error')
        code = reason if isinstance(reason, str) and re.fullmatch('[a-zA-Z0-9_-]{1,100}', reason) else 'failed'
        raise error('ds_bootstrap_' + code)
    if any(result.get(key) != value for key, value in EXPECTED.items()):
        raise error('ds_bootstrap_readback_failed')
    log.write('Verified 128 source files, Mesa YUV, the boot timer and the model RAM report.\n',
              force=True)
    return result
