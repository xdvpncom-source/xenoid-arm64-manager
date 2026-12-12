"""Frozen source snapshots and legacy CLI dispatch, no host/device operations."""
import copy,hashlib,importlib.util,io,json,os,sys,tarfile,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];ADDON=ROOT/'addons/rootfs-graphics';DIST=ADDON/'functional-source'
def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
B=load('_public_functional_distribution',DIST/'build_distribution.py')
class Tests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.outputs=B.build_archives()
 def extract(self,raw,root):
  with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz')as t:
   names=set()
   for m in t.getmembers():
    self.assertTrue(m.isfile());self.assertNotIn(m.name,names);names.add(m.name);self.assertEqual(m.uid,0);self.assertEqual(m.gid,0);self.assertEqual(m.mtime,0);relative=B.relative(m.name);p=root/relative;p.parent.mkdir(parents=True,exist_ok=True);data=t.extractfile(m).read();self.assertFalse(data.startswith(b'\x7fELF'));self.assertNotIn(b'\x00',data);p.write_bytes(data);p.chmod(m.mode)
 def test_all_three_archives_are_original_full_a99_bundles_and_deterministic(self):
  self.assertEqual(self.outputs,B.build_archives());owner=load('_exact_original_a99_distribution',ADDON/'nativebundle/apply.py');self.assertEqual(hashlib.sha256((ADDON/'nativebundle/apply.py').read_bytes()).hexdigest(),B.OWNER)
  for family,(native,sdk,count)in B.FAMILIES.items():
   with self.subTest(family=family),tempfile.TemporaryDirectory()as tmp:
    root=Path(tmp).resolve();self.extract(self.outputs['xenoid-functional-source-'+native+'.tar.gz'],root);m=owner.load_bundle(root/'nativebundle',native);self.assertEqual(len(m['files']),count);self.assertEqual(B.sha((root/'sdk-manifest.json').read_bytes()),sdk);s=json.loads((root/'sdk-manifest.json').read_bytes());self.assertEqual(s['nativeManifestSha256'],native);self.assertEqual(s['afterSha256'],B.WORKER);self.assertFalse(any(p.suffix in('.so','.apk')for p in root.rglob('*')if p.is_file()));self.assertEqual(json.loads((root/'nativebundle/source/data/graphics/rootfs-patch.json').read_bytes())['id'],'a9d7f42ae65e747e87ce3d9f52482891e9c2c8d69f37340b808db8c687f24dfa')
 def sdk_module(self):
  registry=load('_functional_registry_for_default_dispatch',ADDON/'sdk-compat/overlay_registry_v3.py')
  with patch.dict(sys.modules,{'overlay_registry_v3':registry}):return load('_functional_sdk_with_public_default',ADDON/'sdk-compat/install-sdk-compat.py')
 def test_cli_uses_exact_legacy_public_prefix_and_typed_api_loads_full_registry(self):
  sdk=self.sdk_module();self.assertEqual((sdk.registry.SDK_NATIVE,sdk.registry.SDK_MANIFEST),(B.BASE_NATIVE,B.BASE_SDK));calls=[]
  with patch.object(sys,'argv',['install-sdk-compat.py','--manifest-sha256',B.BASE_SDK,'--package','/declared','--check']),patch.object(sdk.os,'geteuid',return_value=0),patch.object(sdk,'operate',side_effect=lambda *a,**k:calls.append((a,k))or{'ok':True}),patch('builtins.print'):
   sdk.main()
  self.assertEqual(len(calls),1);self.assertEqual(calls[0][1]['mode'],'check')
  registry,transition,raw=sdk.functional_source_modules(owner=os.geteuid());self.assertEqual(registry.family(B.FAMILIES['compatible128'][1])['native'],B.FAMILIES['compatible128'][0]);self.assertEqual(B.sha(raw),'96dba76be9b2dccdaaf7bc20a0e74a12c66181fe8f2481f170c86bee9e42ee5e')
  for unknown in('a'*64,'341f369733c5bd0e6a301386c43d85484b834c18efc11fa9b29d7cfc380e86bf'):
   with patch.object(sys,'argv',['install-sdk-compat.py','--manifest-sha256',unknown,'--package','/absent','--check']),patch.object(sdk.os,'geteuid',return_value=0):
    with self.assertRaisesRegex(RuntimeError,'sdk_root_or_manifest_pin'):sdk.main()
 def test_public_default_archive_and_transitive_pins_remain_explicitly_held(self):
  report=B.report(self.outputs);self.assertTrue(report['defaultSourceArchivePinMatchesInstaller']);self.assertTrue(report['legacy113Sdk7e99Canonical25Preserved']);self.assertTrue(report['controllerArchiveSourceCoherent']);self.assertFalse(report['controllerRuntimeMigrationQualified']);self.assertIsNone(report['controllerActualLoadedRouteProof']);self.assertIsNone(report['releaseBinding']);self.assertIsNone(report['descriptorActivation']);self.assertIsNone(report['runtimeQualification']);self.assertEqual(len(report['archives']),6)
  frozen={'xenoid-rootfs-graphics-source.tar.gz':'b9a922a33a9eb50c261180d7062f6b972984016af9c4b3518741d3e419e3127e','xenoid-manager-sdk-compat.tar.gz':'aa2fa60759ebeac77c99c59e1ba8572bbeee4b9a35e2f47df9cf252323fa88bf','xenoid-functional-source-'+B.FAMILIES['compatible128'][0]+'.tar.gz':'c93edea810239eddb525b4e3b4f0a73bd3592a5bef61d2ae4b2c000c3748fef1'}
  self.assertEqual({name:report['archives'][name]['sha256']for name in frozen},frozen)
  with tempfile.TemporaryDirectory()as tmp:
   root=Path(tmp).resolve();self.extract(self.outputs['xenoid-rootfs-graphics-source.tar.gz'],root);m=json.loads((root/'nativebundle/manifest.json').read_bytes());self.assertEqual(B.sha((root/'nativebundle/manifest.json').read_bytes()),B.BASE_NATIVE);self.assertEqual(len(m['files']),113);self.assertEqual(B.sha((root/'nativebundle/source/data/graphics/rootfs-patch.json').read_bytes()),B.CANONICAL25)
 def test_original_typed_modules_load_and_functional_cli_cannot_bypass_guards(self):
  source=load('_functional_source_public_api',ADDON/'install-source.py');sdk,registry,transition,owner=source.functional_source_modules(owner=os.geteuid());self.assertEqual(B.sha((ADDON/'sdk-compat/source_transition.py').read_bytes()),'50283ae3f4b792070347d4ef360926b0f294a6e6b13f938329c12dff9b5fdfbf');self.assertEqual(registry.family(B.FAMILIES['compatible128'][1])['native'],B.FAMILIES['compatible128'][0])
  with patch.object(sys,'argv',['install-source.py','--upstream','/absent','--manifest-sha256',B.FAMILIES['compatible128'][0],'--check']):
   with self.assertRaisesRegex(RuntimeError,'functional_source_requires_explicit_typed_api'):source.main()
  with self.assertRaisesRegex(RuntimeError,'caller_guards_required'):source.promote_registered_source('/absent','/absent',b'',b'',{},b'','/absent',assert_quiescent=None,assert_preserved=None)
 def test_alias_or_changed_source_is_refused_and_writer_never_overwrites(self):
  with tempfile.TemporaryDirectory()as tmp:
   root=Path(tmp).resolve();p=root/'source';p.write_bytes(b'changed');alias=root/'alias';alias.symlink_to(p)
   with self.assertRaisesRegex(ValueError,'ordinary_bounded_source'):B.read(alias)
   with self.assertRaisesRegex(ValueError,'source_pin'):B.pinned(p,'a'*64)
   with self.assertRaisesRegex(ValueError,'output_must_be_new'):B.write(root)
if __name__=='__main__':unittest.main()
