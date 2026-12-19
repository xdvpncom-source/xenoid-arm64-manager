"""Route enabled APK recovery through the existing native installer."""
import hashlib

PREVIOUS_ROUTER = 'panel_apk_install_mode_8770ba6b0bf9a730d028180e362104663eb630aee95d8efe1685a3b44cea8e7e'
RECOVERY_MODULE = 'panel_apk_recovery_9c949cb5840449541ba37eefc668b22ffdd6b0bddef5479c1bf752f5ce732c82'
PINNED = {'jobs.py': '7dc7942649e863052fc9a27e754a63372539fe8e01472b9bb118a8c2fc8308c7'}
DEPENDENCIES = {
    PREVIOUS_ROUTER + '.py': '8770ba6b0bf9a730d028180e362104663eb630aee95d8efe1685a3b44cea8e7e',
    RECOVERY_MODULE + '.py': '9c949cb5840449541ba37eefc668b22ffdd6b0bddef5479c1bf752f5ce732c82',
    'apk_replacement.py': 'fb94052e9fa8c91db761e44b30de6f9152a5ddf4c88fd241fa4d9ee1eb70d7bd',
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def once(raw, before, after):
    before, after = before.encode(), after.encode()
    if raw.count(before) != 1:
        raise RuntimeError('unsupported_source_anchor')
    return raw.replace(before, after)


def render(bases, controller_source, probe_source, routing_source):
    if set(bases) != set(PINNED) or any(sha(bases[k]) != pin for k, pin in PINNED.items()):
        raise RuntimeError('unsupported_panel_sources')
    compile(probe_source, 'probe.py', 'exec')
    native = once(controller_source, '__APK_RECOVERY_MODULE__', RECOVERY_MODULE)
    native += b'\nPROBE_SOURCE = ' + repr(probe_source.decode()).encode() + b'\n'
    native_name = 'panel_apk_native_recovery_' + sha(native)
    route = once(routing_source, '__APK_RECOVERY_MODULE__', native_name)
    route_name = 'panel_apk_install_mode_' + sha(route)
    job = once(bases['jobs.py'],
               f'from {PREVIOUS_ROUTER} import install as install_apk_with_readback',
               f'from {route_name} import install as install_apk_with_readback')
    outputs = {'jobs.py': job, native_name + '.py': native, route_name + '.py': route}
    for path, code in outputs.items():
        compile(code, path, 'exec')
    return outputs
