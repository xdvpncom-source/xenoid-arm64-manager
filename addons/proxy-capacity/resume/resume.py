"""One-process prebuilt resume for an interrupted managed first installation."""
import hashlib
import json
import os
from pathlib import Path
import re
import types
import stat
import sys
import uuid

PROJECT = Path('/opt/xenoid-fleet/upstream')
SOURCE = '/opt/xenoid-fleet/proxy-default/source.conf'
ROOT = Path('/var/lib/xenoid/proxy/instances')
PINS = {
    'backend.py': '3f9947a6626a2e84a8f4638776c851c3dce5763fcfa3a629f8234edf1ee53483',
    'cli.py': '28cf8e0d1fff7e25578da06188e95a29920700c2655292801b65434b6c766efb',
    'convergence.py': 'f816f8f0099f9609a1c86858e9c17b5c3f269424ab79c47c09ef3e9ac6fa693a',
    'proxy_bootstrap.py': '99f1401641759e6d267765b79831342e6de07a3e684a777d5202f43fde97b911',
}


def require(condition):
    if not condition:
        raise ValueError('unverified_fresh_proxy_resume')


def trusted(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
            and info.st_nlink == 1 and not info.st_mode & 0o022)
    return path.read_bytes()


def quarantine(path, iid, tag):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o077)
    owner = json.loads(trusted(path / 'engine-ownership.json'))
    block = json.loads(trusted(path / 'mustBlock'))
    require(owner['instanceId'] == block['instanceId'] == iid and owner['resourceTag'] == tag
            and owner['phase'] == 'quarantine' and owner['appliedGeneration'] is None)


def make_executor(base, error, bootstrap, iid, root):
    class FreshResume(base):
        def _recover_proxy_bootstrap_checkpoint(self, state, observation):
            # No source has been committed at generation zero. An absent
            # generation was recorded before the new daemon was started.
            intent = state.get('proxyBootstrap')
            components = observation.get('components') or {}
            generation = (components.get('proxy') or {}).get('generation')
            if (not intent or intent.get('phase') != 'pending'
                    or state.get('proxyGeneration') is not None or generation != 0):
                return super()._recover_proxy_bootstrap_checkpoint(state, observation)
            try:
                manager = self.manager
                intent = bootstrap.validate_intent(intent)
                require(type(generation) is int and state['proxyEnabled'] is None
                        and intent['enabled'] is True and intent['appliedGeneration'] is None
                        and intent['sourcePath'] == SOURCE and state['oldContainerId'] is None
                        and state['newContainerId'] and state['proxyQuarantined'] is True
                        and 'container_created' in state['completed']
                        and 'proxy_converged' not in state['completed']
                        and manager.context.instance_id == iid == intent['instanceId'] == state['instanceId'])
                manager._proxy_bootstrap_binding(state, intent)
                bootstrap.read_source(intent)
                quarantine(root / iid, iid, manager.context.resource_tag)
                client = manager.daemon_client(timeout=6)
                status = client.proxy_status(timeout=6)
                runtime = client.bootstrap_status(timeout=6)
                def empty_proxy(value):
                    return (value['ok'] is True and value['stateReadable'] is True
                            and value['instanceId'] == iid
                            and value['configured'] is value['enabled'] is False
                            and type(value['generation']) is int and value['generation'] == 0)

                def transport_only(value):
                    return (value.get('state') == 'transport_ready' and value['ok'] is False
                            and type(value['generation']) is int and value['generation'] == 0
                            and value['instanceId'] == value['runtimeEpoch'] == '')

                require(empty_proxy(status))
                if (state.get('phase') in ('container_created', 'runtime_started', 'live_resolved',
                                          'components_deployed')
                        and 'control_ready' not in state['completed']
                        and status['runtimeEpoch'] == '' and transport_only(runtime)):
                    # The bootstrap has no epoch until control starts. Prove the
                    # authenticated listener on the same live container, then
                    # repeat both observations without publishing anything.
                    cid = state['newContainerId']
                    first, _ = manager._owned_container_record(timeout=8)
                    require(first['Id'] == cid and manager._container_matches_lease(first))
                    proof = manager.wait_daemon_transport(
                        timeout=25, allow_activity_launch=False, expected_container_id=cid)
                    require(proof['ok'] is proof['transportReady'] is True)
                    second = client.proxy_status(timeout=6)
                    require(empty_proxy(second) and second['runtimeEpoch'] == ''
                            and transport_only(client.bootstrap_status(timeout=6)))
                    last, _ = manager._owned_container_record(timeout=8)
                    require(last['Id'] == cid and manager._container_matches_lease(last)
                            and first['State']['Running'] is last['State']['Running'] is True
                            and first['State']['Pid'] == last['State']['Pid'] > 0
                            and first['State']['StartedAt'] == last['State']['StartedAt']
                            and first['State']['StartedAt'])
                else:
                    require(runtime['ok'] is True and runtime['instanceId'] == iid
                            and isinstance(status['runtimeEpoch'], str) and status['runtimeEpoch']
                            and status['runtimeEpoch'] == runtime['runtimeEpoch'])
                quarantine(root / iid, iid, manager.context.resource_tag)
                require(self.journal.load() == dict(state))
            except Exception:
                raise error('proxy_bootstrap_checkpoint_unverified') from None
            # Keep the intent pending. Native phase validation, initial import,
            # routing proof and final live acceptance still need to complete.
            return dict(state)
    return FreshResume


def main():
    iid = sys.argv.pop(1)
    args = sys.argv[1:]
    require(os.geteuid() == 0 and sys.flags.isolated and os.environ.get('XENOID_PROJECT') == str(PROJECT)
            and str(uuid.UUID(iid)) == iid and args[0] == '--instance'
            and re.fullmatch(r'phone-[1-9][0-9]*', args[1])
            and args[2:5] == ['up', '--initial-proxy-file', SOURCE]
            and '--initial-proxy-enable' in args and '--skip-build' in args)
    for name, pin in PINS.items():
        require(hashlib.sha256(trusted(PROJECT / 'src/xenoid' / name)).hexdigest() == pin)
    sys.path.insert(0, str(PROJECT / 'src'))
    from xenoid import cli, convergence, proxy_bootstrap
    sidecar = Path(__file__).with_name('seed_wait.py')
    helper = trusted(sidecar)
    require(hashlib.sha256(helper).hexdigest() == '4c53c89e9df3587973545a1701430f87bc5684caf001ec1ae357337b6d9a3801')
    module = types.ModuleType('seed_wait')
    exec(compile(helper, str(sidecar), 'exec'), vars(module))
    cli.RuntimeManager = module.make_manager(cli.RuntimeManager, convergence.ConvergenceJournal, iid)
    # Keep the original CLI parser, operation locks and command timeout.
    cli.ConvergenceExecutor = make_executor(
        convergence.ConvergenceExecutor, convergence.ConvergenceError, proxy_bootstrap, iid, ROOT)
    return cli.main()


if __name__ == '__main__':
    sys.exit(main())
