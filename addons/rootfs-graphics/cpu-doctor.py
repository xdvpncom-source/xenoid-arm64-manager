#!/usr/bin/env python3
"""Optional observational Doctor with the disclosed CPU timing policy.

Keep this file beside diagnostic_cold_profile_budget.py. No installation,
Android lifecycle, source edit, configuration edit or repair is performed.
"""
import argparse
import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
BUDGET_SHA256 = 'e3e68063724c3ec5696b5dece31982410bb7283ca9be2b7593b2d1e56a067221'
CLI_SHA256 = '28cf8e0d1fff7e25578da06188e95a29920700c2655292801b65434b6c766efb'
CHECKS = frozenset('adbTransport androidBoot bootSeed camera coldProfile containerContract containerOwnership containerRunning daemonBootstrap daemonHealth daemonTransport deployment expectedContainer expectedDataUuid expectedImageBootInput expectedImageInput expectedProtectionDigest expectedProtectionEngineId expectedProxyGeneration expectedRootfsUuid expectedRuntimeEpoch googleBinding graphics identity imageIdentity imageImmutableId keybox location networkContract observation proxyBootstrap proxyHostQuarantine proxyQuarantine proxyRouting proxyRuntimeEpoch proxyState rootd sharedProtection storageIdentity storageSentinel volumeContract'.split())


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':')) + '\n').encode()


def load_budget():
    path = Path(__file__).resolve().with_name('diagnostic_cold_profile_budget.py')
    raw = path.read_bytes()
    if digest(raw) != BUDGET_SHA256:
        raise ValueError('budget_helper_source_changed')
    spec = importlib.util.spec_from_file_location('cpu_doctor_budget', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_owner(project, budget):
    """Import only the explicitly selected, exactly qualified source tree."""
    expected = {**budget.SOURCE_PINS, 'cli': CLI_SHA256}
    for name, pin in expected.items():
        path = project / 'src' / 'xenoid' / (name + '.py')
        if digest(path.read_bytes()) != pin:
            raise ValueError('native_' + name + '_source_changed')
    sys.path.insert(0, str(project / 'src'))
    modules = {name: importlib.import_module('xenoid.' + name) for name in expected}
    for name, module in modules.items():
        if Path(module.__file__).resolve() != (project / 'src/xenoid' / (name + '.py')).resolve():
            raise ValueError('native_import_owner_changed')
    if modules['cli'].build_doctor_report is not modules['doctor'].build_doctor_report:
        raise ValueError('native_doctor_entrypoint_changed')
    return modules


def execute(instance, project, modules, budget):
    sources = budget.qualify_sources(modules['backend'], modules['live_observe'], modules['doctor'])
    if digest(Path(modules['cli'].__file__).read_bytes()) != CLI_SHA256:
        raise ValueError('native_cli_source_changed')
    if modules['cli'].build_doctor_report is not modules['doctor'].build_doctor_report:
        raise ValueError('native_doctor_entrypoint_changed')
    output = io.StringIO()
    previous = os.environ.get('XENOID_PROJECT')
    try:
        os.environ['XENOID_PROJECT'] = str(project)
        with budget.natural_budget(modules['live_observe'].LiveAcceptance,
                                   modules['backend'].RuntimeManager) as timing:
            with contextlib.redirect_stdout(output):
                code = modules['cli'].main(['--instance', instance, 'doctor', '--require-runtime'])
    finally:
        if previous is None:
            os.environ.pop('XENOID_PROJECT', None)
        else:
            os.environ['XENOID_PROJECT'] = previous
    raw = output.getvalue().encode()
    report = json.loads(raw)
    checks = report.get('sections', {}).get('runtime', {}).get('acceptance', {}).get('checks', {})
    policy = {
        'schema': budget.POLICY, 'timing': timing,
        'sourceSha256': {name: row['sha256'] for name, row in sources.items()},
        'cliSourceSha256': CLI_SHA256, 'budgetHelperSha256': BUDGET_SHA256,
        'wrapperSha256': digest(Path(__file__).read_bytes()),
        'reportRawSha256': digest(raw), 'reportCanonicalSha256': digest(canonical(report)),
        'nativeCliExitCode': code, 'acceptanceCheckCount': len(checks),
        'acceptanceKeysPreserved': set(checks) == CHECKS,
        'ordinaryShape': report.get('schema') == 'dev.xenoid.doctor/v1'
                         and report.get('full') is False and report.get('runtimeRequired') is True,
        'unmodifiedDefaultDoctorClaim': False,
    }
    return {'schema': 'dev.xenoid.cpu-doctor/v1', 'doctor': report,
            'diagnosticPolicy': policy}, code


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', required=True, type=Path)
    parser.add_argument('--instance', required=True)
    args = parser.parse_args(argv)
    try:
        project = args.project_root.expanduser().resolve(strict=True)
        budget = load_budget()
        modules = load_owner(project, budget)
        envelope, code = execute(args.instance, project, modules, budget)
    except (OSError, ValueError, ImportError) as error:
        # No fallback source, original Doctor replacement or fabricated report.
        envelope = {'schema': 'dev.xenoid.cpu-doctor/v1', 'doctor': None,
                    'diagnosticPolicy': {'qualified': False,
                                         'error': type(error).__name__,
                                         'unmodifiedDefaultDoctorClaim': False}}
        code = 2
    print(json.dumps(envelope, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
