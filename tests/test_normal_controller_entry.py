"""Actual CLI/parser + original three owners on real temporary source files.

Only OS service/process/loaded-runtime observations are explicit local fixtures;
original source transactions, backups, physical refs and archive validation run.
No fixture activation is a live or public release qualification.
"""
import contextlib,copy,hashlib,importlib.util,json,os,sqlite3,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];D=ROOT/'addons/rootfs-graphics/functional-controller-default';ADDON=D.parent

def load(name,path):
 s=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
I=load('_normal_controller_actual_cli_cases',D/'install.py');B=load('_normal_controller_candidate_builder_cases',D/'build_release.py');O=load('_normal_controller_plain_observer_cases',D/'observe.py')
class Service:
 def __init__(self,active=True):self.active=active;self.pid=10 if active else 0;self.calls=[]
 def state(self):return {'ActiveState':'active'if self.active else'inactive','MainPID':str(self.pid),'UnitFileState':'disabled','ControlPID':'0','Job':''}
 def stop(self):self.calls.append('stop');self.active=False;self.pid=0
 def start(self):self.calls.append('start');self.active=True;self.pid=20
class Observed(O.Observer):
 def __init__(self,db,service):super().__init__(owner=os.getuid(),database=db,database_owner=os.getuid());self.service=service;self.loaded_calls=[]
 def capture(self,root,service):
  _,r=I.read(Path(root)/'script_host.py',os.getuid());return {'unit':service.state(),'database':self.database_rows(),'protected':r,'process':{'pid':service.pid,'startTicks':'fixture-'+str(service.pid)}if service.active else None}
 def loaded(self,root,service):
  self.loaded_calls.append(1);r=I.read(Path(root)/'device_scripts.py',os.getuid())[1];I.need(r['sha256']==I.AFTER,'fixture_loaded_source');return {'sourceRef':r,'process':{'pid':service.pid,'startTicks':'fixture-'+str(service.pid)},'fixtureOnlyNotRuntimeQualification':True}
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve();self.root.chmod(0o700);self.controller=self.root/'controller';self.controller.mkdir(mode=0o700);self.archive=self.root/'normal';self.db=self.root/'fleet.db'
  with contextlib.closing(sqlite3.connect(self.db))as db:
   db.executescript("CREATE TABLE jobs(id INTEGER,status TEXT);CREATE TABLE loops(id INTEGER);CREATE TABLE device_script_runs(id INTEGER,phase TEXT,is_current INTEGER,desired TEXT);CREATE TABLE device_script_shared(id INTEGER,enabled INTEGER);CREATE TABLE device_script_startup(id INTEGER);CREATE TABLE retained(id INTEGER,secret BLOB);");db.execute('INSERT INTO retained VALUES(1,?)',(b'private-kept',));db.commit()
  self.db.chmod(0o600);base=(ROOT/'tests/fixtures/controller-base-fc2dc143.py').read_bytes();self.assertEqual(I.sha(base),'fc2dc1437023dbb996efa0ab593c8dab30b36de220184967d94a8ce59e8c9b26');self.base=base;self.write(self.controller/'device_scripts.py',base,0o644);self.write(self.controller/'script_host.py',(ROOT/'qa/script_host.py').read_bytes(),0o755);self.service=Service();self.obs=Observed(self.db,self.service);self.generation=1
  self.actual_layers=I.layers
  def local_layers(payload,owner):
   rows=self.actual_layers(payload,owner);rows[3].process=lambda pid:{'pid':pid,'startTicks':self.generation}if pid==os.getpid()else None;return rows
  self.patches=[patch.object(I,'layers',side_effect=local_layers),patch.object(I,'identity',side_effect=lambda pid=None:{'pid':os.getpid(),'startTicks':str(self.generation)}if pid in(None,os.getpid())else None)]
  for p in self.patches:p.start();self.addCleanup(p.stop)
 def write(self,path,raw,mode=0o600):path.write_bytes(raw);path.chmod(mode)
 def call(self,mode='apply',fault=lambda phase:None,**kw):
  return I.operate(self.controller,self.archive,ADDON,self.obs,self.service,mode=mode,owner=os.getuid(),fault=fault,**kw)
 def test_fresh_actual_three_owner_chain_one_stop_restore_and_ready_after_loaded(self):
  before=self.obs.database_rows();v=self.call();self.assertTrue(v['controllerReady']);self.assertTrue(v['originalThreeOwnersExecuted']);self.assertEqual(self.service.calls,['stop','start']);self.assertEqual(I.sha((self.controller/'device_scripts.py').read_bytes()),I.AFTER);self.assertEqual(self.obs.database_rows(),before);self.assertEqual(self.service.state()['UnitFileState'],'disabled');self.assertEqual(len(self.obs.loaded_calls),1)
  for name in('original-maintenance-owner','original-sdk-owner','original-functional-owner'):self.assertTrue((self.archive/name).is_dir())
  self.assertEqual((self.archive/'before-device_scripts.py').read_bytes(),self.base);self.generation+=1;reused=self.call();self.assertTrue(reused['reused']);self.assertEqual(self.service.calls,['stop','start'])
 def test_systemd_inactive_with_lingering_old_generation_refuses_before_source_owners(self):
  old={'pid':10,'startTicks':'fixture-10'}
  def identity(pid=None):return old if pid==10 else{'pid':os.getpid(),'startTicks':str(self.generation)}
  with patch.object(I,'identity',side_effect=identity),self.assertRaisesRegex(RuntimeError,'current_controller_generation_still_alive'):self.call()
  self.assertEqual((self.controller/'device_scripts.py').read_bytes(),self.base);self.assertEqual(self.service.calls,['stop']);self.assertFalse((self.archive/'original-maintenance-owner').exists());self.assertEqual(self.obs.loaded_calls,[])
 def test_initially_stopped_remains_stopped_and_never_claims_loaded_ready(self):
  self.service=Service(False);self.obs=Observed(self.db,self.service);v=self.call();self.assertTrue(v['ok']);self.assertFalse(v['controllerReady']);self.assertEqual(self.service.calls,[]);self.assertEqual(self.obs.loaded_calls,[])
 def test_owned_historical_active_a386_now_inactive_is_checked_without_intermediate_start(self):
  base,tail,sdk,_=self.actual_layers(ADDON,os.getuid());ta=self.root/'historical-tail';sa=self.root/'historical-sdk';old_service=Service(True);base.operate(self.controller,ta,sa,mode='apply',restart=True,payload=ADDON/'controller-update',owner=os.getuid(),service=old_service,job_check=lambda:0);self.assertTrue(json.loads((sa/'operation.json').read_bytes())['wasActive']);self.assertEqual(I.sha((self.controller/'device_scripts.py').read_bytes()),I.BEFORE_PUBLIC)
  self.service=Service(False);self.obs=Observed(self.db,self.service);v=self.call(public_archives=(ta,sa));self.assertTrue(v['existingPublicTwoStageOnlyChecked']);self.assertFalse(v['originalThreeOwnersExecuted']);self.assertEqual(self.service.calls,[]);self.assertFalse(v['controllerReady'])
 def test_partial_known_owned_source_requires_explicit_closed_recovery_and_restores_base(self):
  def fault(phase):
   if phase=='third_owner_complete':raise RuntimeError('fixture known durable failure')
  with self.assertRaisesRegex(RuntimeError,'fixture known durable failure'):self.call(fault=fault)
  self.assertEqual(self.service.calls,['stop']);self.assertEqual(I.sha((self.controller/'device_scripts.py').read_bytes()),I.AFTER)
  with self.assertRaisesRegex(RuntimeError,'partial_requires_explicit_recovery'):self.call()
  with self.assertRaisesRegex(RuntimeError,'previous_outer_owner_still_active'):self.call('recover')
  self.generation+=1;v=self.call('recover');self.assertTrue(v['ok']);self.assertEqual((self.controller/'device_scripts.py').read_bytes(),self.base);self.assertEqual(self.service.calls,['stop','start']);self.assertFalse(v['controllerReady'])
 def test_rollback_checks_current_generation_not_only_original_initial_generation(self):
  self.call();self.generation+=1;prior=I.identity;active={'pid':20,'startTicks':'fixture-20'}
  def identity(pid=None):return active if pid==20 else prior(pid)
  with patch.object(I,'identity',side_effect=identity),self.assertRaisesRegex(RuntimeError,'current_controller_generation_still_alive'):self.call('rollback')
  self.assertEqual(I.sha((self.controller/'device_scripts.py').read_bytes()),I.AFTER);self.assertEqual(self.service.calls,['stop','start','stop']);self.assertEqual(json.loads((self.archive/'state.json').read_bytes())['completed'],['maintenance','sdk','functional'])
 def test_rollback_foreign_same_bytes_and_private565_refusals(self):
  self.call();self.generation+=1;v=self.call('rollback');self.assertTrue(v['ok']);self.assertEqual((self.controller/'device_scripts.py').read_bytes(),self.base)
  # A separate fresh owner with a privately derived source cannot enter public chain.
  self.archive=self.root/'private-refusal';public=(ADDON/'controller-update/functional/device_scripts.py').read_bytes();private=public[:33000]+b'\\n'+public[33000:];self.assertEqual(I.sha(private),I.PRIVATE565);self.write(self.controller/'device_scripts.py',private,0o644)
  with self.assertRaisesRegex(RuntimeError,'private565_requires_distinct_format_bridge'):self.call()
  self.assertFalse(self.archive.exists())
 def test_competing_archive_cannot_enter_source_chain_while_fixed_target_is_owned(self):
  seen=[];second=self.root/'competing-owner'
  def fault(phase):
   if phase=='two_original_owners_complete':
    before=I.read(self.controller/'device_scripts.py',os.getuid())[1]
    with self.assertRaises(BlockingIOError):I.operate(self.controller,second,ADDON,self.obs,self.service,owner=os.getuid())
    self.assertFalse((second/'intent.json').exists());self.assertEqual(I.read(self.controller/'device_scripts.py',os.getuid())[1],before);seen.append(phase)
  self.call(fault=fault);self.assertEqual(seen,['two_original_owners_complete']);self.assertEqual(self.service.calls,['stop','start'])
 def test_original_third_protected_tail_same_bytes_inode_cannot_be_adopted_on_reuse(self):
  self.call();tail=self.controller/'maintenance_tail.py';foreign=self.controller/'foreign-tail';self.write(foreign,tail.read_bytes(),0o644);os.replace(foreign,tail);self.generation+=1
  with self.assertRaisesRegex(RuntimeError,'physical_preimage_changed'):self.call()
  self.assertEqual(self.service.calls,['stop','start'])
 def test_foreign_same_bytes_inode_cannot_reuse_or_undo(self):
  self.call();source=self.controller/'device_scripts.py';foreign=self.controller/'foreign';self.write(foreign,source.read_bytes(),0o644);os.replace(foreign,source);self.generation+=1
  for mode in('apply','rollback'):
   with self.subTest(mode=mode),self.assertRaisesRegex(RuntimeError,'physical_reference_changed|foreign_same_bytes'):self.call(mode)
 def test_unowned_same_target_bytes_and_unknown_publication_window_are_not_adopted(self):
  target=(ADDON/'controller-update/functional/device_scripts.py').read_bytes();self.write(self.controller/'device_scripts.py',target,0o644)
  with self.assertRaisesRegex(RuntimeError,'new_owner_cannot_adopt_existing_aef'):self.call()
  self.assertEqual(self.service.calls,[])
  self.write(self.controller/'device_scripts.py',self.base,0o644);self.archive=self.root/'unknown-window';actual=I.layers
  def interrupted_layers(payload,owner):
   rows=actual(payload,owner);original=rows[0].operate
   def interrupted(*a,**kw):
    value=original(*a,**kw)
    if kw['mode']=='apply':raise RuntimeError('fixture crash before outer acknowledgement')
    return value
   rows[0].operate=interrupted;return rows
  with patch.object(I,'layers',side_effect=interrupted_layers):
   with self.assertRaisesRegex(RuntimeError,'fixture crash'):self.call()
  self.assertEqual(self.service.calls,['stop']);self.generation+=1
  with self.assertRaisesRegex(RuntimeError,'physical_reference_changed|foreign_same_bytes'):self.call('recover')
  self.assertEqual(self.service.calls,['stop'])
 def test_each_acknowledged_source_boundary_requires_explicit_undo_after_failure(self):
  # The test below uses distinct real source roots and original archives per
  # boundary. No helper auto-replays a failed source stage.
  for phase in('two_original_owners_complete','source_chain_applied','final_start_intent'):
   with self.subTest(phase=phase),tempfile.TemporaryDirectory()as tmp:
    saved=(self.controller,self.archive,self.service,self.obs);root=Path(tmp).resolve();controller=root/'controller';controller.mkdir(mode=0o700);self.write(controller/'device_scripts.py',self.base,0o644);self.write(controller/'script_host.py',(ROOT/'qa/script_host.py').read_bytes(),0o755);self.controller=controller;self.archive=root/'owned';self.service=Service();self.obs=Observed(self.db,self.service)
    def fault(p):
     if p==phase:raise RuntimeError('fixture acknowledged failure')
    try:
     with self.assertRaisesRegex(RuntimeError,'fixture acknowledged failure'):self.call(fault=fault)
     self.assertEqual(self.service.calls,['stop']);self.generation+=1;self.call('recover');self.assertEqual((controller/'device_scripts.py').read_bytes(),self.base);self.assertEqual(self.service.calls,['stop','start'])
    finally:self.controller,self.archive,self.service,self.obs=saved
 def test_actual_main_cli_extracts_original_archive_and_executes_all_three(self):
  m,raw,tools,payload=B.candidate();m.update(runtimeQualified=True,defaultActivation=True,qualification={'fixtureOnlyNotLive':'actual CLI constructor/lifecycle test'},actualLoadedControllerProof={'fixtureOnlyNotLive':'synthetic CLI proof'});raw=(json.dumps(m,sort_keys=True,indent=2)+'\n').encode();assets=self.root/'assets';assets.mkdir();self.write(assets/m['controllerArchive']['file'],payload);manifest=assets/'release.json';self.write(manifest,raw)
  v=I.main(['--manifest',str(manifest),'--manifest-sha256',I.sha(raw),'--asset-root',str(assets),'--controller-root',str(self.controller),'--archive',str(self.archive)],owner=os.getuid(),service=self.service,observer=self.obs);self.assertTrue(v['originalThreeOwnersExecuted']);self.assertEqual(self.service.calls,['stop','start']);self.assertTrue(v['controllerReady'])
 def test_candidate_cli_refuses_before_service_controls_and_package_hash_drift(self):
  m,raw,_,payload=B.candidate();assets=self.root/'assets';assets.mkdir();manifest=assets/'release.json';self.write(manifest,raw);args=['--manifest',str(manifest),'--manifest-sha256',I.sha(raw),'--asset-root',str(assets),'--controller-root',str(self.controller),'--archive',str(self.archive)]
  with self.assertRaisesRegex(RuntimeError,'candidate_not_activated'):I.main(args,owner=os.getuid(),service=self.service,observer=self.obs)
  self.assertEqual(self.service.calls,[]);self.assertFalse(self.archive.exists());self.write(assets/m['controllerArchive']['file'],payload+b'changed')
  with self.assertRaisesRegex(RuntimeError,'controller_archive_pin'):I.main(args+['--check'],owner=os.getuid(),service=self.service,observer=self.obs)
if __name__=='__main__':unittest.main()
