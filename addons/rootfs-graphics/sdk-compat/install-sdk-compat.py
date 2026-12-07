#!/usr/bin/env python3
"""Optional worker SDKcompatibility: exact source+registry transaction, no restarts."""
import argparse,fcntl,hashlib,json,os,re,stat,subprocess
from pathlib import Path
import overlay_registry_v3 as registry
IDENTITY_OWNER='23df019e4699d8687401858bf38f4629794637bcc84fb46697f1f6c8d71e7bf3'
SCHEMA='dev.xenoid.manager-sdk-compat-operation/v1'
def active_readers():
 result=subprocess.run(['systemctl','list-units','--all','--output=json','--no-pager'],capture_output=True,text=True,check=True,timeout=20)
 return [r['unit']for r in json.loads(result.stdout)if r.get('active')in{'active','activating','deactivating','reloading'}and(r.get('unit','').startswith(('xenoid-panel-script@','xenoid-script-sandbox-','xenoid-saved-recovery-'))or r.get('unit')in{'xenoid-qa-graphics.service','xenoid-qa-resources.service','xenoid-qa-graphics.timer','xenoid-qa-resources.timer'})]
def immutable(path,raw,*,owner):
 if os.path.lexists(path):
  existing,mode=registry.regular(path,owner=owner);registry.need(existing==raw and mode==0o600,'sdk_archive_changed')
 else:
  with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),'wb')as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
  registry.sync(path.parent)
def encoded(value):return(json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode()
def private(directory,*,owner):
 registry.directory(directory,owner=owner);registry.need(directory.resolve()==directory and stat.S_IMODE(directory.lstat().st_mode)==0o700,'sdk_archive_directory_untrusted')
def checked_event(archive,record,*,owner):
 if not record.get('eventFile'):return
 registry.need(re.fullmatch(r'event-[0-9]{6}\.json',record['eventFile'])is not None,'sdk_event_name_invalid');raw,mode=registry.regular(archive/record['eventFile'],owner=owner);registry.need(mode==0o600 and registry.sha(raw)==record['eventSha256'],'sdk_event_changed');event=registry.doc(raw)
 registry.need(event.get('schema')=='dev.xenoid.manager-sdk-compat-event/v1'and event.get('sequence')==record['sequence']and event.get('manifestSha256')==registry.SDK_MANIFEST and event.get('originalScriptSha256')==registry.SDK_BEFORE and event.get('nativeFilesVerified')==113 and event.get('managerFilesVerified')==2,'sdk_event_scope_changed')
 if record['state']in{'committed','rolled-back'}:registry.need(event.get('state')==record['state'],'sdk_event_state_changed')

def pointer(base,*,owner):
 path=base/registry.SDK_POINTER
 if not os.path.lexists(path):return None
 raw,mode=registry.regular(path,owner=owner);registry.need(mode==0o600,'sdk_pointer_mode');registry.need(registry.doc(raw)=={'schema':registry.SDK_SCHEMA,'manifestSha256':registry.SDK_MANIFEST},'sdk_pointer_invalid');return raw
def restore_pointer(base,raw):
 path=base/registry.SDK_POINTER
 if raw is None:
  if os.path.lexists(path):path.unlink();registry.sync(base)
 else:registry.publish(path,raw,0o600)
def graphics_state(base,*,owner):
 raw,mode=registry.regular(base/registry.POINTER,owner=owner);registry.need(mode==0o600 and registry.doc(raw)=={'schema':registry.SCHEMA,'nativeManifestSha256':registry.SDK_NATIVE},'sdk_graphics_registration_changed')
 package=base.parent/'graphics-addon-overlays'/registry.SDK_NATIVE;registry.directory(package,owner=owner);native,_=registry.regular(package/'native-manifest.json',owner=owner);registry.need(registry.sha(native)==registry.SDK_NATIVE,'sdk_native_manifest_changed');manifest=registry.doc(native)
 for name,row in registry.rows(manifest).items():
  content,mode=registry.regular(base/name,owner=owner);registry.need(registry.sha(content)==row['sha256']and len(content)==row['bytes']and mode==int(row['mode'],8),'sdk_graphics_source_changed')
 identity,mode=registry.regular(base/'identity_reservations.py',owner=owner);registry.need(registry.sha(identity)==IDENTITY_OWNER and mode==0o755,'sdk_identity_owner_changed')
 return raw,manifest
def verify_native(upstream,manifest,*,owner):
 registry.need(len(manifest['files'])==113,'sdk_native_count_changed')
 for row in manifest['files']:
  path=Path(row['path']);registry.need(not path.is_absolute()and'..'not in path.parts,'sdk_native_path_invalid');raw,mode=registry.regular(upstream/path,owner=owner)
  registry.need(registry.sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'sdk_native_source_changed')
def operate(base,package,archive,upstream,*,mode,owner=0,readers=active_readers,verify=None,fault=lambda phase:None):
 registry.need(mode in{'check','apply','rollback'},'sdk_mode');registry.directory(base,owner=owner);native_raw,_=registry.regular(package/'manifest.json',owner=owner);registry.sdk_manifest(native_raw);payload,_=registry.regular(package/'script_host.py',owner=owner);patch,_=registry.regular(package/'script_host.patch',owner=owner)
 registry.need(registry.sha(payload)==registry.SDK_AFTER and len(payload)==registry.SDK_BYTES and registry.sha(patch)==registry.SDK_PATCH,'sdk_payload_pin_mismatch');compile(payload,'script_host.py','exec')
 descriptor_sha=registry.SDK_MANIFEST;target=base/'script_host.py';lock=os.open(base/'.installer-lock',os.O_RDONLY|os.O_NOFOLLOW)
 try:
  info=os.fstat(lock);registry.need(stat.S_ISREG(info.st_mode)and info.st_uid==owner and info.st_nlink==1 and stat.S_IMODE(info.st_mode)in{0o600,0o644},'sdk_lock_untrusted');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  graphics,manifest=graphics_state(base,owner=owner);(verify or(lambda:verify_native(upstream,manifest,owner=owner)))()
  current,current_mode=registry.regular(target,owner=owner);registry.need(registry.sha(current)in{registry.SDK_BEFORE,registry.SDK_AFTER}and current_mode==0o755,'sdk_installed_file_unrecognized');original_pointer=pointer(base,owner=owner)
  if original_pointer is not None:registry._sdk_package(base,owner=owner)
  if archive.parent.exists():private(archive.parent,owner=owner)
  if archive.exists():private(archive,owner=owner)
  record_path=archive/'operation.json';record=None
  if os.path.lexists(record_path):
   record_raw,record_mode=registry.regular(record_path,owner=owner);registry.need(record_mode==0o600,'sdk_operation_mode');record=registry.doc(record_raw);registry.need(record.get('schema')==SCHEMA and record.get('target')==str(target)and record.get('manifestSha256')==descriptor_sha and record.get('beforeSha256')==registry.SDK_BEFORE and record.get('afterSha256')==registry.SDK_AFTER,'sdk_archive_scope_changed')
   required={'schema','target','manifestSha256','beforeSha256','afterSha256','originalScriptSha256','originalScriptBackup','originalPointerState','originalPointerSha256','graphicsPointerSha256','nativeManifestSha256','identityOwnerSha256','sequence','state'}
   registry.need(required<=set(record)<=required|{'eventFile','eventSha256','pendingAction'}and record['originalScriptSha256']==registry.SDK_BEFORE and record['originalScriptBackup']=='original-script_host.py'and record['originalPointerState']=='original-pointer-state.json'and record['originalPointerSha256']is None and record['nativeManifestSha256']==registry.SDK_NATIVE and record['identityOwnerSha256']==IDENTITY_OWNER and type(record['sequence'])is int and 0<=record['sequence']<=999999 and record['state']in{'prepared','committed','rolled-back','failed-restored'},'sdk_operation_shape_changed')
   registry.need(('eventFile'in record)==('eventSha256'in record)==(record['sequence']>0),'sdk_operation_event_changed')
   saved,backup_mode=registry.regular(archive/'original-script_host.py',owner=owner);registry.need(registry.sha(saved)==registry.SDK_BEFORE and backup_mode==0o600,'sdk_backup_changed');prior_raw,prior_mode=registry.regular(archive/'original-pointer-state.json',owner=owner);registry.need(prior_mode==0o600,'sdk_backup_pointer_mode');prior_state=registry.doc(prior_raw);registry.need(prior_state=={'present':False,'sha256':None},'sdk_original_pointer_changed')
  if record is not None:
   checked_event(archive,record,owner=owner)
   if record['state']=='committed'and registry.sha(current)==registry.SDK_AFTER and original_pointer is not None:
    event=registry.doc(registry.regular(archive/record['eventFile'],owner=owner)[0]);registry.need(event.get('sdkPointerSha256')==registry.sha(original_pointer)and event.get('sdkSha256')==registry.SDK_AFTER,'sdk_committed_pointer_changed')
  registry.need(record is not None or(registry.sha(current)==registry.SDK_BEFORE and original_pointer is None),'sdk_original_backup_required')
  registry.need(not readers(),'sdk_readers_must_be_quiescent')
  if mode=='check':return{'ok':True,'check':True,'sdkChanges':int(registry.sha(current)!=registry.SDK_AFTER),'registrationChanges':int(original_pointer is None),'manifestSha256':descriptor_sha,'sdkSha256':registry.sha(current),'nativeFilesVerified':113,'managerFilesVerified':2,'runtimeCommandsExecuted':False,'serviceChanged':False}
  if record is None:
   registry.need(mode=='apply'and registry.sha(current)==registry.SDK_BEFORE and original_pointer is None,'sdk_original_backup_required')
   if not archive.parent.exists():archive.parent.mkdir(mode=0o700);registry.sync(archive.parent.parent)
   private(archive.parent,owner=owner);archive.mkdir(mode=0o700,exist_ok=True);registry.sync(archive.parent);private(archive,owner=owner)
   registry.need({p.name for p in archive.iterdir()}<={'original-script_host.py','original-pointer-state.json','graphics-pointer-before.json'},'sdk_partial_archive_unrecognized');fault('archive-created')
   immutable(archive/'original-script_host.py',current,owner=owner);fault('first-backup');immutable(archive/'original-pointer-state.json',encoded({'present':False,'sha256':None}),owner=owner);immutable(archive/'graphics-pointer-before.json',graphics,owner=owner);fault('initial-backups')
   record={'schema':SCHEMA,'target':str(target),'manifestSha256':descriptor_sha,'beforeSha256':registry.SDK_BEFORE,'afterSha256':registry.SDK_AFTER,'originalScriptSha256':registry.SDK_BEFORE,'originalScriptBackup':'original-script_host.py','originalPointerState':'original-pointer-state.json','originalPointerSha256':None,'graphicsPointerSha256':registry.sha(graphics),'nativeManifestSha256':registry.SDK_NATIVE,'identityOwnerSha256':IDENTITY_OWNER,'sequence':0,'state':'prepared'}
   registry.publish(record_path,encoded(record),0o600)
  registry.need(registry.sha(graphics)==record['graphicsPointerSha256'],'sdk_graphics_registration_changed')
  desired=registry.SDK_AFTER if mode=='apply'else registry.SDK_BEFORE
  complete=(mode=='apply'and record['state']=='committed'and registry.sha(current)==desired and original_pointer is not None)or(mode=='rollback'and record['state']=='rolled-back'and registry.sha(current)==desired and original_pointer is None)
  if complete:return{'ok':True,'reused':True,'state':record['state'],'manifestSha256':descriptor_sha,'sdkSha256':desired,'operationRecord':str(record_path),'runtimeCommandsExecuted':False,'serviceChanged':False}
  registry.need(not readers(),'sdk_readers_became_active');record['state']='prepared';record['pendingAction']=mode;registry.publish(record_path,encoded(record),0o600)
  try:
   latest,_=registry.regular(target,owner=owner);registry.need(latest==current and pointer(base,owner=owner)==original_pointer,'sdk_compare_swap_changed')
   if mode=='apply':
    registry.publish(target,payload,0o755);fault('sdk-published');registration=registry.register_sdk(base,native_raw,payload,owner=owner);fault('registry-published')
   else:
    saved,_=registry.regular(archive/'original-script_host.py',owner=owner);registry.publish(target,saved,0o755);restore_pointer(base,None);fault('rollback-published')
   registry.need(registry.sha(registry.regular(target,owner=owner)[0])==desired,'sdk_readback_failed');registry.need(registry.regular(base/registry.POINTER,owner=owner)[0]==graphics,'sdk_graphics_pointer_changed')
   (verify or(lambda:verify_native(upstream,manifest,owner=owner)))()
   if mode=='apply':registry.register_sdk(base,native_raw,payload,owner=owner,check=True)
   else:registry.need(pointer(base,owner=owner)is None,'sdk_rollback_pointer_failed')
   record['sequence']+=1;record['state']='committed'if mode=='apply'else'rolled-back';record.pop('pendingAction',None);new_pointer=pointer(base,owner=owner);event={'schema':'dev.xenoid.manager-sdk-compat-event/v1','sequence':record['sequence'],'state':record['state'],'manifestSha256':descriptor_sha,'sdkSha256':desired,'originalScriptSha256':registry.SDK_BEFORE,'sdkPointerSha256':registry.sha(new_pointer)if new_pointer is not None else None,'graphicsPointerSha256':registry.sha(graphics),'nativeFilesVerified':113,'managerFilesVerified':2}
   event_name='event-'+str(record['sequence']).zfill(6)+'.json';immutable(archive/event_name,encoded(event),owner=owner);record['eventFile']=event_name;record['eventSha256']=registry.sha(encoded(event));registry.publish(record_path,encoded(record),0o600)
  except BaseException:
   observed,_=registry.regular(target,owner=owner);registry.need(registry.sha(observed)in{registry.SDK_BEFORE,registry.SDK_AFTER},'sdk_unknown_concurrent_source_preserved');registry.publish(target,current,current_mode);restore_pointer(base,original_pointer);record['state']='failed-restored';registry.publish(record_path,encoded(record),0o600);raise
  return{'ok':True,'state':record['state'],'manifestSha256':descriptor_sha,'sdkSha256':desired,'beforeSha256':registry.SDK_BEFORE,'afterSha256':registry.SDK_AFTER,'operationRecord':str(record_path),'operationRecordSha256':registry.sha(encoded(record)),'backup':str(archive/'original-script_host.py'),'backupSha256':registry.SDK_BEFORE,'eventFile':record['eventFile'],'eventSha256':record['eventSha256'],'nativeFilesVerified':113,'managerFilesVerified':2,'runtimeCommandsExecuted':False,'serviceChanged':False}
 finally:os.close(lock)
def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--package',type=Path,required=True);parser.add_argument('--manifest-sha256',required=True);parser.add_argument('--upstream',type=Path,default=Path('/opt/xenoid-fleet/upstream'));modes=parser.add_mutually_exclusive_group(required=True);modes.add_argument('--check',action='store_true');modes.add_argument('--apply',action='store_true');modes.add_argument('--rollback',action='store_true');args=parser.parse_args();registry.need(os.geteuid()==0 and args.manifest_sha256==registry.SDK_MANIFEST,'sdk_root_or_manifest_pin');base=Path('/opt/xenoid-fleet/panel-scripts');archive=base.parent/'sdk-compat-install'/registry.SDK_MANIFEST
 print(json.dumps(operate(base,args.package,archive,args.upstream,mode='check'if args.check else'apply'if args.apply else'rollback'),sort_keys=True))
if __name__=='__main__':main()
