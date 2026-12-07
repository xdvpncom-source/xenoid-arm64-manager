"""Local public SDK entrypoint safety, ordering and real-owner regressions."""
import ast
import copy
from contextlib import contextmanager
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

HERE=Path(os.environ.get('XENOID_ADDON_TEST_ROOT',Path(__file__).resolve().parent)).resolve()
ROOT=HERE
SDK_ROOT=HERE/'sdk-compat'

def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module);return module

addon=load('public_sdk_entrypoint',HERE/'install-addon.py')
legacy=load('public_entrypoint_base_tests',HERE/'test_install_addon_base.py')
legacy.addon=addon
original_fixture=legacy.fixture


def manager_base():
    value=os.environ.get('XENOID_MANAGER_ROOT')
    if not value:
        raise unittest.SkipTest('Set XENOID_MANAGER_ROOT to the unchanged v0.1.54 Manager checkout for real owner tests.')
    base=Path(value).resolve()/'qa'
    for name,pin in(('script_host.py',addon.SDK_BEFORE),('identity_reservations.py',addon.SDK_IDENTITY_OWNER)):
        if not (base/name).is_file()or addon.sha((base/name).read_bytes())!=pin:
            raise AssertionError('XENOID_MANAGER_ROOT must contain the exact published baseline owner: '+name)
    return base


def broker_methods(path,pin):
    # Execute the exact three real methods under test, keeping SDK transport
    # regressions independent from the rest of the controller/QA dependency tree.
    import threading,time,re,types
    from contextlib import contextmanager
    raw=path.read_bytes();assert addon.sha(raw)==pin
    tree=ast.parse(raw);owner=next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name=='Broker')
    selected=[n for n in owner.body if isinstance(n,ast.FunctionDef)and n.name in{'__init__','native_display_exec','display_raw_docker'}]
    assert len(selected)==3
    source=ast.Module(body=[ast.ClassDef(name='Broker',bases=[],keywords=[],body=selected,decorator_list=[])],type_ignores=[])
    module=types.ModuleType('pinned_public_Broker_methods')
    module.subprocess=subprocess;module.time=time;module.re=re;module.threading=threading;module.contextmanager=contextmanager
    module.TransportUnavailable=type('TransportUnavailable',(RuntimeError,),{})
    module.RuntimeIdentityError=type('RuntimeIdentityError',(RuntimeError,),{})
    exec(compile(ast.fix_missing_locations(source),str(path),'exec'),module.__dict__)
    return module


def broker_fixture():
    import types
    native=HERE/'source/nativebundle/source/src/xenoid'
    package=types.ModuleType('_public_native_fixture');package.__path__=[str(native)];sys.modules[package.__name__]=package
    graphics_patch=load(package.__name__+'.graphics_patch',native/'graphics_patch.py')
    graphics=load(package.__name__+'.graphics',native/'graphics.py')
    class Manager:
        def __init__(self):
            self.context=types.SimpleNamespace(project_root=Path('/source'))
            self.record={'Id':'owned-cid','Image':'same-image','State':{'Running':True,'Pid':123,'StartedAt':'same-start'}}
            self._owned_container_record=Mock(side_effect=lambda **kw:(self.record,None))
        def docker_base_cmd(self):return ['docker','--context','same-pinned-context']
        def docker_env(self):return {'PUBLIC_TEST':'pinned-environment'}
        def docker_exec(self,args,timeout=15,user=None):raise AssertionError('Broker wrapper must own call')
        def _rootfs_graphics_patch(self):return {'ok':True}
    def output_for(command,**kwargs):
        uid=2000 if '--user'in command and command[command.index('--user')+1]=='2000:2000'else 0
        if '/system/bin/xenoid-graphics-probe'in command:
            rows=[{'event':'process_identity','uid':uid,'euid':uid},{'event':'gl_identity','major':3,'minor':2,'renderer':'Mali-G78','vendor':'ARM','version':'OpenGL ES 3.2'},
                  {'schema':'dev.xenoid.graphics-capabilities/v1','completed_iterations':4,**dict.fromkeys(('passed','real_es32_context','essl320_geometry_and_tessellation','native_fence_export_import_wait_readback','no_fd_growth'),True)}]
            out='\n'.join(json.dumps(v)for v in rows).encode()
        else:
            out=json.dumps({'schema':'dev.xenoid.vulkan-capabilities/v1','status':'PASS','driver_path':'/system/lib64/libvulkan.so','uid':uid,'euid':uid,
                'devices':[{'device_name':'Mali-G78','command_buffer_fence_readback':{'status':'PASS','verified_words':1024,'mismatches':0,'fence_unsignaled_signaled_reset_reuse_verified':True}}]}).encode()
        return subprocess.CompletedProcess(command,0,out,b'')
    return types.SimpleNamespace(Manager=Manager,graphics=graphics,graphics_patch=graphics_patch,output_for=output_for)


def put_sdk(package):
    sdk=package/'sdk';sdk.mkdir(mode=0o700)
    for name in addon.SDK_FILES:
        legacy.write(sdk/name,(SDK_ROOT/name).read_bytes(),0o644)
    return sdk


def fixture(root):
    package,metadata,mp,sp,pp=original_fixture(root)
    sdk=put_sdk(package);sdk_raw=legacy.archive(sdk);sdk_path=root/addon.SDK;legacy.write(sdk_path,sdk_raw)
    metadata['files'].append({'path':addon.SDK,'bytes':len(sdk_raw),'sha256':addon.sha(sdk_raw)})
    legacy.write(mp,legacy.json_bytes(metadata))
    # Isolate ordering tests from native tar content; SDK assets remain the real
    # exact pinned five files. A separate test validates both real native tars.
    addon.NATIVE_MANIFEST=metadata['nativeManifestSha256']
    addon.SOURCE_ARCHIVE_SHA256=addon.sha(sp.read_bytes())
    return package,metadata,mp,sp,pp

legacy.fixture=fixture
FakeHost=legacy.FakeHost

def sdk_matches(self,package,metadata):
    return getattr(self,'sdk_ready',False)

def sdk_installer(self,package,metadata,*,check):
    assert not getattr(self,'deployment_held',False),'SDK must acquire its own source lock after deployment lock releases'
    assert all(v not in addon.BUSY for v in self.states.values()),'No reader may restore before SDK verification'
    self.calls.append(('sdk',check))
    if getattr(self,'sdk_fail',False):raise addon.Error('graphics_addon_sdk_install_failed_retry_same_command')
    if not check:self.sdk_ready=True
    return {'ok':True,'state':'committed','sdkSha256':addon.SDK_AFTER,'manifestSha256':addon.SDK_MANIFEST,
            'runtimeCommandsExecuted':False,'serviceChanged':False,'sdkChanges':int(not self.sdk_ready),'registrationChanges':int(not self.sdk_ready)}

@contextmanager
def deployment_lock(self):
    assert not getattr(self,'deployment_held',False)
    self.deployment_held=True
    try:yield
    finally:self.deployment_held=False

FakeHost.sdk_matches=sdk_matches
FakeHost.sdk_installer=sdk_installer
FakeHost.deployment_lock=deployment_lock


class InheritedSafetyTests(legacy.safety_cases()):
    def test_check_does_not_create_state_or_control_services(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();_,_,mp,sp,pp=fixture(root);state=root/'not-created';host=FakeHost()
            args=['install-addon.py','--release-metadata',str(mp),'--release-metadata-sha256',addon.sha(mp.read_bytes()),
                  '--source-archive',str(sp),'--payload-archive',str(pp),'--sdk-archive',str(root/addon.SDK),'--state-root',str(state),'--check']
            with patch.object(addon.sys,'argv',args),patch.object(addon,'Host',return_value=host),patch.object(addon.sys,'stdout',io.StringIO()):addon.main()
            self.assertFalse(state.exists());self.assertEqual(host.calls,[('installer',True)])

    def test_pin_and_complete_package(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();_,metadata,mp,sp,pp=fixture(root)
            result,archives=addon.release_inputs(mp,addon.sha(mp.read_bytes()),sp,pp,root/addon.SDK)
            stage=root/'stage';stage.mkdir()
            for name,target in((addon.SOURCE,'source'),(addon.PAYLOAD,'payload'),(addon.SDK,'sdk')):addon.extract(archives[name],stage/target,maximum=192*1024*1024)
            self.assertEqual(addon.validate_package(stage,result)['nativeManifestSha256'],metadata['nativeManifestSha256'])
            sp.write_bytes(sp.read_bytes()+b'tamper')
            with self.assertRaisesRegex(addon.Error,'archive_pin_mismatch'):addon.release_inputs(mp,addon.sha(mp.read_bytes()),sp,pp,root/addon.SDK)


class SdkOrderingTests(unittest.TestCase):
    def test_sdk_failure_keeps_all_readers_paused_retry_preserves_intent(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();package,metadata,*_=fixture(root);host=FakeHost();host.sdk_fail=True
            with self.assertRaisesRegex(addon.Error,'sdk_install_failed'):addon.install(package,metadata,root/'state',host)
            record=json.loads((root/'state/active-install.json').read_text());self.assertEqual(record['phase'],'installing-sdk')
            self.assertEqual(record['package'].split('-')[-1],next(row['sha256']for row in metadata['files']if row['path']==addon.SDK))
            self.assertTrue(all(v not in addon.BUSY for v in host.states.values()));self.assertFalse(any(c[0]=='start'for c in host.calls))
            host.sdk_fail=False;self.assertTrue(addon.install(package,metadata,root/'state',host)['ok'])
            sdk_check=max(i for i,c in enumerate(host.calls)if c==('sdk',True));self.assertTrue(all(i>sdk_check for i,c in enumerate(host.calls)if c[0]=='start'))
            before=len(host.calls);self.assertTrue(addon.install(package,metadata,root/'state',host)['reused']);self.assertEqual(host.calls[before:],[('installer',True)])

    def test_power_loss_after_native_commit_retries_sdk_before_restore(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();package,metadata,*_=fixture(root);host=FakeHost();original=host.sdk_installer
            def power_loss(*args,**kwargs):raise SystemExit('simulated process death after native publication')
            host.sdk_installer=power_loss
            with self.assertRaises(SystemExit):addon.install(package,metadata,root/'state',host)
            self.assertTrue(host.installed);self.assertTrue(host.overlay_registered);self.assertFalse(any(c[0]=='start'for c in host.calls))
            host.sdk_installer=original;self.assertTrue(addon.install(package,metadata,root/'state',host)['ok']);self.assertTrue(host.sdk_ready)

    def test_sdk_archive_pin_is_part_of_pending_identity(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();package,metadata,*_=fixture(root);host=FakeHost();host.sdk_fail=True
            with self.assertRaises(addon.Error):addon.install(package,metadata,root/'state',host)
            changed=copy.deepcopy(metadata);next(r for r in changed['files']if r['path']==addon.SDK)['sha256']='1'*64;count=len(host.calls)
            with self.assertRaisesRegex(addon.Error,'different_install_pending'):addon.install(package,changed,root/'state',host)
            self.assertEqual(host.calls[count:],[('installer',True)])

    def test_bad_sdk_rejected_before_host_prerequisite_or_service_action(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();_,_,mp,sp,pp=fixture(root);sdk=root/addon.SDK;sdk.write_bytes(sdk.read_bytes()+b'tamper');host=FakeHost();host.prerequisite=Mock()
            args=['install-addon.py','--release-metadata',str(mp),'--release-metadata-sha256',addon.sha(mp.read_bytes()),'--source-archive',str(sp),'--payload-archive',str(pp),'--sdk-archive',str(sdk),'--state-root',str(root/'state')]
            with patch.object(addon.sys,'argv',args),patch.object(addon,'Host',return_value=host),self.assertRaisesRegex(addon.Error,'archive_pin_mismatch'):addon.main()
            host.prerequisite.assert_not_called();self.assertEqual(host.calls,[]);self.assertFalse((root/'state').exists())

    def test_sdk_exact_files_and_absent_optional_native_readmes(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();package,metadata,*_=fixture(root)
            for name in('README.en.md','README.fa.md'):(package/'source'/name).unlink()
            self.assertTrue(addon.validate_package(package,metadata))
            (package/'sdk/undeclared.py').write_text('no')
            with self.assertRaisesRegex(addon.Error,'sdk_package_files_invalid'):addon.validate_package(package,metadata)

    def test_actual_pinned_source_and_payload_validate_without_native_readme_addition(self):
        actual_addon=load('actual_pinned_installer_archive_case',HERE/'install-addon.py')
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory);source_raw=(HERE/actual_addon.SOURCE).read_bytes();payload_raw=(HERE/actual_addon.PAYLOAD).read_bytes()
            self.assertEqual(actual_addon.sha(source_raw),'b3e888c835a283d0d0a5ab423d947b818af9462dba02b4efd65e685fcfdc547a')
            actual_addon.extract(source_raw,root/'source',maximum=32*1024*1024);actual_addon.extract(payload_raw,root/'payload',maximum=192*1024*1024);put_sdk(root)
            info=actual_addon.document(actual_addon.read(root/'source/distribution.json',128*1024))
            metadata={'nativeManifestSha256':info['nativeManifestSha256'],'sourceBaseTree':info['sourceBaseTree']}
            self.assertEqual(actual_addon.NATIVE_MANIFEST,'6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f')
            self.assertEqual(actual_addon.validate_package(root,metadata)['nativeManifestSha256'],metadata['nativeManifestSha256'])
            self.assertFalse((root/'source/README.en.md').exists());self.assertFalse((root/'source/README.fa.md').exists())

    def test_committed_idempotent_owner_rejects_noncontract_lock_modes(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();root.chmod(0o700);base=root/'panel-scripts';base.mkdir(mode=0o755);owner=os.geteuid()
            package=root/'package';package.mkdir(mode=0o700);sdk=put_sdk(package)
            registry,worker=addon.load_sdk_tools(sdk);native=(HERE/'source/nativebundle/manifest.json').read_bytes()
            payloads={name:(HERE/'source/manager-qa'/name).read_bytes()for name in registry.NAMES}
            for name in('script_host.py','identity_reservations.py'):legacy.write(base/name,(manager_base()/name).read_bytes(),0o755)
            for name,raw in payloads.items():legacy.write(base/name,raw,0o644)
            lock=base/'.installer-lock';lock.touch(mode=0o600);registry.register(base,native,payloads,owner=owner)
            upstream=HERE/'source/nativebundle/source';archive=root/'sdk-compat-install'/addon.SDK_MANIFEST
            self.assertEqual(worker.operate(base,sdk,archive,upstream,mode='apply',owner=owner,readers=lambda:[])['state'],'committed')
            for mode in(0o600,0o644):
                lock.chmod(mode);self.assertTrue(addon.sdk_installed(base,sdk,upstream,owner=owner))
            for mode in(0o640,0o400):
                lock.chmod(mode)
                with self.subTest(mode=oct(mode)),self.assertRaisesRegex(addon.Error,'sdk_owner_lock_invalid'):
                    addon.sdk_installed(base,sdk,upstream,owner=owner)
            lock.chmod(0o600);self.assertTrue(addon.sdk_installed(base,sdk,upstream,owner=owner))

    def test_real_sdk_owner_and_old_typeerror_then_real_overlay_through_installed_source(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory).resolve();root.chmod(0o700);base=root/'panel-scripts';base.mkdir(mode=0o755);owner=os.geteuid()
            package=root/'package';package.mkdir(mode=0o700);sdk=put_sdk(package)
            registry,worker=addon.load_sdk_tools(sdk);payloads={name:(HERE/'source/manager-qa'/name).read_bytes()for name in registry.NAMES}
            native=(HERE/'source/nativebundle/manifest.json').read_bytes()
            for name in('script_host.py','identity_reservations.py'):legacy.write(base/name,(manager_base()/name).read_bytes(),0o755)
            for name,raw in payloads.items():legacy.write(base/name,raw,0o644)
            (base/'.installer-lock').touch(mode=0o600);registry.register(base,native,payloads,owner=owner)
            upstream=HERE/'source/nativebundle/source';archive=root/'sdk-compat-install'/addon.SDK_MANIFEST
            test=broker_fixture()
            manager=test.Manager();old=broker_methods(base/'script_host.py',addon.SDK_BEFORE);broker=old.Broker(manager,None,config={'expected_container_id':'owned-cid'})
            descriptor={'id':'same-patch','files':[{'path':'system/bin/xenoid-graphics-probe'},{'path':'system/bin/xenoid-vulkan-probe'}]}
            with patch.object(test.graphics_patch,'manifest',return_value=descriptor),broker.display_raw_docker(manager,300),self.assertRaisesRegex(TypeError,"unexpected keyword argument 'user'"):
                test.graphics.RootfsGraphicsOverlay(manager).observe()
            self.assertFalse(addon.sdk_installed(base,sdk,upstream,owner=owner))
            result=worker.operate(base,sdk,archive,upstream,mode='apply',owner=owner,readers=lambda:[])
            self.assertEqual(result['state'],'committed');self.assertTrue(addon.sdk_installed(base,sdk,upstream,owner=owner))
            after=broker_methods(base/'script_host.py',addon.SDK_AFTER);broker=after.Broker(manager,None,config={'expected_container_id':'owned-cid'})
            with patch.object(after.subprocess,'run',side_effect=test.output_for)as transport,patch.object(after.time,'monotonic',return_value=100),patch.object(test.graphics_patch,'manifest',return_value=descriptor),broker.display_raw_docker(manager,300):
                result=test.graphics.RootfsGraphicsOverlay(manager).observe()
            self.assertTrue(result['ok'],result)
            self.assertTrue(all('--user'in call.args[0]and call.args[0][call.args[0].index('--user')+1]=='2000:2000'for call in transport.call_args_list))
            self.assertEqual(registry.sha((archive/'original-script_host.py').read_bytes()),addon.SDK_BEFORE)

class InactiveGateInitializerTests(unittest.TestCase):
    """Local ownership/unit fixtures; actual original lock implementation.

    No system service or device is used. Privileged prefix metadata is a
    fixture; actual file bytes, modes, links and kernel flock are exercised.
    """
    def setUp(self):
        import types
        from contextlib import ExitStack
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.directory = self.stack.enter_context(tempfile.TemporaryDirectory(dir=HERE))
        self.root = Path(self.directory).resolve()
        self.panel = self.root / 'panel'
        self.panel.mkdir(mode=0o700)
        self.helper_path = self.panel / 'qa_graphics.py'
        helper_raw = (HERE / 'source/manager-qa/qa_graphics.py').read_bytes()
        self.assertEqual(addon.sha(helper_raw), '3dde4657f65bb41f2c972666d9645db8c24ca2e50df242889e38515759f01dcc')
        self.helper_path.write_bytes(helper_raw)
        self.helper_path.chmod(0o644)
        self.script = self.panel / 'script_host.py'
        self.script.write_bytes((manager_base() / 'script_host.py').read_bytes())
        self.script.chmod(0o755)
        self.gates = self.root / 'gates'
        self.host = addon.Host(self.root / 'upstream', self.helper_path)
        self.name = 'xenoid-panel-script@4.service'
        self.path = self.gates / '4.lock'
        self.snapshot = {'active': False, 'pending': False, 'runIdentity': ('old-run', 'old-config'),
                         'runState': 'failed', 'eventSequence': 7, 'boundarySequence': 0,
                         'trusted': False, 'processIdentity': None}
        self.host.worker_snapshot = Mock(side_effect=lambda name: dict(self.snapshot))
        self.commands = []

        def shown(command, **kwargs):
            self.commands.append(command)
            self.assertEqual(command[:3], ['systemctl', 'show', self.name])
            return subprocess.CompletedProcess(command, 0,
                'Id=' + self.name + '\nLoadState=loaded\nActiveState=inactive\nMainPID=0\nControlPID=0\n', '')

        self.stack.enter_context(patch.object(addon.subprocess, 'run', side_effect=shown))
        self.stack.enter_context(patch.object(addon, 'GRAPHICS_ADDON', self.helper_path))
        real_lstat = Path.lstat
        real_fstat = os.fstat
        ancestors = set(self.root.parents)

        def owned(value, *, ancestor=False):
            fields = ('st_mode', 'st_ino', 'st_dev', 'st_nlink', 'st_uid', 'st_gid',
                      'st_size', 'st_atime', 'st_mtime', 'st_ctime',
                      'st_atime_ns', 'st_mtime_ns', 'st_ctime_ns')
            values = {key: getattr(value, key) for key in fields}
            values.update(st_uid=0, st_gid=0)
            if ancestor:
                values['st_mode'] &= ~0o022
            return types.SimpleNamespace(**values)

        self.stack.enter_context(patch.object(Path, 'lstat', lambda path: owned(real_lstat(path), ancestor=path in ancestors)))
        self.stack.enter_context(patch.object(addon.os, 'fstat', lambda fd: owned(real_fstat(fd))))
        # Authenticate the real helper and SDK bytes using the production
        # loader, then relocate only the fixture's original helper state root.
        self.helper = self.host._graphics_gate_initializer()
        self.helper.STATE = self.gates
        self.stack.enter_context(patch.object(addon, 'GRAPHICS_GATES', self.gates))

    def fixture_initializer(self):
        return patch.object(self.host, '_graphics_gate_initializer', return_value=self.helper)

    def test_inactive_historical_slot_uses_original_helper_and_real_shared_lock(self):
        import fcntl
        with self.fixture_initializer(), self.host.hold_worker_gates([self.name], addon.time.monotonic() + 1):
            self.assertEqual(self.path.read_bytes(), b'')
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            fd = os.open(self.path, os.O_RDWR | os.O_NOFOLLOW)
            try:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
        fd = os.open(self.path, os.O_RDWR | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        self.assertTrue(self.commands)
        self.assertTrue(all(command[:2] == ['systemctl', 'show'] for command in self.commands))

    def test_existing_gate_keeps_inode_and_does_not_initialize(self):
        self.gates.mkdir(mode=0o700)
        self.path.touch(mode=0o600)
        before = self.path.stat().st_ino
        with patch.object(self.host, '_initialize_inactive_worker_gate') as initialize:
            with self.host.hold_worker_gates([self.name], addon.time.monotonic() + 1):
                self.assertEqual(self.path.stat().st_ino, before)
            initialize.assert_not_called()

    def test_active_or_pending_worker_never_gets_a_missing_gate(self):
        for field in ('active', 'pending'):
            with self.subTest(field=field), self.fixture_initializer():
                self.snapshot[field] = True
                with self.assertRaisesRegex(addon.Error, 'worker_active_or_pending'):
                    with self.host.hold_worker_gates([self.name], addon.time.monotonic() + 1):
                        self.fail('unsafe gate admitted')
                self.assertFalse(self.path.exists())
                self.snapshot[field] = False

    def test_worker_activation_during_initialization_aborts_before_shared_drain(self):
        self.host.worker_snapshot.side_effect = [dict(self.snapshot), {**self.snapshot, 'active': True}]
        with self.fixture_initializer(), self.assertRaisesRegex(addon.Error, 'worker_active_or_pending'):
            with self.host.hold_worker_gates([self.name], addon.time.monotonic() + 1):
                self.fail('changed worker admitted')

    def test_unknown_sdk_is_refused_before_any_gate_creation(self):
        self.script.write_bytes(b'unknown worker implementation\n')
        with self.assertRaisesRegex(addon.Error, 'protocol_unverified'):
            self.host._graphics_gate_initializer()
        self.assertFalse(self.path.exists())

    def test_changed_helper_and_unsafe_mode_are_refused(self):
        original = self.helper_path.read_bytes()
        self.helper_path.write_bytes(original + b'\n# changed\n')
        with self.assertRaisesRegex(addon.Error, 'protocol_unverified'):
            self.host._graphics_gate_initializer()
        self.helper_path.write_bytes(original)
        self.helper_path.chmod(0o666)
        with self.assertRaisesRegex(addon.Error, 'owner_untrusted'):
            self.host._graphics_gate_initializer()
        self.assertFalse(self.path.exists())

    def test_symlink_or_shared_existing_gate_is_refused(self):
        self.gates.mkdir(mode=0o700)
        outside = self.root / 'outside'
        outside.touch(mode=0o600)
        self.path.symlink_to(outside)
        with self.assertRaises((OSError, addon.Error)):
            with self.host.hold_worker_gates([self.name], addon.time.monotonic() + 1):
                self.fail('symlink admitted')
        self.path.unlink()
        os.link(outside, self.path)
        with self.assertRaisesRegex(addon.Error, 'gate_untrusted'):
            with self.host.hold_worker_gates([self.name], addon.time.monotonic() + 1):
                self.fail('shared gate admitted')

    def test_unknown_or_busy_unit_is_refused_before_creation(self):
        response = subprocess.CompletedProcess([], 0,
            'Id=' + self.name + '\nLoadState=loaded\nActiveState=active\nMainPID=123\nControlPID=0\n', '')
        with self.fixture_initializer(), patch.object(addon.subprocess, 'run', return_value=response):
            with self.assertRaisesRegex(addon.Error, 'worker_not_inactive'):
                with self.host.hold_worker_gates([self.name], addon.time.monotonic() + 1):
                    self.fail('busy unit admitted')
        self.assertFalse(self.path.exists())


if __name__=='__main__':unittest.main()
