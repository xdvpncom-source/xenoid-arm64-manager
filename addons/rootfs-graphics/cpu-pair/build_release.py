"""Build explicit release assets in a new directory. No network, publication or runtime operations."""
import argparse
import json
from pathlib import Path
import re
import types

HERE = Path(__file__).resolve().parent
PROGRAM = HERE / 'install.py'
cpu = types.ModuleType('_cpu_installer')
cpu.__file__ = str(PROGRAM)
exec(compile(PROGRAM.read_bytes(), str(PROGRAM), 'exec'), cpu.__dict__)
sha, need = cpu.sha, cpu.need
ENTRY = '25b20924f9c2c317fba5196a3dd111c2ed44a59c9e67f13de75034d8ea80d7e8'
SOURCES = '9f976ca0f21f2f147a965bab78d2fe704a199f212a5e77676c5fd4cb7e49cd78'
PAIR_FILE = 'xenoid-cpu-libraries.tar.xz'
SOURCE_FILE = 'xenoid-cpu-pair-sources.tar.xz'


def qualified(canary, fleet, tests):
    if not any((canary, fleet, tests)):
        return None
    need(all((canary, fleet, tests)), 'partial_qualification')
    raw = canary.read_bytes()
    need(sha(raw) == '4557496723b45aa074d292eeae6f88ad114e19cebe2fa2595ec76d9251e2e592', 'canary_pin')
    checks = json.loads(raw)['result']
    need(all(checks[k] is True for k in ('passed', 'allCandidateChecks', 'allRollbackChecks',
         'backupChecked', 'candidateStable', 'candidateTouchAndData', 'finished', 'installedVerified',
         'oldReceiptAndInode', 'originalStable', 'originalTouchAndData', 'preflight',
         'rebooted', 'restored')), 'canary')
    native = {'ahb-image', 'astc-sampling', 'etc2-mip', 'etc2-sampling', 'gles',
              'msaa8', 'stage-readback', 'sync-fd', 'vulkan'}
    need(set(checks['candidate']) == native | {'public-astc', 'public-shared', 'public-subpass'}
         and set(checks['rollback']) == native and checks['install']['libraryWrites'] == 2
         and checks['undo']['originalInodeRestored'] is True, 'test_scope')
    for section in ('candidate', 'rollback'):
        need(all(t['ok'] is True and t['exit'] == 0 and
                 (t['es32'] is True if name == 'gles' else t['status'] == 'PASS')
                 for name, t in checks[section].items()), 'runtime_checks')
    rollout = fleet.read_bytes()
    d = json.loads(rollout)
    need(d['patchId'] == cpu.CURRENT and type(d['total']) is int and d['total'] > 0
         and type(d['verified']) is int and d['verified'] == d['total'] and d['failed'] == 0
         and d['allProtected'] is True and d['allBackupsVerified'] is True
         and re.fullmatch('[a-f0-9]{64}', d['sourceReportSha256']), 'rollout_incomplete')
    log = tests.read_bytes()
    need(b'test_fresh_rerun_rollback_and_reapply' in log
         and b'test_protected_receipt_survives_and_new_receipt_survives_undo' in log
         and b'test_interrupt_resume_both_sides_of_swap' in log
         and log.rstrip().endswith(b'\nOK') and b'FAILED' not in log, 'offline_tests')
    return {'canary': sha(raw), 'fleet': sha(rollout), 'localInstaller': sha(log),
            'fleetReport': d['sourceReportSha256']}


def entrypoint(original, entry):
    need(sha(original) == ENTRY, 'original_v4_entry')
    cut = b'# Complete source128 before'
    end = b'\n\nrelease=v0.1.54'
    prefix, segment = original.split(cut, 1)
    body, tail = segment.split(end, 1)
    swaps = [
        (b'addons/rootfs-graphics/functional-successor/normal/normal-entry.sh',
         b'addons/rootfs-graphics/cpu-pair/entry.sh'),
        (b'be64fed067a8d704f3e45017ad145d4ab979f12e38f77ae731efebf4f17301a0',
          sha(entry).encode()),
        (b'xenoid-functional-successor-install.sh', b'xenoid-cpu-pair-install.sh'),
        (b'rootfs-graphics-addon-v4/', b'rootfs-graphics-cpu-pair-v1/'),
        (b'--rollback-successor.', b'--rollback-successor, --rollback-cpu-default, --recover-cpu-default.\nOptional with explicit pointer operations: --include-stopped-inheritors.'),
        (b'then qualified functional source128, then official create.',
         b'qualified v4 source128 and CPU graphics for new devices, then official create.')]
    for before, after in swaps:
        need(before in body, 'v4_entry_shape')
        body = body.replace(before, after)
    return prefix + cut + body + end + tail


def build(assets, original, qualification):
    program, manifest = PROGRAM.read_bytes(), (HERE / 'candidate.json').read_bytes()
    source, pair = (assets / SOURCE_FILE).read_bytes(), (assets / PAIR_FILE).read_bytes()
    need(sha(source) == SOURCES and (sha(pair), len(pair)) == cpu.PAIR
         and sha(manifest) == cpu.MANIFEST, 'archive_inputs')
    doc = {'schema': cpu.RELEASE, 'tag': cpu.TAG, 'previous': cpu.PREVIOUS,
           'patchId': cpu.CURRENT, 'manifest': cpu.MANIFEST, 'pair': list(cpu.PAIR),
           'program': sha(program), 'sources': SOURCES, 'parent': cpu.V4,
           'qualification': qualification}
    raw = cpu.encode(doc)
    cpu.release(raw, sha(raw), checking=True)
    entry = (HERE / 'entry.sh.in').read_bytes().replace(b'@RELEASE@', sha(raw).encode())
    entry = entry.replace(b'@PROGRAM@', sha(program).encode())
    files = {'cpu-pair-release.json': raw, 'candidate.json': manifest, PAIR_FILE: pair,
             SOURCE_FILE: source, 'xenoid-cpu-pair.py': program, 'xenoid-cpu-pair-install.sh': entry}
    host = entrypoint(original.read_bytes(), entry)
    if qualification is not None:
        files['install.sh'] = host
    files['SHA256SUMS'] = ''.join(sha(data) + '  ' + name + '\n'
                                  for name, data in sorted(files.items())).encode()
    return files


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--assets', type=Path, required=True)
    p.add_argument('--v4-entry', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--canary', type=Path)
    p.add_argument('--fleet', type=Path)
    p.add_argument('--tests', type=Path)
    args = p.parse_args()
    evidence = qualified(args.canary, args.fleet, args.tests)
    outputs = build(args.assets, args.v4_entry, evidence)
    args.output.mkdir(mode=0o700, exist_ok=False)
    for name, body in outputs.items():
        path = args.output / name
        path.write_bytes(body)
        path.chmod(0o755 if name.endswith('.sh') else 0o644)
    print(json.dumps({'qualified': evidence is not None, 'tag': cpu.TAG,
                      'descriptor': sha(outputs['cpu-pair-release.json']), 'files': sorted(outputs)}))
