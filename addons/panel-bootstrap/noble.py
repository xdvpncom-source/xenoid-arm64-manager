"""Initial graphics setup on Ubuntu 24.04 with systemd 255.

Adapt only the temporary installer. Keep all release, transaction, service
and payload checks. Timers have triggers, not service process identifiers.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import types
import textwrap

ENTRY = 'bc43a1fbe6142c2997f0a1c766a7215bd6332b5e6a080f209c9ba1c7fa95e916'
COMPOSE = '3018c85f2d900d9a0e198974e250c6f3cc1c942d185691b90111979699faa994'
V3 = 'ada5991798fdcf76a0090c46cc2bf9a7c5ea5e47460130421d142097760c57ff'
V4 = '2417ac144d0121930eb75c2f3a4530587bdfab3dde16cc1bd4d760d620ec69bf'

# Check the complete enablement inventory on an empty glob. systemctl 255
# exits 1 with [] when there is no installed template on a brand new host.
ENABLEMENT = """
    def sdk_enablement():
        command = ['systemctl', 'list-unit-files', '--all', '--no-pager', '--output=json']
        P.END = P.time.monotonic() + 60
        raw = P.command(command, maximum=1048576)
        rows = json.loads(raw)
        need(type(rows) is list and rows and all(type(r) is dict and
             type(r.get('unit_file')) is str for r in rows), 'unit_inventory')
        matching = [r for r in rows if r['unit_file'].startswith('xenoid-panel-script@')
                    and r['unit_file'].endswith('.service')]
        need(len(matching) <= 129, 'sdk_enablement_scope')
        return sorted(matching, key=lambda row: row['unit_file'])
    P.sdk_enablement = sdk_enablement
"""

TIMERS = """
        timers = set(self.O.TIMERS)
        need(timers == {'xenoid-qa-graphics.timer','xenoid-qa-resources.timer'}, 'timer_inventory')
        def verify_timers():
            for timer in sorted(timers):
                service = timer[:-6] + '.service'
                need(service in self.O.SERVICES, 'trigger_service')
                raw = subprocess.run(['/usr/bin/systemctl', 'show', timer,
                    '--property=Id,ActiveState,SubState,LoadState,Triggers,Job,ControlPID,MainPID'],
                    check=True, capture_output=True, timeout=15, text=True)
                lines = raw.stdout.strip().splitlines()
                props = dict(x.split('=', 1) for x in lines)
                need(not raw.stderr and len(lines) == len(props) and props == dict(
                    Id=timer, ActiveState='inactive', SubState='dead', LoadState='loaded',
                    Triggers=service, Job=''), 'timer_not_stopped')
        verify_timers()
        self.P.closed_units(sorted(set(self.O.SERVICES) |
                                  {name for name in units if self.O.WORKER.fullmatch(name)}))
        verify_timers()
"""


def checked(path, pin):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise RuntimeError('installer_digest')
    return raw.decode()


def once(text, old, new):
    if text.count(old) != 1:
        raise RuntimeError('installer_layout')
    return text.replace(old, new)


def adapt(v3, v4):
    old = """        self.P.closed_units(sorted(set(self.O.TIMERS + self.O.SERVICES) |
                                  {name for name in units if self.O.WORKER.fullmatch(name)}))"""
    v3 = once(v3, old, TIMERS)
    anchor = '    archives = checked_assets(m, args.asset_root)'
    v3 = once(v3, anchor, ENABLEMENT + anchor)
    compile(v3, 'noble-v3.py', 'exec')
    v4 = once(v4, 'legacy = HERE / "v3/install.py"',
        'load(HERE / "v3/install.py", LEGACY_PROGRAM)\n    legacy = HERE / "v3/noble-v3.py"')
    pin = hashlib.sha256(v3.encode()).hexdigest()
    v4 = once(v4, 'prior = load(legacy, LEGACY_PROGRAM)', f'prior = load(legacy, "{pin}")')
    return v3, v4


def prepare(root, original):
    official, reader, spec = original(root)
    if official.LEGACY_PROGRAM != V3:
        raise RuntimeError('unsupported_parent')
    tools = root / 'tools'
    v3, v4 = adapt(checked(tools/'v3/install.py', V3), checked(tools/'install.py', V4))
    with (tools/'v3/noble-v3.py').open('xb') as f:
        f.write(v3.encode())
    module = types.ModuleType('noble_normal')
    module.__file__ = str(tools/'noble-normal.py')
    exec(compile(v4, module.__file__, 'exec'), vars(module))
    return module, reader, spec


def install(path, mode):
    raw = checked(path, ENTRY)
    original = 'python3 -I -B "$stage/compose.py" "$@"'
    command = 'python3 -I -B "$1" --compose "$stage/compose.py" "$2"'
    if not raw.rstrip().endswith(original):
        raise RuntimeError('entry_tail')
    raw = once(raw, original, command)
    return subprocess.run(['/bin/bash', '-s', '--', str(Path(__file__).resolve()), mode],
                          input=raw.encode(), check=False).returncode


def adapt_status(provider):
    exec(textwrap.dedent(ENABLEMENT), {'P': provider, 'json': json, 'need': provider.need})


def compose(path, mode):
    raw = checked(path, COMPOSE)
    raw = once(raw, 'v4, original, spec = cpu.prepare(root)',
               'v4, original, spec = noble_prepare(root, cpu.prepare)')
    line = '    cpu, f, provider, delta = vk.inputs(folder)'
    raw = once(raw, line, line + '\n    noble_status(provider)')
    ns = dict(__file__=str(path), __name__='verified_compose',
              noble_prepare=prepare, noble_status=adapt_status)
    exec(compile(raw, str(path), 'exec'), ns)
    try:
        result = ns['run'](path.parent, [mode])
    except Exception as exc:
        result = ns['error_result'](exc)
    print(json.dumps(result, sort_keys=True))
    return int(not result['ok'])


if __name__ == '__main__':
    if sys.argv[-1] not in ('--install-only', '--status-ds-default'):
        sys.exit(2)
    if len(sys.argv) == 4 and sys.argv[1] == '--compose':
        sys.exit(compose(Path(sys.argv[2]), sys.argv[3]))
    if len(sys.argv) != 3:
        sys.exit(2)
    sys.exit(install(Path(sys.argv[1]), sys.argv[2]))
