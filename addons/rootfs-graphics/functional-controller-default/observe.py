"""Bounded central-only preservation and actual normal Python loader proof."""
import base64,contextlib,hashlib,importlib.util,json,os,pwd,socket,sqlite3,stat,subprocess,sys,time
from pathlib import Path
AFTER='aef7c38cea98727e52234c137270b21c5acdf94fd23516d81907df9c42d5f8d6'
UNIT='xenoid-fleet-control.service'
FIELDS=('Id','LoadState','ActiveState','SubState','MainPID','ControlPID','FragmentPath','DropInPaths','UnitFileState','WorkingDirectory','Job','User','Group')
PINS={'script_host.py':'e6e3980c8d91179b0c10fcb3caf6f9629d531e1d7100b81c7eced5f6b7ddad6f','controller.py':'1d5ef27369d4020a68de9cf934d6283226b423d9b91a8c788fbf4667b64e025c','control_wire.py':'af1f97016c7df38160295d954114266e05488ea1664507facf9adbcd4403bdc6'}
def need(v,c):
 if not v:raise RuntimeError('normal_controller_observation_'+c)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def enc(v):return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def stamp(s):return[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]
def read(path,owner=0,maximum=4*1024**2):
 path=Path(path);s=path.lstat();need(path.resolve(strict=True)==path and stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022 and 0<=s.st_size<=maximum,'file_trust')
 with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb')as f:
  need(stamp(os.fstat(f.fileno()))==stamp(s),'opened_file_changed');raw=f.read(s.st_size+1);need(stamp(os.fstat(f.fileno()))==stamp(s)==stamp(path.lstat()),'file_changed')
 need(len(raw)==s.st_size,'file_length');return raw,{'path':str(path),'sha256':sha(raw),'bytes':len(raw),'full9':stamp(s)}
def process(pid):
 try:raw=Path('/proc',str(pid),'stat').read_bytes()
 except FileNotFoundError:return None
 need(len(raw)<=8192,'process_bound');f=raw[raw.rfind(b')')+2:].split();need(len(f)>19,'process_shape')
 return None if f[0]in(b'Z',b'X')else{'pid':pid,'startTicks':f[19].decode()}
class Service:
 def state(self):
  p=subprocess.run(['systemctl','show',UNIT,'--property='+','.join(FIELDS)],capture_output=True,timeout=20,check=False);need(p.returncode==0 and not p.stderr and len(p.stdout)<=65536,'unit_read');v=dict(s.split('=',1)for s in p.stdout.decode().splitlines());need(set(v)==set(FIELDS)and v['Id']==UNIT and v['LoadState']=='loaded'and v['ControlPID']=='0'and v['Job']in('','0')and v['UnitFileState']in('enabled','disabled'),'unit_shape_or_pending');return v
 def stop(self):
  p=subprocess.run(['systemctl','stop',UNIT],capture_output=True,timeout=90,check=False);need(p.returncode==0,'stop_failed');u=self.state();need(u['ActiveState']=='inactive'and u['MainPID']=='0','stop_not_closed')
 def start(self):
  p=subprocess.run(['systemctl','start',UNIT],capture_output=True,timeout=90,check=False);need(p.returncode==0,'start_failed');need(self.state()['ActiveState']=='active','start_not_active')
@contextlib.contextmanager
def readonly(path):
 with contextlib.closing(sqlite3.connect(Path(path).as_uri()+'?mode=ro',uri=True,timeout=10))as db:
  db.execute('PRAGMA query_only=ON');db.execute('BEGIN');yield db
class Observer:
 def __init__(self,*,owner=0,database=Path('/var/lib/xenoid-fleet-control/fleet.sqlite3'),database_owner=None):self.owner=owner;self.database=Path(database);self.service=Service();self.database_owner=database_owner
 def database_uid(self):
  # Root-owned code and a service-owned SQLite DB are different trust scopes.
  # Production binds the data owner to the configured immutable unit User.
  if self.database_owner is not None:return self.database_owner
  user=self.service.state()['User'];need(type(user)is str,'unit_user')
  return 0 if not user else int(user)if user.isdecimal()else pwd.getpwnam(user).pw_uid
 def database_identity(self):
  s=self.database.lstat();need(self.database.resolve(strict=True)==self.database and stat.S_ISREG(s.st_mode)and s.st_uid==self.database_uid()and s.st_nlink==1 and not s.st_mode&0o077 and s.st_size<=512*1024**2,'database_trust');return s
 def quiescent(self):
  self.database_identity()
  with readonly(self.database)as db:
   checks=("SELECT count(*) FROM jobs WHERE status IN ('queued','running')","SELECT count(*) FROM loops","SELECT count(*) FROM device_script_runs WHERE phase IS NULL OR phase<>'done'","SELECT count(*) FROM device_script_shared WHERE enabled<>0","SELECT count(*) FROM device_script_startup")
   need(all(db.execute(q).fetchone()[0]==0 for q in checks),'jobs_or_sdk_startup_intent_active')
  return 0
 def database_rows(self):
  s=self.database_identity();out={};total=0
  with readonly(self.database)as db:
   tables=db.execute("SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name").fetchall();need(1<=len(tables)<=128,'table_count')
   for name,schema in tables:
    need(type(name)is str and name.replace('_','').isalnum()and type(schema)is str,'table_name');h=hashlib.sha256();h.update(enc({'schema':schema}));columns=[r[1]for r in db.execute('PRAGMA table_info("'+name+'")')];need(columns,'table_columns');order=','.join('"'+c.replace('"','""')+'"'for c in columns);cursor=db.execute('SELECT * FROM "'+name+'" ORDER BY '+order);h.update(enc([r[0]for r in cursor.description]));count=0
    for row in cursor:
     raw=enc([{'bytesBase64':base64.b64encode(v).decode()}if isinstance(v,bytes)else v for v in row]);count+=1;total+=len(raw);need(count<=1000000 and total<=512*1024**2,'logical_rows_bound');h.update(len(raw).to_bytes(8,'big'));h.update(raw)
    out[name]={'rows':count,'schemaAndAllRowsSha256':h.hexdigest()}
  a=self.database.lstat();need(stamp(a)[:6]==stamp(s)[:6],'database_identity_changed');return {'path':str(self.database),'stableFileIdentity':stamp(s)[:6],'tables':out}
 def capture(self,root,service):
  root=Path(root);before=service.state();protected={}
  for n,pin in PINS.items():
   _,r=read(root/n,self.owner);need(r['sha256']==pin,'protected_public_source');protected[n]=r
  refs=[read(p,self.owner,65536)[1]for p in[before['FragmentPath'],*before['DropInPaths'].split()]];rows=self.database_rows();self.quiescent();after=service.state();need(before==after,'service_changed_during_capture');pid=int(after['MainPID']);gen=process(pid)if pid else None;need(after['ActiveState']in('active','inactive')and bool(gen)==(after['ActiveState']=='active'),'service_process_phase')
  if pid:
   status=Path('/proc',str(pid),'status').read_text();need(len(status)<=65536,'process_status_bound');uids=next(line.split()[1:]for line in status.splitlines()if line.startswith('Uid:'));need(len(uids)==4 and all(int(v)==self.database_uid()for v in uids),'process_unit_user_mismatch')
  return {'unit':after,'unitConfigurationRefs':refs,'protectedSourceRefs':protected,'database':rows,'process':gen,'remoteSdkNativeGuestOrIdentityHooksCalled':False}
 def compare(self,before,after,*,ignore_running=False):
  def projected(v):
   v=json.loads(json.dumps(v));v.pop('process',None)
   for k in('MainPID','SubState','ControlPID','Job'):v['unit'].pop(k,None)
   if ignore_running:v['unit'].pop('ActiveState',None)
   return v
  need(projected(before)==projected(after),'preservation_changed')
 def backup_database(self,path,*,owner=0):
  need(owner==self.owner,'backup_owner');before=self.database_identity();path=Path(path);fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600);os.close(fd)
  with readonly(self.database)as source,contextlib.closing(sqlite3.connect(path))as target:source.backup(target);need(target.execute('PRAGMA quick_check').fetchall()==[('ok',)],'backup_integrity');target.commit()
  fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
  try:os.fsync(fd)
  finally:os.close(fd)
  fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
  try:os.fsync(fd)
  finally:os.close(fd)
  need(stamp(self.database_identity())[:6]==stamp(before)[:6],'backup_source_identity_changed');return read(path,self.owner,512*1024**2)[1]
 def loaded(self,root,service):
  root=Path(root);unit=service.state();need(unit['ActiveState']=='active'and int(unit['MainPID'])>1,'loaded_service_inactive');pid=int(unit['MainPID']);generation=process(pid);need(generation is not None,'loaded_process_absent');proc=Path('/proc',str(pid));args=(proc/'cmdline').read_bytes();need(len(args)<=8192,'cmdline_bound');words=args.split(b'\0');need(len(words)==3 and words[-1]==b'','exact_controller_arguments');interpreter=Path(os.fsdecode(words[0]));entry=Path(os.fsdecode(words[1]));need(entry.resolve(strict=True)==root/'controller.py'and interpreter.parent.parent.resolve(strict=True)==root/'venv'and(proc/'cwd').resolve(strict=True)==root and(proc/'exe').resolve(strict=True)==interpreter.resolve(strict=True),'exact_controller_process');raw,ref=read(root/'device_scripts.py',self.owner);need(ref['sha256']==AFTER,'final_aef_not_installed')
  # The same interpreter that owns the actual service checks its own normal
  # Python-cache semantics; no imported Native or controller module is executed.
  helper='''import importlib.util,json,marshal,os,pathlib,stat,types,hashlib,sys
owner=int(sys.argv[2])
def stamp(s):return[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]
def fixed(p):
 s=p.lstat();assert p.resolve(strict=True)==p and stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022 and s.st_size<=4194304
 with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),'rb')as f:
  assert stamp(os.fstat(f.fileno()))==stamp(s);raw=f.read(s.st_size+1);assert stamp(os.fstat(f.fileno()))==stamp(s)==stamp(p.lstat())
 assert len(raw)==s.st_size;return raw,{'path':str(p),'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'full9':stamp(s)}
p=pathlib.Path(sys.argv[1]);raw,source=fixed(p);c=pathlib.Path(importlib.util.cache_from_source(str(p)));out={'sourceRef':source,'sourceSha256':source['sha256'],'cachePresent':os.path.lexists(c)}
if os.path.lexists(c):
 b,r=fixed(c);assert len(b)>=16 and b[:4]==importlib.util.MAGIC_NUMBER;flags=int.from_bytes(b[4:8],'little');assert flags in(0,1,3)
 valid=((int.from_bytes(b[8:12],'little')==(p.stat().st_mtime_ns//10**9)&0xffffffff and int.from_bytes(b[12:16],'little')==len(raw)&0xffffffff)if flags==0 else b[8:16]==importlib.util.source_hash(raw)if flags==3 else True)
 if valid:
  code=marshal.loads(b[16:]);assert type(code)is types.CodeType and any(code==compile(raw,code.co_filename,'exec',optimize=o)for o in(0,1,2))
 out.update(cacheAcceptedByNormalLoader=valid,acceptedCacheEqualsExactSource=valid,staleCacheRejectedAndExactSourceCompiled=not valid,cacheRef=r)
else:out['compilesExactSource']=True
print(json.dumps(out,sort_keys=True))
'''
  answer=subprocess.run([str(interpreter),'-B','-c',helper,str(root/'device_scripts.py'),str(self.owner)],capture_output=True,timeout=20,check=False);need(answer.returncode==0 and not answer.stderr and len(answer.stdout)<=16384,'same_interpreter_cache_proof');cache=json.loads(answer.stdout);need(cache['sourceRef']==ref and cache['sourceSha256']==AFTER,'cache_source')
  if cache['cachePresent']:need(read(cache['cacheRef']['path'],self.owner)[1]==cache['cacheRef'],'cache_full9_changed')
  wire,wr=read(root/'control_wire.py',self.owner);need(wr['sha256']==PINS['control_wire.py'],'wire_pin');m=type(sys)('_normal_controller_status_wire');m.__file__=str(root/'control_wire.py');exec(compile(wire,m.__file__,'exec'),m.__dict__);status=None
  for _ in range(30):
   try:
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)as connection:
     connection.settimeout(3);connection.connect(m.DEFAULT_SOCKET);m.transmit(connection,m.encode({'method':'status','parameters':{}}),m.REQUEST_LIMIT);v=m.read_answer(connection)
    result=v.get('result');need(v.get('type')is None and type(result)is dict and result.get('controller')=='running'and result.get('active_jobs')==0 and type(result.get('hosts'))is int,'status_not_ready');status=result;break
   except(OSError,m.ControlError):time.sleep(.5)
  need(status is not None,'status_unavailable');need(process(pid)==generation and service.state()==unit and read(root/'device_scripts.py',self.owner)[1]==ref,'loaded_generation_or_source_changed');return {'sourceRef':ref,'process':generation,'unit':unit,'entryRef':read(root/'controller.py',self.owner)[1],'wireRef':wr,'cache':cache,'status':status,'actualFreshRead':True,'hardwareOrFleetRuntimeQualificationClaimed':False}
