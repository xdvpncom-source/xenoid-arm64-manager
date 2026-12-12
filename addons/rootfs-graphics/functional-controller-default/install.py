#!/usr/bin/env python3
"""Normal public controller chain; original owners retain all source backups."""
import argparse
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

HERE = Path(__file__).resolve().parent
SCHEMA = 'dev.xenoid.normal-public-controller-owner/v1'
BEFORE_PUBLIC = 'a386a3f57359b60e0a123de0d134f519b5afafa1fb4cb8bc2dea657132feae8d'
AFTER = 'aef7c38cea98727e52234c137270b21c5acdf94fd23516d81907df9c42d5f8d6'
PRIVATE565 = '565fe2fdf0bdd4b63779c0cab27a0a2e3b7c13011c0a4412fc41822b738f49a7'
PINS = {'controller-update/install-controller-addon.py': ('ba5caf68c44485017ad59fc5b4d8bc2f2a592fdd70884091876b950b7b47c321',6388),
        'controller-update/functional/install-controller-functional-overlay.py': ('b346df871ea82f4ce14c751a62b4cbad6b7eef98c449c7fb8e172eb53e0df475',18814)}

def need(value, reason):
    if not value: raise RuntimeError('normal_controller_' + reason)
def sha(raw): return hashlib.sha256(raw).hexdigest()
def enc(value): return (json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode()
def stamp(s): return [s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]
def sync(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)
def read(path, owner=0, maximum=4*1024**2):
    path=Path(path);s=path.lstat();need(path.resolve(strict=True)==path and stat.S_ISREG(s.st_mode) and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022 and 0<=s.st_size<=maximum,'file_trust')
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb')as f:
        need(stamp(os.fstat(f.fileno()))==stamp(s),'opened_file_changed');raw=f.read(s.st_size+1);need(stamp(os.fstat(f.fileno()))==stamp(s)==stamp(path.lstat()),'file_changed')
    need(len(raw)==s.st_size,'file_length');return raw,{'path':str(path),'sha256':sha(raw),'bytes':len(raw),'full9':stamp(s)}
def checked(ref,owner=0):
    raw,r=read(ref['path'],owner);need(r==ref,'physical_reference_changed');return raw
def private(path,value,owner=0):
    raw=value if isinstance(value,bytes)else enc(value)
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),'wb')as f:f.write(raw);f.flush();os.fsync(f.fileno())
    sync(Path(path).parent);actual,ref=read(path,owner);need(actual==raw,'private_readback');return ref
def atomic(path,value):
    fd,name=tempfile.mkstemp(prefix='.normal-controller-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb')as f:f.write(enc(value));f.flush();os.fsync(f.fileno())
        os.replace(name,path);sync(path.parent)
    finally:
        if os.path.lexists(name):os.unlink(name)
def directory(path,owner=0,create=False):
    path=Path(path)
    if create and not os.path.lexists(path):
        directory(path.parent,owner);path.mkdir(mode=0o700);sync(path.parent)
    s=path.lstat();need(path.resolve(strict=True)==path and stat.S_ISDIR(s.st_mode)and s.st_uid==owner and not s.st_mode&0o022,'directory_trust');return path

def identity(pid=None):
    pid=os.getpid()if pid is None else pid
    try:raw=Path('/proc',str(pid),'stat').read_bytes()
    except FileNotFoundError:return None
    need(len(raw)<=8192,'process_bound');fields=raw[raw.rfind(b')')+2:].split();need(len(fields)>19,'process_shape')
    if fields[0]in(b'Z',b'X'):return None
    return {'pid':pid,'startTicks':fields[19].decode()}

def load(name,path,pin,owner=0):
    raw,_=read(path,owner);need((sha(raw),len(raw))==tuple(pin),'original_module_pin');spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);exec(compile(raw,str(path),'exec'),m.__dict__);return m

def layers(payload,owner=0):
    base=load('_normal_original_two_controller_owners',payload/'controller-update/install-controller-addon.py',PINS['controller-update/install-controller-addon.py'],owner)
    tail,sdk=base.load_layers(payload/'controller-update',owner)
    third=load('_normal_original_public_third_owner',payload/'controller-update/functional/install-controller-functional-overlay.py',PINS['controller-update/functional/install-controller-functional-overlay.py'],owner)
    need(base.FINAL==third.BEFORE==BEFORE_PUBLIC and third.AFTER==AFTER,'three_layer_lineage');return base,tail,sdk,third

def public_lineage(root,archives,tail,sdk,stack,owner):
    need(type(archives)in(tuple,list)and len(archives)==2,'owned_a386_requires_original_two_archives');refs=[]
    for path in map(Path,archives):
        directory(path,owner);lock=path/'operation.lock';_,r=read(lock,owner,1024);need(stat.S_IMODE(r['full9'][2])==0o600,'historical_owner_lock_mode');fd=os.open(lock,os.O_RDONLY|os.O_NOFOLLOW);stack.callback(os.close,fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);need(stamp(os.fstat(fd))==r['full9']and read(lock,owner,1024)[1]==r,'historical_owner_lock_changed');refs.append(r)
    t,tr=read(Path(archives[0])/'operation.json',owner);b,br=read(Path(archives[0])/'original-device_scripts.py',owner);tv=json.loads(t)
    need(tv['schema']=='dev.xenoid.controller-maintenance-tail-install/v1'and tv['target']==str(root)and tv['phase']=='applied'and tv['sourceSha256']==tail.SOURCE and tv['addonSha256']==tail.ADDON and tv['beforeSha256']in(tail.ORIGINAL,tail.OVERLAY)and sha(b)==tv['beforeSha256'],'owned_maintenance_lineage')
    r,rr=read(Path(archives[1])/'operation.json',owner);b,rb=read(Path(archives[1])/'original-device_scripts.py',owner);v=json.loads(r)
    need(v['schema']=='dev.xenoid.controller-overlay-install/v1'and v['target']==str(root/'device_scripts.py')and v['phase']=='applied'and v['beforeSha256']==sdk.BEFORE_SHA and v['afterSha256']==BEFORE_PUBLIC and sha(b)==sdk.BEFORE_SHA,'owned_sdk_lineage');need(sha(read(root/'maintenance_tail.py',owner)[0])==tail.ADDON,'historical_tail_payload');return refs+[tr,br,rr,rb]

def third_lineage(third,archive,current,owner):
    state=json.loads(read(Path(archive)/'state.json',owner)[0]);need(state['phase']=='applied'and state['currentRef']==current and third.process(state['actor']['pid'])!=state['actor'],'closed_owned_third_source');intent=json.loads(third.checked(state['intentRef'],owner))
    for r in intent['protected'].values():third.checked(r,owner)
    need(intent['schema']==third.SCHEMA and intent['beforeSha256']==BEFORE_PUBLIC and intent['afterSha256']==AFTER,'third_owner_intent');need(sha(third.checked(intent['beforeBackupRef'],owner))==BEFORE_PUBLIC,'third_physical_before_backup');third.checked(state['originalBackupRef'],owner);third.checked(state['originalJournalRef'],owner);third.checked(state['eventRef'],owner)

class HeldService:
    """Original owners see the actual inactive service; only outer owns control."""
    def __init__(self,service):self.service=service
    def state(self):
        row=self.service.state();need(row['ActiveState']=='inactive'and row['MainPID']=='0','service_not_held_inactive');return row
    def stop(self):self.state()  # Original failure cleanup may request an idempotent stop.
    def start(self):raise RuntimeError('normal_controller_intermediate_start_refused')

def release(raw,pin,*,check=False):
    need(sha(raw)==pin,'release_pin');v=json.loads(raw);need(v['schema']=='dev.xenoid.normal-public-controller-release/v1'and v['tag']=='rootfs-graphics-addon-v3'and v['target']==AFTER,'release_schema')
    need(check or(v['runtimeQualified']is True and v['defaultActivation']is True and type(v['qualification'])is dict and v['qualification']and type(v['actualLoadedControllerProof'])is dict and v['actualLoadedControllerProof']),'candidate_not_activated');return v

def operate(controller_root,archive,payload,observer,service,*,mode='apply',owner=0,fault=lambda phase:None,public_archives=None):
    """One fixed local public source chain. Production calls require release().

    Unknown crash windows are refused by exact physical refs, never adopted.
    Explicit recovery rolls back only journaled known source generations.
    """
    need(mode in('check','apply','rollback','recover'),'mode');root=Path(controller_root).resolve(strict=True);directory(root,owner);source=root/'device_scripts.py';raw,current=read(source,owner)
    need(current['sha256']!=PRIVATE565,'private565_requires_distinct_format_bridge')
    base,tail,sdk,third=layers(Path(payload),owner);allowed={tail.ORIGINAL,tail.OVERLAY,tail.SOURCE,BEFORE_PUBLIC,AFTER};need(current['sha256']in allowed,'unrecognized_source')
    if mode=='check':
        observed=observer.capture(root,service);return {'schema':SCHEMA,'ok':True,'check':True,'target':AFTER,'currentSourceRef':current,'controllerReady':False,'runtimeQualified':False,'runtimeControlsPerformed':False,'observation':observed}
    archive=Path(archive);need(archive.is_absolute(),'absolute_archive');directory(archive.parent,owner,create=True);directory(archive,owner,create=True)
    lock=os.open(archive/'normal.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600);history_locks=contextlib.ExitStack()
    try:
        z=os.fstat(lock);need(stat.S_ISREG(z.st_mode)and z.st_uid==owner and z.st_nlink==1 and stat.S_IMODE(z.st_mode)==0o600,'owner_lock');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        target_lock=root/'.normal-controller-entry.lock';target_fd=os.open(target_lock,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600);history_locks.callback(os.close,target_fd);z=os.fstat(target_fd)
        need(stat.S_ISREG(z.st_mode)and z.st_uid==owner and z.st_nlink==1 and stat.S_IMODE(z.st_mode)==0o600 and z.st_size==0,'target_lock_trust');sync(root);fcntl.flock(target_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        need(stamp(os.fstat(target_fd))==stamp(z)==stamp(target_lock.lstat())and target_lock.resolve(strict=True)==target_lock,'target_lock_changed');need(read(source,owner)[1]==current,'source_changed_while_acquiring_target')
        state_path=archive/'state.json';intent_path=archive/'intent.json'
        if state_path.exists():
            state=json.loads(read(state_path,owner)[0]);intent=json.loads(checked(state['intentRef'],owner));need(intent['schema']==SCHEMA and intent['root']==str(root)and intent['target']==AFTER and state['schema']==SCHEMA,'owned_scope');checked(state['currentRef'],owner);need(state['currentRef']==current,'foreign_same_bytes_or_metadata_changed');checked(intent['sourceBackupRef'],owner)
            for r in intent['historicalPublicOwnerRefs']:checked(r,owner)
            if 'databaseBackupRef'in state:need(read(state['databaseBackupRef']['path'],owner,512*1024**2)[1]==state['databaseBackupRef'],'database_backup_changed')
            if mode=='apply':
                need(state['phase']=='applied','partial_requires_explicit_recovery');need(identity(state['actor']['pid'])!=state['actor'],'previous_outer_owner_still_active');third_lineage(third,intent['thirdArchive'],current,owner);observer.compare(intent['preservation'],observer.capture(root,service));proof=observer.loaded(root,service)if intent['wasActive']else None
                need(not intent['wasActive']or proof['sourceRef']==current,'reused_loaded_source');return {'schema':SCHEMA,'ok':True,'reused':True,'sourceRef':current,'controllerReady':bool(proof),'loadedProof':proof,'ownedRollbackAvailable':True,'runtimeQualified':False}
            need(identity(state['actor']['pid'])!=state['actor'],'previous_outer_owner_still_active');need(mode=='rollback'and state['phase']=='applied'or mode=='recover'and state['phase']=='partial','explicit_recovery_phase')
        else:
            need(mode=='apply'and current['sha256']!=AFTER,'new_owner_cannot_adopt_existing_aef');need(not os.path.lexists(intent_path),'orphan_intent_requires_reconciliation')
            history=public_lineage(root,public_archives,tail,sdk,history_locks,owner)if current['sha256']==BEFORE_PUBLIC else[]
            before=observer.capture(root,service);observer.quiescent();need(before['unit']['ActiveState']in('active','inactive'),'stable_service_phase');was_active=before['unit']['ActiveState']=='active'
            backup=private(archive/'before-device_scripts.py',raw,owner)
            intent={'schema':SCHEMA,'root':str(root),'target':AFTER,'initialSourceRef':current,'sourceBackupRef':backup,'wasActive':was_active,'unitBefore':before['unit'],'preservation':before,'owner':identity(),'historicalPublicOwnerRefs':history,'tailArchive':str(archive/'original-maintenance-owner'),'sdkArchive':str(archive/'original-sdk-owner'),'thirdArchive':str(archive/'original-functional-owner')}
            # Starting at intermediate public sources needs their actual original
            # owners. No arbitrary same-byte source is silently adopted.
            need(current['sha256']in(tail.ORIGINAL,tail.OVERLAY,BEFORE_PUBLIC),'normal_chain_requires_public_base_or_a386')
            iref=private(intent_path,intent,owner);state={'schema':SCHEMA,'intentRef':iref,'actor':identity(),'phase':'prepared','currentRef':current,'completed':[]};atomic(state_path,state)
        def record(phase,**extra):
            state.update(phase=phase,actor=identity(),**extra);atomic(state_path,state);fault(phase)
        def unchanged():
            observer.compare(intent['preservation'],observer.capture(root,service),ignore_running=True);observer.quiescent()
            for r in intent['historicalPublicOwnerRefs']:checked(r,owner)
            need(Path(controller_root).resolve(strict=True)==root,'release_changed')
        def held():
            unchanged();row=service.state();need(row['ActiveState']=='inactive'and row['MainPID']=='0','service_not_inactive')
        try:
            action_before=observer.capture(root,service);action_process=action_before['process'];record('stopping',actionBefore=action_before)
            if action_before['unit']['ActiveState']=='active':service.stop()
            held()
            need(action_process is None or identity(action_process['pid'])!=action_process,'current_controller_generation_still_alive')
            previous=intent['preservation']['process']
            need(previous is None or identity(previous['pid'])!=previous,'previous_controller_generation_still_alive')
            if not os.path.lexists(archive/'fleet.sqlite3.before'):
                backup=observer.backup_database(archive/'fleet.sqlite3.before',owner=owner);record('database_backup_complete',databaseBackupRef=backup)
            else:need('databaseBackupRef'in state and read(state['databaseBackupRef']['path'],owner,512*1024**2)[1]==state['databaseBackupRef'],'orphan_or_changed_database_backup')
            hs=HeldService(service);jobs=lambda:(observer.quiescent()or 0)
            if mode=='apply':
                # Invoke the actual original coordinator (both original owners),
                # keeping its service inactive across the subsequent third owner.
                initial_public=intent['initialSourceRef']['sha256']==BEFORE_PUBLIC
                record('two_original_owners_intent');base.operate(Path(controller_root),Path(intent['tailArchive']),Path(intent['sdkArchive']),mode='check'if initial_public else'apply',restart=False,payload=Path(payload)/'controller-update',owner=owner,service=hs,job_check=jobs)
                now=read(source,owner)[1];need(now['sha256']==BEFORE_PUBLIC,'two_owners_did_not_reach_a386');record('two_original_owners_complete',currentRef=now,completed=[]if initial_public else['maintenance','sdk']);held()
                record('third_owner_intent');third.operate(Path(controller_root),Path(intent['thirdArchive']),mode='apply',restart=False,owner=owner,service=hs,job_check=jobs)
                now=read(source,owner)[1];need(now['sha256']==AFTER,'third_owner_did_not_reach_aef');record('third_owner_complete',currentRef=now,completed=state['completed']+['functional']);held()
                terminal='applied'
            else:
                # Only durable completed steps can be reversed. If a process
                # died between original publication and our acknowledgement,
                # currentRef differs and entry refused before this control path.
                for name,module,path in(('functional',third,intent['thirdArchive']),('sdk',sdk,intent['sdkArchive']),('maintenance',tail,intent['tailArchive'])):
                    if name not in state['completed']:continue
                    held();record('rollback_'+name+'_intent');kw={'mode':'rollback','restart':False,'owner':owner,'service':hs,'job_check':jobs}
                    if name=='maintenance':kw['payload_root']=Path(payload)/'controller-update/maintenance'
                    module.operate(Path(controller_root),Path(path),**kw);now=read(source,owner)[1];record('rollback_'+name+'_complete',currentRef=now,completed=[x for x in state['completed']if x!=name])
                need(read(source,owner)[0]==checked(intent['sourceBackupRef'],owner),'original_source_not_restored');terminal='rolled-back';held()
            record('source_chain_'+terminal);observer.compare(intent['preservation'],observer.capture(root,service),ignore_running=True)
            if intent['wasActive']:
                record('final_start_intent');service.start()
            observer.compare(intent['preservation'],observer.capture(root,service));proof=observer.loaded(root,service)if terminal=='applied'and intent['wasActive']else None
            need(not proof or(proof['sourceRef']==state['currentRef']and proof['process']!=intent['preservation']['process']and identity(intent['preservation']['process']['pid'])!=intent['preservation']['process']),'loaded_source_generation_changed')
            record(terminal);result={'schema':SCHEMA,'ok':True,'mode':mode,'owner':identity(),'sourceRef':state['currentRef'],'intentRef':state['intentRef'],'stateRef':read(state_path,owner)[1],'controllerReady':bool(proof),'loadedProof':proof,'originalRunningIntentRestored':True,'originalThreeOwnersExecuted':mode=='apply'and intent['initialSourceRef']['sha256']in(tail.ORIGINAL,tail.OVERLAY),'existingPublicTwoStageOnlyChecked':intent['initialSourceRef']['sha256']==BEFORE_PUBLIC,'ownedRollbackAvailable':True,'databaseRowsSdkFlagsIdentityGoogleOrDevicesChanged':False,'runtimeQualified':False,'publicDefaultActivatedByThisOperation':False,'unknownCrashWindowAutomaticallyAdopted':False}
            private(archive/('result-'+str(time.time_ns())+'.json'),result,owner);return result
        except BaseException:
            state.update(phase='partial',actor=identity());atomic(state_path,state);raise
    finally:history_locks.close();os.close(lock)

def main(argv=None,*,owner=0,service=None,observer=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--manifest',type=Path,required=True);p.add_argument('--manifest-sha256',required=True);p.add_argument('--asset-root',type=Path,required=True);p.add_argument('--controller-root',type=Path,default=Path('/opt/xenoid-fleet-panel/current'));p.add_argument('--archive',type=Path,default=Path('/var/lib/xenoid-controller-normal-v3')/AFTER);p.add_argument('--public-tail-archive',type=Path,default=Path('/var/lib/xenoid-fleet-control/controller-maintenance-tail')/'a24f20f790aa621eb0f2594b2aae393c68978d29a2b1b2c0919cb2626d8875bf'/'a49aace7d94a5af1711b39de7ce8f583ac3bc52b56a9b77cd6a10b1cc9e2f2ba');p.add_argument('--public-sdk-archive',type=Path,default=Path('/var/lib/xenoid-controller-sdk-overlay')/BEFORE_PUBLIC)
    g=p.add_mutually_exclusive_group();g.add_argument('--check',action='store_true');g.add_argument('--rollback',action='store_true');g.add_argument('--recover-owned',action='store_true');a=p.parse_args(argv);need(os.geteuid()==owner,'root_required');m=release(a.manifest.read_bytes(),a.manifest_sha256,check=a.check)
    for name,row in m['codeFiles'].items():need((sha((HERE/name).read_bytes()),(HERE/name).stat().st_size)==(row['sha256'],row['bytes']),'code_pin')
    raw=(a.asset_root/m['controllerArchive']['file']).read_bytes();need((sha(raw),len(raw))==(m['controllerArchive']['sha256'],m['controllerArchive']['bytes']),'controller_archive_pin')
    # The archive is the existing immutable controller payload; no old owner or
    # historical descriptor is rewritten to add this outer normal entry.
    import tarfile
    with tempfile.TemporaryDirectory(prefix='xenoid-controller-normal-')as tmp:
        payload=Path(tmp).resolve();rows=m['controllerFiles']
        with tarfile.open(fileobj=__import__('io').BytesIO(raw),mode='r:gz')as tar:
            members=tar.getmembers();need(len(members)==len(rows)and{r.name for r in members}==set(rows),'controller_archive_bom')
            for member in members:
                name=Path(member.name);row=rows[member.name];need(not name.is_absolute()and'..'not in name.parts and member.isfile()and member.size==row['bytes']and member.mode==int(row['mode'],8),'controller_archive_member');content=tar.extractfile(member).read(member.size+1);need((sha(content),len(content))==(row['sha256'],row['bytes']),'controller_archive_row');target=payload/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content);target.chmod(member.mode)
        if observer is None:
            obs=load('_normal_controller_plain_observer',HERE/'observe.py',(m['codeFiles']['observe.py']['sha256'],m['codeFiles']['observe.py']['bytes']),owner);observer=obs.Observer(owner=owner)
        service=service or observer.service
        return operate(a.controller_root,a.archive,payload,observer,service,mode='check'if a.check else'recover'if a.recover_owned else'rollback'if a.rollback else'apply',owner=owner,public_archives=(a.public_tail_archive,a.public_sdk_archive))
if __name__=='__main__':print(json.dumps(main(),sort_keys=True),flush=True)
