"""Real SQLite/cache files; no service, socket, Native or remote controls."""
import ast,contextlib,copy,importlib.util,json,os,py_compile,sqlite3,subprocess,sys,tempfile,types,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];D=ROOT/'addons/rootfs-graphics/functional-controller-default'
s=importlib.util.spec_from_file_location('_normal_controller_observation_cases',D/'observe.py');O=importlib.util.module_from_spec(s);s.loader.exec_module(O)
def database(path):
 with contextlib.closing(sqlite3.connect(path))as db:
  db.executescript("CREATE TABLE jobs(id INTEGER,status TEXT);CREATE TABLE loops(id INTEGER);CREATE TABLE device_script_runs(id INTEGER,phase TEXT,is_current INTEGER,desired TEXT);CREATE TABLE device_script_shared(id INTEGER,enabled INTEGER);CREATE TABLE device_script_startup(id INTEGER);CREATE TABLE retained(id INTEGER,secret BLOB);")
  db.execute('INSERT INTO retained VALUES(1,?)',(b'private-value-never-returned',));db.execute('CREATE TABLE generated(id INTEGER PRIMARY KEY AUTOINCREMENT,value TEXT)');db.execute("INSERT INTO generated(value)VALUES('preserve sequence')");db.commit()
 path.chmod(0o600)
class Tests(unittest.TestCase):
 def test_all_logical_rows_and_sdk_flags_preserved_and_real_consistent_backup(self):
  with tempfile.TemporaryDirectory()as tmp:
   root=Path(tmp).resolve();db=root/'fleet.sqlite3';database(db);v=O.Observer(owner=os.getuid(),database=db,database_owner=os.getuid());before=v.database_rows();self.assertEqual(v.quiescent(),0);self.assertIn('sqlite_sequence',before['tables']);ref=v.backup_database(root/'backup.db',owner=os.getuid());self.assertEqual(ref['bytes'],db.stat().st_size)
   with contextlib.closing(sqlite3.connect(root/'backup.db'))as copydb:self.assertEqual(copydb.execute('SELECT secret FROM retained').fetchone()[0],b'private-value-never-returned')
   self.assertNotIn('private-value',json.dumps(before));self.assertEqual(v.database_rows(),before)
   with contextlib.closing(sqlite3.connect(db))as live:live.execute('UPDATE retained SET secret=?',(b'changed',));live.commit()
   self.assertNotEqual(v.database_rows(),before)
   with self.assertRaises(FileExistsError):v.backup_database(root/'backup.db',owner=os.getuid())
 def test_active_job_loop_shared_startup_or_run_intent_refuses_without_rewrite(self):
  statements=("INSERT INTO device_script_runs VALUES(1,NULL,1,'run')","INSERT INTO jobs VALUES(1,'queued')","INSERT INTO loops VALUES(1)","INSERT INTO device_script_runs VALUES(1,'new',1,'run')","INSERT INTO device_script_shared VALUES(1,1)","INSERT INTO device_script_startup VALUES(1)")
  for statement in statements:
   with self.subTest(statement=statement),tempfile.TemporaryDirectory()as tmp:
    db=Path(tmp).resolve()/'fleet.sqlite3';database(db);v=O.Observer(owner=os.getuid(),database=db,database_owner=os.getuid())
    with contextlib.closing(sqlite3.connect(db))as d:d.execute(statement);d.commit()
    before=v.database_rows()
    with self.assertRaisesRegex(RuntimeError,'jobs_or_sdk_startup_intent_active'):v.quiescent()
    self.assertEqual(v.database_rows(),before)
 def test_service_owned_database_is_bound_to_unit_user_not_source_owner(self):
  with tempfile.TemporaryDirectory()as tmp:
   db=Path(tmp).resolve()/'fleet.sqlite3';database(db);v=O.Observer(owner=0,database=db);v.service=types.SimpleNamespace(state=lambda:{'User':str(os.getuid())});self.assertEqual(v.database_rows()['stableFileIdentity'][3],os.getuid());self.assertEqual(v.owner,0);v.service=types.SimpleNamespace(state=lambda:{'User':str(os.getuid()+1)})
   with self.assertRaisesRegex(RuntimeError,'database_trust'):v.database_rows()
 def test_terminal_current_desired_run_matches_original_scheduler_and_stays_unchanged(self):
  with tempfile.TemporaryDirectory()as tmp:
   db=Path(tmp).resolve()/'fleet.sqlite3';database(db)
   with contextlib.closing(sqlite3.connect(db))as d:
    d.execute('ALTER TABLE device_script_runs ADD COLUMN host_id INTEGER');d.execute('ALTER TABLE device_script_runs ADD COLUMN device_id INTEGER');d.execute("INSERT INTO device_script_runs VALUES(1,'done',1,'run',1,1)");d.commit()
   v=O.Observer(owner=os.getuid(),database=db,database_owner=os.getuid());before=v.database_rows();self.assertEqual(v.quiescent(),0);source=(D.parent/'controller-update/functional/device_scripts.py').read_bytes();self.assertEqual(O.sha(source),O.AFTER);query=next(n.value for n in ast.walk(ast.parse(source))if isinstance(n,ast.Constant)and isinstance(n.value,str)and n.value.startswith('SELECT * FROM device_script_runs r WHERE host_id=? AND phase<>'))
   with contextlib.closing(sqlite3.connect(db))as d:self.assertEqual(d.execute(query,(1,)).fetchall(),[])
   self.assertEqual(v.database_rows(),before)
 def test_comparison_allows_only_running_process_change_and_preserves_flags_and_rows(self):
  v=O.Observer(owner=os.getuid());a={'unit':{'ActiveState':'active','MainPID':'10','SubState':'running','ControlPID':'0','Job':'','UnitFileState':'disabled'},'process':{'pid':10},'database':{'allRows':'same'},'protectedSourceRefs':[{'full9':[1,2]}]};b=copy.deepcopy(a);b['unit']['MainPID']='20';b['process']={'pid':20};v.compare(a,b);b['unit']['ActiveState']='inactive';v.compare(a,b,ignore_running=True)
  with self.assertRaisesRegex(RuntimeError,'preservation_changed'):v.compare(a,b)
  for key in('database','protectedSourceRefs'):
   bad=copy.deepcopy(a);bad[key]='changed'
   with self.assertRaisesRegex(RuntimeError,'preservation_changed'):v.compare(a,bad,ignore_running=True)
  bad=copy.deepcopy(a);bad['unit']['UnitFileState']='enabled'
  with self.assertRaisesRegex(RuntimeError,'preservation_changed'):v.compare(a,bad,ignore_running=True)
 def cache_helper(self):
  tree=ast.parse((D/'observe.py').read_bytes());cl=next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name=='Observer');fn=next(n for n in cl.body if isinstance(n,ast.FunctionDef)and n.name=='loaded');return next(ast.literal_eval(n.value)for n in fn.body if isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id=='helper'for t in n.targets))
 def test_actual_interpreter_cache_proof_correct_stale_and_wrong_unchecked_code(self):
  helper=self.cache_helper()
  with tempfile.TemporaryDirectory()as tmp:
   p=Path(tmp).resolve()/'device_scripts.py';p.write_bytes(b'value=1\n');p.chmod(0o644)
   def run():return subprocess.run([sys.executable,'-B','-c',helper,str(p),str(os.getuid())],capture_output=True,check=False)
   answer=run();self.assertEqual(answer.returncode,0,answer.stderr);self.assertTrue(json.loads(answer.stdout)['compilesExactSource'])
   cp=Path(py_compile.compile(str(p),doraise=True));cp.chmod(0o644);answer=run();self.assertEqual(answer.returncode,0,answer.stderr);v=json.loads(answer.stdout);self.assertTrue(v['acceptedCacheEqualsExactSource']);self.assertEqual(v['cacheRef'],O.read(cp,os.getuid())[1]);self.assertEqual(v['sourceRef'],O.read(p,os.getuid())[1])
   p.write_bytes(b'value=12345\n');answer=run();self.assertEqual(answer.returncode,0,answer.stderr);self.assertTrue(json.loads(answer.stdout)['staleCacheRejectedAndExactSourceCompiled'])
   py_compile.compile(str(p),doraise=True,invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH);p.write_bytes(b'value=99999\n');self.assertNotEqual(run().returncode,0)
 def test_loaded_inactive_refuses_before_process_or_cache_read(self):
  v=O.Observer(owner=os.getuid());service=types.SimpleNamespace(state=lambda:{'ActiveState':'inactive','MainPID':'0'})
  with self.assertRaisesRegex(RuntimeError,'loaded_service_inactive'):v.loaded(Path('/not-accessed'),service)
if __name__=='__main__':unittest.main()
