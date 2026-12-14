"""Public CPU Vulkan launcher tests. Real pinned packages, no network or device operations."""
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest.mock import patch


def load(path):
    mod = types.ModuleType(path.stem)
    mod.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), 'exec'), mod.__dict__)
    return mod


fixture = load(Path(__file__).resolve().with_name('test_cpu_vulkan_v2.py'))
module = fixture.module
builder = load(module / 'public_release.py')
public, vk = builder.public, builder.vk
test = fixture.test
cpu = test.cpu
entry = (module / 'entry.sh').read_bytes()
# The DS successor is tested separately against this exact historical v2 dispatch.
root_entry = test.ROOT / 'tests/fixtures/cpu-vulkan-v2-install.sh'


class Public(unittest.TestCase):
    def test_exact_package_against_reviewed_sources_and_root(self):
        self.assertEqual(vk.sha(root_entry.read_bytes()),
                         '888544ca8012ebf9927028f7a76f79fd94f8bab2940e6fddd7ea863229649483')
        self.assertEqual(builder.verify_entry(entry), entry)
        self.assertIn(vk.sha(entry).encode(), root_entry.read_bytes())
        self.assertIn(public.SOURCE.encode(), entry)
        self.assertIn(public.ASSET.encode(), root_entry.read_bytes())
        with self.assertRaisesRegex(RuntimeError, 'public_entry'):
            builder.verify_entry(entry.replace(b'set -euo pipefail', b'set -eu'))
        with self.assertRaisesRegex(RuntimeError, 'original_cpu_pair_entry'):
            builder.entrypoint(b'unrecognized base', entry)

    def test_help_and_shell_syntax_offline(self):
        for path in (root_entry, module / 'entry.sh'):
            subprocess.run(['bash', '-n', str(path)], check=True)
            result = subprocess.run(['bash', str(path), '--help'], capture_output=True, check=True)
            self.assertIn(b'--rollback-vulkan-default', result.stdout)
            self.assertIn(b'--recover-cpu-default', result.stdout)

    def test_reject_conflicting_operations(self):
        import io
        for args in (['--check', '--select-vulkan-default'], ['--include-stopped-inheritors'],
                     ['--rollback-successor', '--rollback-vulkan-default'],
                     ['--recover-owned', '--rollback-cpu-default']):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                public.options(args)
        self.assertEqual(public.options(['--rollback-vulkan-default']).vulkan, 'rollback')
        self.assertEqual(public.options(['--rollback-cpu-default']).mode, 'rollback')

    def test_root_entry_rejects_bad_local_file_without_network(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            shutil.copyfile(root_entry, folder / 'install.sh')
            (folder / public.ASSET).write_bytes(b'exit 0\n')
            for tool, code in [('curl', 'exit 42'), ('sha256sum',
                    """exec python3 -c 'import hashlib,pathlib,sys
d,p=sys.stdin.readline().rstrip().split("  ")
sys.exit(0 if hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()==d else 1)'""")]:
                path = folder / tool
                path.write_text('#!/bin/sh\n' + code + '\n')
                path.chmod(0o755)
            env = {**os.environ, 'PATH': name + os.pathsep + os.environ['PATH']}
            result = subprocess.run(['bash', str(folder / 'install.sh'), '--check'], env=env)
            self.assertEqual(result.returncode, 1)


@unittest.skipUnless(test.AVAILABLE and 'XENOID_TEST_VK_DELTA' in os.environ,
                     'Set XENOID_TEST_PARENTS, XENOID_TEST_CPU and XENOID_TEST_VK_DELTA')
class Release(unittest.TestCase):
    hook = fixture.Native.hook
    provision = fixture.Native.provision
    run_pair = fixture.Native.run_pair

    @classmethod
    def setUpClass(cls):
        fixture.Native.setUpClass.__func__(cls)
        shutil.copyfile(test.MODULE / 'cpu-pair-release.json', cls.assets / 'cpu-pair-release.json')

    def setUp(self):
        test.Tests.setUp(self)
        self.provision()
        shutil.copytree(self.work / 'reader/src', self.root / 'src')
        self.owner = self.top / 'functional-cpu-pair'
        self.v2owner = self.top / 'functional-cpu-vulkan-v2'
        cpu.write(self.top / 'xenoid-fleet', b'fixture', 0o700)
        self.created = []
        self.host = types.SimpleNamespace(
            upstream=self.root, base=self.top / 'panel-scripts', state=self.top / 'functional-default',
            readers_pending=lambda: False, own_reader_plan=False,
            snapshot=lambda: ('base', 'data', 'touch'), compare=self.assertEqual,
            P=types.SimpleNamespace(hold=lambda root: contextlib.nullcontext(), STATE=self.top,
                                    scope=lambda: ([], None, {}, [])))
        self.release = json.loads((self.work / 'functional-successor-release.json').read_bytes())
        candidate = self.release['candidate']
        observation = dict(ok=True, readOnly=True, state='committed', nativeFilesVerified=128,
                           manifestSha256=candidate['sdk'], nativeManifestSha256=candidate['native'],
                           sdkSha256=candidate['workerSha256'], sdkChanges=0, registrationChanges=0)
        self.observer = types.SimpleNamespace(observe=lambda: observation,
                                              report={'readerSha256': candidate['readerSha256']})

    def run_public(self, *argv):
        def previous():
            return dict(ok=True, patchId=self.parent['id'], defaultAfter=self.initial)

        def main(args):
            result = self.v4.transaction(self.host, self.observer, self.release, fresh_default=previous)
            if result['hostSourceReady'] and not args.install_only:
                with contextlib.contextmanager(self.f.graphics)(self.root) as (g, _):
                    self.created.append(g.manifest(self.root, state_path=self.state)['id'])
            return result
        with patch.object(self.v4, 'main', main), patch.object(self.cpu, 'PREFIX', self.top), \
             patch.object(self.v4, 'route', return_value='successor'):
            return public.compose(vk, self.cpu, self.v4, self.f, self.spec, self.work, public.options(argv),
                                  self.delta)['futureGraphicsDefault']

    def test_check_pinned_v1_v2_and_v4_packages(self):
        assets = self.top / 'fixtures'
        assets.mkdir()
        for path in test.PARENTS.iterdir():
            if path.is_file():
                (assets / path.name).symlink_to(path.resolve())
        for path in (test.MODULE / 'candidate.json', test.ASSETS / 'xenoid-cpu-libraries.tar.xz'):
            (assets / path.name).symlink_to(path.resolve())
        before = self.f.pointer_snapshot(self.g, self.root)
        with patch.dict(os.environ, XENOID_SUCCESSOR_ASSETS=str(assets)):
            result = public.run(self.assets, public.options(['--check']))
        for key in ('ok', 'check', 'cpuQualified', 'cpuDefaultChecked', 'vulkanChecked',
                    'successorChecked', 'successorQualified'):
            self.assertTrue(result[key])
        self.assertFalse(result['defaultActivated'])
        self.assertFalse(result['runtimeCommandsExecuted'])
        self.assertFalse(self.owner.exists())
        self.assertEqual(self.f.pointer_snapshot(self.g, self.root), before)

    def test_first_activation_reuse_and_explicit_rollback_chain(self):
        self.assertEqual(self.run_public()['patchId'], vk.NEW)
        self.assertEqual(self.created, [vk.NEW])
        current = self.f.pointer_snapshot(self.g, self.root)
        self.assertFalse(self.run_public('--install-only')['changed'])
        self.assertEqual(self.created, [vk.NEW])
        self.assertEqual(self.f.pointer_snapshot(self.g, self.root), current)
        with self.assertRaisesRegex(RuntimeError, 'restore_vulkan_first'):
            self.run_public('--rollback-cpu-default')
        self.operate('rollback')
        self.assertEqual(self.run_public('--rollback-cpu-default')['patchId'], self.parent['id'])
        self.assertFalse((self.v2owner / 'state.json').exists())
        self.assertEqual(self.run_public('--install-only')['patchId'], vk.NEW)
        self.assertEqual(self.created, [vk.NEW])

    def operate(self, mode):
        with contextlib.contextmanager(self.f.graphics)(self.root) as (g, _):
            return vk.handoff(self.cpu, self.f, g, self.root, self.v2owner, self.owner / 'state.json',
                              self.instances, (), frozenset(), self.hook, self.delta, mode)

    def test_interrupted_switch_never_calls_create(self):
        self.run_pair()
        real = os.replace

        def fail(src, dest):
            if dest == self.pointer:
                raise OSError('interrupted')
            return real(src, dest)

        with patch.object(os, 'replace', fail), self.assertRaisesRegex(OSError, 'interrupted'):
            self.run_public()
        with self.assertRaisesRegex(RuntimeError, 'explicit_recovery_required'):
            self.run_public()
        self.assertEqual(self.created, [])
        self.assertEqual(self.operate('recover')['patchId'], vk.NEW)
        self.assertEqual(self.run_public()['patchId'], vk.NEW)
        self.assertEqual(self.created, [vk.NEW])


if __name__ == '__main__':
    unittest.main()
