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

    def test_actual_source9da_and_payload_validate_without_native_readme_addition(self):
        with tempfile.TemporaryDirectory()as directory:
            root=Path(directory);source_raw=(HERE/addon.SOURCE).read_bytes();payload_raw=(HERE/addon.PAYLOAD).read_bytes()
            self.assertEqual(addon.sha(source_raw),'9da6a074134c55539bb8442010f26965906371743b502b445518bafdf400ed18')
            addon.extract(source_raw,root/'source',maximum=32*1024*1024);addon.extract(payload_raw,root/'payload',maximum=192*1024*1024);put_sdk(root)
            info=addon.document(addon.read(root/'source/distribution.json',128*1024))
            metadata={'nativeManifestSha256':info['nativeManifestSha256'],'sourceBaseTree':info['sourceBaseTree']}
            with patch.object(addon,'NATIVE_MANIFEST','0842e9b5b2158f76238e954310078c13910e018658a996a5802909dd6ac25d9c'):
                self.assertEqual(addon.validate_package(root,metadata)['nativeManifestSha256'],metadata['nativeManifestSha256'])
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

if __name__=='__main__':unittest.main()
