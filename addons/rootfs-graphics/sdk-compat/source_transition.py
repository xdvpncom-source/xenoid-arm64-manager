"""Typed code-only family transition through the existing source owner.

No descriptor activation, runtime/SDK lifecycle, identity or image writer.
The caller supplies authenticated original owner/observer modules and holds its
existing host source gate; every source preimage is retained before first write.
"""
import fcntl,hashlib,json,os,stat
from pathlib import Path
SCHEMA='dev.xenoid.functional-source-transition/v1'
SOURCE_PROFILES={'a1fe83627a4ad0823ce3ebdc344b0d0784eb59824301216a070ebe3aa379a03f': {'sdk': 'b14f8cbe4aac62401698b4628efceb49ce853fac562d6eb176570966b0fc473f', 'parentNative': 'c2eecb0f8641cf3e5d6bb4208de10a6b65bdbdcc372d6111b539012415bb153a', 'parentSdk': '341f369733c5bd0e6a301386c43d85484b834c18efc11fa9b29d7cfc380e86bf', 'count': 115}, '2c58d98bd3160c35d389c2958b056a9bc7744a3a9a155fae88764a2039843fdb': {'sdk': '75a26f3f34eb55211de2adab13667b4b8177b4f6d625bb7dde3f1d7069467dec', 'parentNative': '6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f', 'parentSdk': '7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed', 'count': 116}, '0c3fdcf7d2aa1c86511ac23a55d66bb6ac28e80d45d08319a90a79f79da15d6a': {'sdk': 'b7293a346cc54acb7331626bf3e9d312011749d196367f24ba756fa274f1d4a8', 'parentNative': '6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f', 'parentSdk': '7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed', 'count': 126}}
def source_profile(registry,native):
 profile=SOURCE_PROFILES.get(native);need(profile is not None,'known_source_family')
 expected={'native':native,'parent':profile['parentSdk']}
 need(registry.FUNCTIONAL_FAMILIES.get(profile['sdk'])==expected and registry.family(profile['sdk'])=={'native':native,'manifest':profile['sdk']},'source_family_binding')
 return profile

def backup_paths(parent,new):
 old={r['path']:r for r in parent['files']}
 return {r['path']for r in new['files']if r['path']not in old or any(r[k]!=old[r['path']][k]for k in('sha256','bytes','mode'))}

def backup_sources(registry,op,upstream,parent,new,changed,*,owner=0):
 backups={}
 for path in sorted(backup_paths(parent,new)):
  target=Path(upstream)/path;write_required=path in changed
  if os.path.lexists(target):
   raw,current=ref(registry,target,owner);record=save(registry,op,'before-'+sha(path.encode()),raw)
   record.update(originalMode=current['mode'],originalSourceRef=current,writeRequired=write_required);backups[path]=record
  else:
   need(write_required,'unchanged_source_absent');backups[path]={'present':False,'writeRequired':True}
 return backups

def validate_backup_records(backups):
 for record in backups.values():
  need(type(record.get('writeRequired'))is bool,'backup_write_scope')
  if record.get('present')is False:need(record=={'present':False,'writeRequired':True},'backup_absence_scope')
  else:
   before=record.get('originalSourceRef');need(type(before)is dict and set(before)=={'path','sha256','bytes','mode','full9'},'backup_source_ref')
   need(before['sha256']==record['sha256']and before['bytes']==record['bytes']and before['mode']==record['originalMode'],'backup_source_binding')

def verify_nonwriter_preimages(registry,upstream,backups,*,owner=0):
 validate_backup_records(backups)
 for path,record in backups.items():
  if record['writeRequired']:continue
  _,current=ref(registry,Path(upstream)/path,owner)
  need(current==record['originalSourceRef'],'unchanged_new_source_drift')

def restore_sources(registry,source_owner,upstream,restore,live):
 for path,(raw,current_mode)in restore.items():
  if live[path]==(raw,current_mode):continue
  target=Path(upstream)/path
  if raw is None:
   if os.path.lexists(target):target.unlink();registry.sync(target.parent)
  else:source_owner.atomic(target,raw,current_mode)


def proc_identity(pid):
 text=Path('/proc/'+str(pid)+'/stat').read_text();tail=text[text.rfind(')')+2:].split();return {'pid':int(pid),'startTicks':tail[19]}
def closed_owner(owner):
 try:current=proc_identity(owner['pid'])
 except (FileNotFoundError,ProcessLookupError):current=None
 need(current!=owner,'previous_owner_active')
def need(v,c):
 if not v:raise RuntimeError('functional_source_'+c)
def sha(b):return hashlib.sha256(b).hexdigest()
def enc(v):return(json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode()
def basic(r):return{k:r[k]for k in('path','sha256','bytes')}
def ref(registry,path,owner):
 raw,mode=registry.regular(Path(path),owner=owner);s=Path(path).lstat();return raw,{'path':str(path),'sha256':sha(raw),'bytes':len(raw),'mode':mode,'full9':[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]}
def save(registry,op,name,value):
 raw=value if type(value)is bytes else enc(value);p=op/name
 with os.fdopen(os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),'wb')as f:f.write(raw);f.flush();os.fsync(f.fileno())
 registry.sync(op);need(registry.regular(p)[0]==raw,'durable_readback');return ref(registry,p,0)[1]
def verify_sources(registry,upstream,native_raw,*,owner=0):
 pin=sha(native_raw);m=registry.doc(native_raw)
 profile=source_profile(registry,pin)
 need(len(m['files'])==profile['count']and len({r['path']for r in m['files']})==len(m['files']),'known_source_family')
 for row in m['files']:
  p=Path(row['path']);need(not p.is_absolute()and all(v not in('..','.')for v in p.parts),'source_path')
  raw,mode=registry.regular(Path(upstream)/p,owner=owner)
  need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'source_changed')
 return {'ok':True,'nativeManifestSha256':pin,'nativeFilesVerified':len(m['files'])}
def selected(registry,base,*,owner=0):
 raw,_=registry.regular(Path(base)/registry.SDK_POINTER,owner=owner);value=registry.doc(raw)
 need(value['schema']==registry.SDK_SCHEMA,'sdk_pointer');return value['manifestSha256']
def observe_registered(base,upstream,registry,old_observer,*,owner=0):
 """New exact families have their own truthful lineage; old families retain
 the original observer. No callback substitutes the new-family verifier.
 """
 sdk=selected(registry,base,owner=owner)
 if sdk not in registry.FUNCTIONAL_FAMILIES:return old_observer()
 native=registry.family(sdk)['native'];package=Path(base).parent/'graphics-addon-overlays'/native
 native_raw,_=registry.regular(package/'native-manifest.json',owner=owner);need(sha(native_raw)==native,'manifest_pin');verified=verify_sources(registry,upstream,native_raw,owner=owner)
 registry._sdk_package(Path(base),owner=owner)
 graphics,_=registry.regular(Path(base)/registry.POINTER,owner=owner);need(registry.doc(graphics)=={'schema':registry.SCHEMA,'nativeManifestSha256':native},'graphics_registration')
 for name,row in registry.rows(registry.doc(native_raw)).items():
  raw,mode=registry.regular(Path(base)/name,owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'manager_helper_changed')
 record_path=Path(base).parent/'functional-source-history'/sdk/'result.json';raw,_=registry.regular(record_path,owner=owner);r=registry.doc(raw)
 need(r['schema']==SCHEMA and r['ok']is True and r['phase']=='committed'and r['afterNativeManifestSha256']==native and r['afterSdkManifestSha256']==sdk
      and r['beforeSdkManifestSha256']==registry.FUNCTIONAL_FAMILIES[sdk]['parent'],'transition_record')
 for oldref in r['protectedOldHistoryRefs']:
  _,actual=ref(registry,oldref['path'],owner);need(actual==oldref,'old_history_changed')
 old_raw,_=registry.regular(Path(r['originalObservationRef']['path']),owner=owner);need(sha(old_raw)==r['originalObservationRef']['sha256']and len(old_raw)==r['originalObservationRef']['bytes'],'original_observation_changed')
 old=registry.doc(old_raw);need(old.get('ok')is True and old.get('readOnly')is True and old.get('state')=='committed'
  and old.get('manifestSha256')==r['beforeSdkManifestSha256']and old.get('nativeFilesVerified')==113
  and old.get('sdkChanges')==0 and old.get('registrationChanges')==0,'original_observation_scope')
 # Real original source apply must have completed its own retained journal.
 journal_path=Path(upstream)/'.xenoid/native-source-bundles'/native/'journal.json';journal_raw,_=registry.regular(journal_path,owner=owner);journal=registry.doc(journal_raw)
 need(journal.get('manifest_sha256')==native and journal.get('complete')is True and set(journal.get('completed',[]))=={x['path']for x in registry.doc(native_raw)['files']}and len(journal.get('completed',[]))==len(registry.doc(native_raw)['files']),'original_source_journal')
 return {**verified,'readOnly':True,'state':'committed','manifestSha256':sdk,'sdkSha256':registry.SDK_AFTER,'sdkChanges':0,'registrationChanges':0,'managerFilesVerified':2,'transitionRecordRef':basic(ref(registry,record_path,owner)[1])}

def promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0):
 """The original checked apply.py module supplies load/inspect/_apply_locked.

 SDK73 bytes are never changed. assert_preserved checks the caller's frozen
 running/stopped bindings, UUIDs, input/config and SDK intent before/after.
 Descriptor ABSENCE is mandatory for this code-only phase.
 """
 upstream,base=Path(upstream),Path(base);sdk=sha(new_sdk_raw);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_sdk_family');family=registry.family(sdk);native=family['native'];need(sha(new_native_raw)==native,'native_pair')
 profile=source_profile(registry,native);need(sdk==profile['sdk'],'sdk_profile')
 parent=registry.doc(parent_raw);new=registry.doc(new_native_raw);need(sha(parent_raw)==profile['parentNative']and len(parent['files'])==113 and len(new['files'])==profile['count'],'counts')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];op=base.parent/'functional-source-history'/sdk
 need(not os.path.lexists(op),'transition_consumed');need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 assert_quiescent();assert_preserved();
 if not os.path.lexists(op.parent):registry.directory(op.parent.parent,owner=owner);op.parent.mkdir(mode=0o700);registry.sync(op.parent.parent)
 registry.directory(op.parent,owner=owner);op.mkdir(mode=0o700);registry.sync(op.parent)
 save(registry,op,'owner.json',{'owner':proc_identity(os.getpid()),'schema':SCHEMA,'sdk':sdk,'native':native})
 with source_owner.locked(upstream)as source_state:
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   s=os.fstat(fd);need(stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022,'installer_lock');fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
   assert_quiescent();assert_preserved();need(selected(registry,base,owner=owner)==expected_parent,'parent_sdk_pointer')
   original=old_observer();need(original.get('ok')is True and original.get('readOnly')is True and original.get('state')=='committed'and original.get('manifestSha256')==expected_parent
    and original.get('nativeFilesVerified')==113 and original.get('sdkChanges')==0 and original.get('registrationChanges')==0,'original_observer_not_ready')
   old_observation=save(registry,op,'original-observation.json',original)
   oldg,_=registry.regular(base/registry.POINTER,owner=owner);need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(parent_raw)},'parent_graphics_pointer')
   olds,_=registry.regular(base/registry.SDK_POINTER,owner=owner);script,scriptmode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and scriptmode==0o755,'sdk_bytes')
   # Validate the COMPLETE writer BOM using the original inspect plan.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   initial_plan=source_owner.inspect(upstream,new)
   parent_paths={r['path']for r in parent['files']}
   for item in initial_plan:
    if item['record']['path']not in parent_paths:
     need(item['before_sha256']in item['record']['before_sha256']and(item['before']is None or item['before_mode']==int(item['record']['mode'],8)),'unmanaged_source_preimage')
   changed={x['record']['path']for x in initial_plan if x['change']}
   need(set(payload)==changed|{'@manager/qa_graphics.py'},'exact_changed_payload_bom')
   for item in initial_plan:
    if item['change']:need(sha(payload[item['record']['path']])==item['record']['sha256']and len(payload[item['record']['path']])==item['record']['bytes'],'source_payload')
   need(sha(payload['@manager/qa_graphics.py'])==new['rootfs_graphics_addon']['sha256'],'qa_payload_pin')
   # Small source/metadata preimages, never a fake userdata backup.
   protected=[];backups={}
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_sources')
   backups=backup_sources(registry,op,upstream,parent,new,changed,owner=owner)
   for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py'):
    _,oldref=ref(registry,base/name,owner);protected.append(oldref);save(registry,op,'old-'+name.replace('/','_'),registry.regular(base/name,owner=owner)[0])
   # Source/SDK pointer files legitimately change; their immutable backups and
   # original SDK bytes, rather than mutable live pointers, anchor lineage.
   history=[ref(registry,op/('old-'+name.replace('/','_')),owner)[1]for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py')]
   save(registry,op,'next-manifest.json',new_native_raw);save(registry,op,'next-sdk-manifest.json',new_sdk_raw);save(registry,op,'parent-manifest.json',parent_raw);save(registry,op,'source-backups.json',backups);save(registry,op,'source-write-intent.json',{'native':native,'sdk':sdk,'automaticRetry':False,'descriptorActivation':False,'backupSchema':2})
   qa=payload.get('@manager/qa_graphics.py');need(qa is not None,'qa_payload')
   priorqa,oldqamode=registry.regular(base/'qa_graphics.py',owner=owner);save(registry,op,'qa.before',priorqa);save(registry,op,'qa.mode.json',{'mode':oldqamode})
   # The complete original install history remains immutable and observed.
   for kind in('sdk-compat-install','sdk-native-registration'):
    history_root=base.parent/kind/expected_parent
    if not os.path.lexists(history_root):continue
    registry.directory(history_root,owner=owner)
    files=[p for p in history_root.rglob('*')if p.is_file()or p.is_symlink()];need(len(files)<=128,'history_bound')
    for path in files:history.append(ref(registry,path,owner)[1])
   need(len(history)>3,'original_install_history_missing')
   save(registry,op,'sdk-history-refs.json',history)
   # The original observer used its normal SH while our SH prevented SDK
   # metadata writers. Upgrade this same FD and recheck all captured facts.
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
   for oldref in protected+history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'sdk_metadata_raced')
   assert_quiescent();assert_preserved();need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'descriptor_appeared')
   # Use the original locked primitive; never recursively acquire its flock.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   before=source_owner.inspect(upstream,new);need(before==initial_plan,'source_plan_raced');save(registry,op,'original-source-precheck.json',{'ok':True,'check':True,'files':len(before),'changes':sum(x['change']for x in before),'manifest_sha256':native})
   verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   plan=source_owner._apply_locked(upstream,Path(bundle),native,new,source_state)
   applied={'ok':True,'check':False,'files':len(plan),'changes':sum(x['change']for x in plan),'manifest_sha256':native};save(registry,op,'original-source-apply.json',applied)
   verify_sources(registry,upstream,new_native_raw,owner=owner)
   # Manager QA source is updated by the same existing source owner, SDK73 is not.
   source_owner.atomic(base/'qa_graphics.py',qa,0o644)
   helpers={name:registry.regular(base/name,owner=owner)[0]for name in registry.NAMES};registry.register(base,new_native_raw,helpers,owner=owner)
   registry.register_functional(base,new_sdk_raw,script,owner=owner,previous_manifest_sha256=expected_parent)
   assert_quiescent();assert_preserved();need(registry.regular(base/'script_host.py',owner=owner)==(script,scriptmode),'sdk_changed')
   result={'schema':SCHEMA,'ok':True,'phase':'committed','beforeNativeManifestSha256':sha(parent_raw),'beforeSdkManifestSha256':expected_parent,'afterNativeManifestSha256':native,'afterSdkManifestSha256':sdk,
    'originalObservationRef':old_observation,'protectedOldHistoryRefs':history,'descriptorAbsent':True,'runtimeOrSdkControlsPerformed':False,'controlPlaneReloadRequired':True,'sourceUndoRequiresInactiveReviewedRestoration':True}
   save(registry,op,'result.json',result);return result
  finally:os.close(fd)

def undo_code_only(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
    base=Path(base);op=base.parent/'functional-source-history'/sdk
    result=registry.doc(registry.regular(op/'result.json',owner=owner)[0]);need(result.get('ok')is True and result.get('phase')=='committed','completed_transition_required')
    return recover_partial(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)

def recover_partial(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 """One explicit source-only recovery, including interrupted promotions.

 Every live target must be exactly its backed BEFORE or declared AFTER. Unknown
 bytes, modes, pointers or an active former owner refuse before any restoration.
 Failed attempts and original apply journals remain historical, never deleted.
 """
 upstream,base=Path(upstream),Path(base);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_family')
 need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 op=base.parent/'functional-source-history'/sdk;uop=op/'recovery';need(not os.path.lexists(uop),'recovery_consumed')
 actor=registry.doc(registry.regular(op/'owner.json',owner=owner)[0]);need(actor['sdk']==sdk and actor['native']==registry.family(sdk)['native'],'owner_scope');closed_owner(actor['owner'])
 intent=registry.doc(registry.regular(op/'source-write-intent.json',owner=owner)[0]);expected_intent={'native':actor['native'],'sdk':sdk,'automaticRetry':False,'descriptorActivation':False}
 modern=intent=={**expected_intent,'backupSchema':2};need(modern or(intent==expected_intent and actor['native']!='0c3fdcf7d2aa1c86511ac23a55d66bb6ac28e80d45d08319a90a79f79da15d6a'),'intent_scope')
 previous=registry.regular(op/'parent-manifest.json',owner=owner)[0];following=registry.regular(op/'next-manifest.json',owner=owner)[0]
 need(sha(following)==actor['native'],'next_manifest_pin');parent=registry.doc(previous);new=registry.doc(following);rows={r['path']:r for r in new['files']};oldrows={r['path']:r for r in parent['files']}
 profile=source_profile(registry,actor['native']);need(sdk==profile['sdk']and sha(previous)==profile['parentNative']and len(parent['files'])==113 and len(new['files'])==profile['count'],'recovery_family_scope')
 backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'backup_bom')
 if modern:validate_backup_records(backups)
 before_qa=registry.regular(op/'qa.before',owner=owner)[0];qa_mode=registry.doc(registry.regular(op/'qa.mode.json',owner=owner)[0])['mode'];oldg=registry.regular(op/('old-'+registry.POINTER),owner=owner)[0];olds=registry.regular(op/('old-'+registry.SDK_POINTER),owner=owner)[0]
 need(sha(before_qa)==parent['rootfs_graphics_addon']['sha256']and qa_mode==int(parent['rootfs_graphics_addon']['mode'],8),'qa_backup_scope')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(previous)}and registry.doc(olds)=={'schema':registry.SDK_SCHEMA,'manifestSha256':expected_parent},'old_pointer_scope')
 restore={}
 for path,b in backups.items():
  if b.get('present')is False:restore[path]=(None,None)
  else:
   raw,actual=ref(registry,b['path'],owner);need(all(actual[k]==b[k]for k in('path','sha256','bytes','full9')),'backup_changed')
   if path in oldrows:need(sha(raw)==oldrows[path]['sha256']and len(raw)==oldrows[path]['bytes']and b['originalMode']==int(oldrows[path]['mode'],8),'original_source_backup_scope')
   else:need(sha(raw)in rows[path]['before_sha256']and b['originalMode']==int(rows[path]['mode'],8),'unmanaged_backup_scope')
   restore[path]=(raw,b['originalMode'])
 assert_quiescent();assert_preserved()
 with source_owner.locked(upstream):
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);closed_owner(actor['owner']);assert_quiescent();assert_preserved()
   history=json.loads(registry.regular(op/'sdk-history-refs.json',owner=owner)[0])
   need(type(history)is list and len(history)>3,'old_history_scope')
   for oldref in history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'old_history_changed')
   script,mode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and mode==0o755,'sdk_changed')
   for name,old,after in((registry.POINTER,oldg,{'schema':registry.SCHEMA,'nativeManifestSha256':actor['native']}),(registry.SDK_POINTER,olds,{'schema':registry.SDK_SCHEMA,'manifestSha256':sdk})):
    raw,mode=registry.regular(base/name,owner=owner);need(mode==0o600 and(registry.doc(raw)==registry.doc(old)or registry.doc(raw)==after),'unknown_pointer')
   if modern:verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   live={}
   for path,row in rows.items():
    p=upstream/path;current=registry.regular(p,owner=owner)if os.path.lexists(p)else(None,None)
    if path in restore:
     after=(row['sha256'],row['bytes'],int(row['mode'],8));before=restore[path];state=(sha(current[0]),len(current[0]),current[1])if current[0]is not None else(None,0,None)
     prior=(sha(before[0]),len(before[0]),before[1])if before[0]is not None else(None,0,None);need(state in(prior,after),'unknown_source_state')
    else:need(current[0]is not None and sha(current[0])==oldrows[path]['sha256']and current[1]==int(oldrows[path]['mode'],8),'unchanged_source_drift')
    live[path]=current
   qa,mode=registry.regular(base/'qa_graphics.py',owner=owner);need((qa==before_qa and mode==qa_mode)or(sha(qa)==new['rootfs_graphics_addon']['sha256']and mode==int(new['rootfs_graphics_addon']['mode'],8)),'unknown_qa_state')
   # Preserve the complete interrupted state durably before restoration.
   uop.mkdir(mode=0o700);registry.sync(op)
   for path in restore:
    raw,current_mode=live[path]
    if raw is not None:save(registry,uop,'interrupted-'+sha(path.encode()),raw)
   save(registry,uop,'interrupted-qa.py',qa)
   for name in(registry.POINTER,registry.SDK_POINTER):save(registry,uop,'interrupted-'+name,registry.regular(base/name,owner=owner)[0])
   save(registry,uop,'recovery-intent.json',{'restoreParent':sha(previous),'runtimeOrSdkControls':False,'automaticRetry':False})
   assert_quiescent();assert_preserved()
   restore_sources(registry,source_owner,upstream,restore,live)
   source_owner.atomic(base/'qa_graphics.py',before_qa,qa_mode)
   registry.publish(base/registry.POINTER,oldg,0o600);registry.publish(base/registry.SDK_POINTER,olds,0o600)
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_restore_readback')
   for path,(raw,_)in restore.items():
    if raw is None:need(not os.path.lexists(upstream/path),'new_source_not_removed')
   registry._sdk_package(base,owner=owner);assert_quiescent();assert_preserved()
   result={'schema':SCHEMA,'ok':True,'phase':'prior-source-restored-sdk-held','runtimeOrSdkControlsPerformed':False,'sdkResumePermitted':False,'partialHistoryRetained':True,'newComponentQualificationClaimed':False};save(registry,uop,'result.json',result);return result
  finally:os.close(fd)

# This branch is separate from the retained original115/116/126 functions.
import base64 as _qa_base64
import types as _qa_types
QA_TARGET = {'native': '3ba56589cbf3eb27a7b5f2e64466696f691d06cd46f86c53d7b4c3cb2abfb211', 'sdk': '5d362d369b13c701c8469dfe2b2f71a3ce8caff1dfafab02844cd496eb9de871', 'parentNative': 'a1fe83627a4ad0823ce3ebdc344b0d0784eb59824301216a070ebe3aa379a03f', 'parentSdk': 'b14f8cbe4aac62401698b4628efceb49ce853fac562d6eb176570966b0fc473f', 'count': 117, 'changedParentPaths': ['tests/camera-runtime-probe/java/org/example/cameraruntimeprobe/ReplayProbeActivity.java', 'scripts/google_services_smoke_contract.py'], 'newManagedPaths': ['tests/test_camera_reopen_phase.py', 'tests/test_google_smoke_owner_pins.py']}
QA_PARENT_VALIDATOR = 'IiIiUmVhZC1vbmx5IHZhbGlkYXRpb24gb2YgYW4gZXhpc3RpbmcgY29tbWl0dGVkIGZ1bmN0aW9uYWwgc291cmNlIHBhcmVudC4KCk5vIHRhcmdldCBmYW1pbHkgaXMgcmVnaXN0ZXJlZCBoZXJlIGFuZCBubyB3cml0ZXIvbGVhc2UvYWN0b3IgaXMgZXhwb3NlZC4gVGhlCmNhbGxlciBtdXN0IGF1dGhlbnRpY2F0ZSB0aGUgcmV0YWluZWQgdHJhbnNpdGlvbi9yZWdpc3RyeSBtb2R1bGVzIGFuZCByZXRhaW4KdGhlIGV4aXN0aW5nIHNvdXJjZS9pbnN0YWxsZXIgcmVhZCBsZWFzZXMgYXJvdW5kIHRoaXMgY2hlY2sgYW5kIGxhdGVyIENBUy4KRXhwZWN0ZWQgZnVsbDkgcmVmZXJlbmNlcyBjb21lIGZyb20gYW4gaW5kZXBlbmRlbnRseSBhdXRoZW50aWNhdGVkIGludmVudG9yeS4KVGhlIG9yaWdpbmFsMTE1LzExNi8xMjYgdHJhbnNpdGlvbiBpbXBsZW1lbnRhdGlvbiBpcyBub3QgbW9kaWZpZWQuCiIiIgppbXBvcnQgY29weSxoYXNobGliLGpzb24sb3Msc3RhdApmcm9tIHBhdGhsaWIgaW1wb3J0IFBhdGgKTkVXX1RBUkdFVD1Ob25lClNDSEVNQT0nZGV2Lnhlbm9pZC5mdW5jdGlvbmFsLXNvdXJjZS10cmFuc2l0aW9uL3YxJwpNQVhfRklMRVM9NTEyCk1BWF9GSUxFX0JZVEVTPTQqMTAyNCoqMgpNQVhfVE9UQUxfQllURVM9NjQqMTAyNCoqMgpkZWYgbmVlZCh2LGMpOgogaWYgbm90IHY6cmFpc2UgUnVudGltZUVycm9yKCdmdW5jdGlvbmFsX3BhcmVudF8nK2MpCmRlZiBzaGEoYik6cmV0dXJuIGhhc2hsaWIuc2hhMjU2KGIpLmhleGRpZ2VzdCgpCmRlZiBzdGFtcChzKTpyZXR1cm5bcy5zdF9kZXYscy5zdF9pbm8scy5zdF9tb2RlLHMuc3RfdWlkLHMuc3RfZ2lkLHMuc3Rfbmxpbmsscy5zdF9zaXplLHMuc3RfbXRpbWVfbnMscy5zdF9jdGltZV9uc10KZGVmIHJlcXVpcmVfbmV3X3RhcmdldCgpOgogbmVlZChORVdfVEFSR0VUIGlzIG5vdCBOb25lLCduZXdfdGFyZ2V0X2hlbGQnKTtyZXR1cm4gY29weS5kZWVwY29weShORVdfVEFSR0VUKQpkZWYgYmFja3VwX3BhdGhzKHBhcmVudCxuZXcpOgogb2xkPXtyWydwYXRoJ106ciBmb3IgciBpbiBwYXJlbnRbJ2ZpbGVzJ119CiByZXR1cm4ge3JbJ3BhdGgnXWZvciByIGluIG5ld1snZmlsZXMnXWlmIHJbJ3BhdGgnXW5vdCBpbiBvbGQgb3IgYW55KHJba10hPW9sZFtyWydwYXRoJ11dW2tdZm9yIGsgaW4oJ3NoYTI1NicsJ2J5dGVzJywnbW9kZScpKX0KZGVmIGRlY29kZV9oaXN0b3J5X2xpc3QocmVnaXN0cnkscmF3KToKICMgUmV1c2UgdGhlIG9yaWdpbmFsIHN0cmljdCBvYmplY3QgcGFyc2VyIGFuZCBkdXBsaWNhdGUta2V5IHBvbGljeS4gT25seQogIyB0aGlzIGtub3duIGxpc3QtdmFsdWVkIGhpc3RvcmljYWwgZmlsZSBpcyB3cmFwcGVkLCBuZXZlciBvdGhlciByZWNvcmRzLgogbmVlZCh0eXBlKHJhdylpcyBieXRlcyBhbmQgMDxsZW4ocmF3KTw9TUFYX0ZJTEVfQllURVMsJ3Nka19oaXN0b3J5X2xpc3RfYnl0ZXMnKQogd3JhcHBlZD1yZWdpc3RyeS5kb2MoYid7Iml0ZW1zIjonK3JhdytiJ30nKQogbmVlZCh0eXBlKHdyYXBwZWQpaXMgZGljdCBhbmQgc2V0KHdyYXBwZWQpPT17J2l0ZW1zJ31hbmQgdHlwZSh3cmFwcGVkWydpdGVtcyddKWlzIGxpc3QsJ3Nka19oaXN0b3J5X2xpc3Rfc2hhcGUnKQogcmV0dXJuIHdyYXBwZWRbJ2l0ZW1zJ10KCmRlZiB2YWxpZGF0ZV9mdW5jdGlvbmFsX3BhcmVudChiYXNlLHVwc3RyZWFtLHJlZ2lzdHJ5LHRyYW5zaXRpb24scGFyZW50X25hdGl2ZV9yYXcscGFyZW50X3Nka19yYXcsKixleHBlY3RlZF9yZWZzLG5vcm1hbF9vYnNlcnZlcixvd25lcj0wKToKICIiIlZlcmlmeSBmdW5jdGlvbmFsIGhpc3RvcnksIG9yaWdpbmFsIHJvb3QgbGluZWFnZSwgYW5kIHRoZSBub3JtYWwgb2JzZXJ2ZXIuCgpUaGlzIHJldHVybnMgZXZpZGVuY2Ugb25seS4gTGl2ZSBwb2ludGVycyBhcmUgcmV0dXJuZWQgc2VwYXJhdGVseSBhbmQgbXVzdApuZXZlciBiZSBpbnNlcnRlZCBpbnRvIHRoZSBpbW11dGFibGUgcGFyZW50LWhpc3Rvcnkgc2V0IGR1cmluZyBhIHRyYW5zaXRpb24uCk5vIHN5bnRoZXRpYyBzZGstY29tcGF0LWluc3RhbGwvPGZ1bmN0aW9uYWwtc2RrPiBoaXN0b3J5IGlzIGFjY2VwdGVkIG9yIG5lZWRlZC4KIiIiCiBiYXNlLHVwc3RyZWFtPVBhdGgoYmFzZSksUGF0aCh1cHN0cmVhbSk7bmF0aXZlPXNoYShwYXJlbnRfbmF0aXZlX3Jhdyk7c2RrPXNoYShwYXJlbnRfc2RrX3JhdykKIG5lZWQodHJhbnNpdGlvbi5TQ0hFTUE9PVNDSEVNQSwndHJhbnNpdGlvbl9zY2hlbWEnKTtwYWlyPXJlZ2lzdHJ5LkZVTkNUSU9OQUxfRkFNSUxJRVMuZ2V0KHNkaykKIG5lZWQodHlwZShwYWlyKWlzIGRpY3QgYW5kIHNldChwYWlyKT09eyduYXRpdmUnLCdwYXJlbnQnfWFuZCBwYWlyWyduYXRpdmUnXT09bmF0aXZlIGFuZCByZWdpc3RyeS5mYW1pbHkoc2RrKT09eyduYXRpdmUnOm5hdGl2ZSwnbWFuaWZlc3QnOnNka30sJ2tub3duX2Z1bmN0aW9uYWxfcGFpcicpCiAjIFRoZSBhY3R1YWxseSBpbnN0YWxsZWQ2YjAwNiB0cmFuc2l0aW9uIGhhcyBubyBzb3VyY2VfcHJvZmlsZSBoZWxwZXIuIFJldXNlCiAjIGl0cyBvcmlnaW5hbCB2ZXJpZmllciBhbmQgdGhlIHJlZ2lzdHJ5J3MgcmV0YWluZWQgb3JpZ2luYWwtZmFtaWx5IHJlc29sdmVyOwogIyB0aGlzIGFsc28gcHJlc2VydmVzIHRoZSBzZXBhcmF0ZWx5IHF1YWxpZmllZDEyNiB2ZXJpZmllciB3aGVuIHN1cHBsaWVkLgogdmVyaWZpZWQ9dHJhbnNpdGlvbi52ZXJpZnlfc291cmNlcyhyZWdpc3RyeSx1cHN0cmVhbSxwYXJlbnRfbmF0aXZlX3Jhdyxvd25lcj1vd25lcikKIG5lZWQodmVyaWZpZWQuZ2V0KCdvaycpaXMgVHJ1ZSBhbmQgdmVyaWZpZWQuZ2V0KCduYXRpdmVNYW5pZmVzdFNoYTI1NicpPT1uYXRpdmUgYW5kIHR5cGUodmVyaWZpZWQuZ2V0KCduYXRpdmVGaWxlc1ZlcmlmaWVkJykpaXMgaW50LCdvcmlnaW5hbF9zb3VyY2VfdmVyaWZpY2F0aW9uJykKIHJvb3RfcGFpcj1yZWdpc3RyeS5mYW1pbHkocGFpclsncGFyZW50J10pO25lZWQocm9vdF9wYWlyWydtYW5pZmVzdCddPT1wYWlyWydwYXJlbnQnXSwna25vd25fb3JpZ2luYWxfcGFyZW50JykKIHByb2ZpbGU9eydzZGsnOnNkaywncGFyZW50U2RrJzpwYWlyWydwYXJlbnQnXSwncGFyZW50TmF0aXZlJzpyb290X3BhaXJbJ25hdGl2ZSddLCdjb3VudCc6dmVyaWZpZWRbJ25hdGl2ZUZpbGVzVmVyaWZpZWQnXX0KIG1hbmlmZXN0PXJlZ2lzdHJ5LmRvYyhwYXJlbnRfbmF0aXZlX3Jhdyk7c2RrX2RvYz1yZWdpc3RyeS5zZGtfbWFuaWZlc3QocGFyZW50X3Nka19yYXcpCiBuZWVkKGxlbihtYW5pZmVzdFsnZmlsZXMnXSk9PXByb2ZpbGVbJ2NvdW50J11hbmQgbGVuKHtyWydwYXRoJ11mb3IgciBpbiBtYW5pZmVzdFsnZmlsZXMnXX0pPT1wcm9maWxlWydjb3VudCddYW5kIHNka19kb2NbJ25hdGl2ZU1hbmlmZXN0U2hhMjU2J109PW5hdGl2ZSwncGFyZW50X21hbmlmZXN0X3Njb3BlJykKIHJvb3Q9YmFzZS5wYXJlbnQvJ2Z1bmN0aW9uYWwtc291cmNlLWhpc3RvcnknL3Nkaztzb3VyY2Vfcm9vdD11cHN0cmVhbS8nLnhlbm9pZC9uYXRpdmUtc291cmNlLWJ1bmRsZXMnL25hdGl2ZQogbmVlZChub3Qgb3MucGF0aC5sZXhpc3RzKHJvb3QvJ3JlY292ZXJ5JyksJ3BhcmVudF9yZWNvdmVyeV9wcmVzZW50JykKIGFuY2hvcnM9e3JbJ3BhdGgnXTpyIGZvciByIGluIGV4cGVjdGVkX3JlZnMudmFsdWVzKCl9aWYgdHlwZShleHBlY3RlZF9yZWZzKWlzIGRpY3QgZWxzZXtyWydwYXRoJ106ciBmb3IgciBpbiBleHBlY3RlZF9yZWZzfQogbmVlZChsZW4oYW5jaG9ycyk9PWxlbihleHBlY3RlZF9yZWZzKSwndW5pcXVlX2V4cGVjdGVkX3JlZnMnKTtyZWNvcmRzPXt9O3RvdGFsPTAKIGRlZiBjaGVja2VkKHBhdGgsZGVjbGFyZWQ9Tm9uZSk6CiAgbm9ubG9jYWwgdG90YWwKICBwYXRoPVBhdGgocGF0aCk7YmVmb3JlPXBhdGgubHN0YXQoKTtuZWVkKHN0YXQuU19JU1JFRyhiZWZvcmUuc3RfbW9kZSlhbmQgYmVmb3JlLnN0X3VpZD09b3duZXIgYW5kIGJlZm9yZS5zdF9ubGluaz09MSBhbmQgbm90IGJlZm9yZS5zdF9tb2RlJjBvMDIyIGFuZCAwPD1iZWZvcmUuc3Rfc2l6ZTw9TUFYX0ZJTEVfQllURVMsJ2hpc3RvcnlfZmlsZV90cnVzdCcpCiAgcmF3LG1vZGU9cmVnaXN0cnkucmVndWxhcihwYXRoLG93bmVyPW93bmVyKTthZnRlcj1wYXRoLmxzdGF0KCk7bmVlZChzdGFtcChiZWZvcmUpPT1zdGFtcChhZnRlcilhbmQgbGVuKHJhdyk9PWJlZm9yZS5zdF9zaXplIGFuZCBtb2RlPT1zdGF0LlNfSU1PREUoYmVmb3JlLnN0X21vZGUpLCdoaXN0b3J5X3JlYWRfcmFjZScpCiAgcmVmPXsncGF0aCc6c3RyKHBhdGgpLCdzaGEyNTYnOnNoYShyYXcpLCdieXRlcyc6bGVuKHJhdyksJ21vZGUnOm1vZGUsJ2Z1bGw5JzpzdGFtcChhZnRlcil9O2V4cGVjdGVkPWFuY2hvcnMuZ2V0KHN0cihwYXRoKSk7bmVlZChleHBlY3RlZCBpcyBub3QgTm9uZSBhbmQgYWxsKHJlZltrXT09ZXhwZWN0ZWRba11mb3IgayBpbigncGF0aCcsJ3NoYTI1NicsJ2J5dGVzJywnZnVsbDknKSksJ2V4cGVjdGVkX2Z1bGw5X2NoYW5nZWQnKQogIGlmIGRlY2xhcmVkIGlzIG5vdCBOb25lOm5lZWQoYWxsKHJlZltrXT09ZGVjbGFyZWRba11mb3IgayBpbigncGF0aCcsJ3NoYTI1NicsJ2J5dGVzJywnZnVsbDknKSlhbmQoJ21vZGUnbm90IGluIGRlY2xhcmVkIG9yIHJlZlsnbW9kZSddPT1kZWNsYXJlZFsnbW9kZSddKSwnZGVjbGFyZWRfaGlzdG9yeV9jaGFuZ2VkJykKICBpZiBzdHIocGF0aClub3QgaW4gcmVjb3Jkczp0b3RhbCs9bGVuKHJhdyk7bmVlZCh0b3RhbDw9TUFYX1RPVEFMX0JZVEVTLCdoaXN0b3J5X3RvdGFsX2JvdW5kJykKICByZWNvcmRzW3N0cihwYXRoKV09cmVmO3JldHVybiByYXcscmVmCiBkZWYgZG9jKHBhdGgsZGVjbGFyZWQ9Tm9uZSk6cmV0dXJuIHJlZ2lzdHJ5LmRvYyhjaGVja2VkKHBhdGgsZGVjbGFyZWQpWzBdKQogZGVmIGludmVudG9yeShkaXJlY3RvcnkpOgogIHJlZ2lzdHJ5LmRpcmVjdG9yeShkaXJlY3Rvcnksb3duZXI9b3duZXIpO2ZpbGVzPVtdCiAgZm9yIHBhdGggaW4gc29ydGVkKGRpcmVjdG9yeS5yZ2xvYignKicpKToKICAgcz1wYXRoLmxzdGF0KCk7bmVlZChub3Qgc3RhdC5TX0lTTE5LKHMuc3RfbW9kZSksJ2hpc3RvcnlfYWxpYXMnKQogICBpZiBzdGF0LlNfSVNESVIocy5zdF9tb2RlKTpyZWdpc3RyeS5kaXJlY3RvcnkocGF0aCxvd25lcj1vd25lcikKICAgZWxzZTpuZWVkKHN0YXQuU19JU1JFRyhzLnN0X21vZGUpLCdoaXN0b3J5X3NwZWNpYWwnKTtmaWxlcy5hcHBlbmQocGF0aCkKICBuZWVkKDA8bGVuKGZpbGVzKTw9TUFYX0ZJTEVTLCdoaXN0b3J5X2NvdW50Jyk7ZXhwZWN0ZWQ9e3AgZm9yIHAgaW4gYW5jaG9ycyBpZiBQYXRoKHApLmlzX3JlbGF0aXZlX3RvKGRpcmVjdG9yeSl9O25lZWQoe3N0cihwKWZvciBwIGluIGZpbGVzfT09ZXhwZWN0ZWQsJ2hpc3RvcnlfaW52ZW50b3J5X2NoYW5nZWQnKQogIGZvciBwYXRoIGluIGZpbGVzOmNoZWNrZWQocGF0aCkKICByZXR1cm4gW3N0cihwKWZvciBwIGluIGZpbGVzXQogZmlyc3RfaW52ZW50b3J5PXtzdHIocm9vdCk6aW52ZW50b3J5KHJvb3QpLHN0cihzb3VyY2Vfcm9vdCk6aW52ZW50b3J5KHNvdXJjZV9yb290KX0KIHJlc3VsdD1kb2Mocm9vdC8ncmVzdWx0Lmpzb24nKTthY3Rvcj1kb2Mocm9vdC8nb3duZXIuanNvbicpCiBuZWVkKGFjdG9yWydzY2hlbWEnXT09U0NIRU1BIGFuZCBhY3Rvclsnc2RrJ109PXNkayBhbmQgYWN0b3JbJ25hdGl2ZSddPT1uYXRpdmUsJ2NvbW1pdHRlZF9vd25lcl9iaW5kaW5nJyk7dHJhbnNpdGlvbi5jbG9zZWRfb3duZXIoYWN0b3JbJ293bmVyJ10pCiBuZWVkKHJlc3VsdFsnc2NoZW1hJ109PVNDSEVNQSBhbmQgcmVzdWx0WydvayddaXMgVHJ1ZSBhbmQgcmVzdWx0WydwaGFzZSddPT0nY29tbWl0dGVkJ2FuZCByZXN1bHRbJ2JlZm9yZU5hdGl2ZU1hbmlmZXN0U2hhMjU2J109PXByb2ZpbGVbJ3BhcmVudE5hdGl2ZSddYW5kIHJlc3VsdFsnYmVmb3JlU2RrTWFuaWZlc3RTaGEyNTYnXT09cHJvZmlsZVsncGFyZW50U2RrJ11hbmQgcmVzdWx0WydhZnRlck5hdGl2ZU1hbmlmZXN0U2hhMjU2J109PW5hdGl2ZSBhbmQgcmVzdWx0WydhZnRlclNka01hbmlmZXN0U2hhMjU2J109PXNkayBhbmQgcmVzdWx0WydkZXNjcmlwdG9yQWJzZW50J11pcyBUcnVlIGFuZCByZXN1bHRbJ3J1bnRpbWVPclNka0NvbnRyb2xzUGVyZm9ybWVkJ11pcyBGYWxzZSwnY29tbWl0dGVkX3Jlc3VsdF9iaW5kaW5nJykKIG5lZWQoY2hlY2tlZChyb290LyduZXh0LW1hbmlmZXN0Lmpzb24nKVswXT09cGFyZW50X25hdGl2ZV9yYXcgYW5kIGNoZWNrZWQocm9vdC8nbmV4dC1zZGstbWFuaWZlc3QuanNvbicpWzBdPT1wYXJlbnRfc2RrX3JhdywncmV0YWluZWRfcGFyZW50X21hbmlmZXN0cycpCiBvcmlnaW5hbF9yYXc9Y2hlY2tlZChyb290LydwYXJlbnQtbWFuaWZlc3QuanNvbicpWzBdO29yaWdpbmFsPXJlZ2lzdHJ5LmRvYyhvcmlnaW5hbF9yYXcpO25lZWQoc2hhKG9yaWdpbmFsX3Jhdyk9PXByb2ZpbGVbJ3BhcmVudE5hdGl2ZSddYW5kIGxlbihvcmlnaW5hbFsnZmlsZXMnXSk9PTExMywncm9vdDExM19tYW5pZmVzdCcpCiBwcmlvcj1kb2Mocm9vdC8nb3JpZ2luYWwtb2JzZXJ2YXRpb24uanNvbicscmVzdWx0WydvcmlnaW5hbE9ic2VydmF0aW9uUmVmJ10pO25lZWQocHJpb3IuZ2V0KCdvaycpaXMgVHJ1ZSBhbmQgcHJpb3IuZ2V0KCdyZWFkT25seScpaXMgVHJ1ZSBhbmQgcHJpb3IuZ2V0KCdzdGF0ZScpPT0nY29tbWl0dGVkJ2FuZCBwcmlvci5nZXQoJ21hbmlmZXN0U2hhMjU2Jyk9PXByb2ZpbGVbJ3BhcmVudFNkayddYW5kIHByaW9yLmdldCgnbmF0aXZlRmlsZXNWZXJpZmllZCcpPT0xMTMgYW5kIHByaW9yLmdldCgnc2RrQ2hhbmdlcycpPT0wIGFuZCBwcmlvci5nZXQoJ3JlZ2lzdHJhdGlvbkNoYW5nZXMnKT09MCwnb3JpZ2luYWxfcm9vdF9vYnNlcnZhdGlvbicpCiBpbnRlbnQ9ZG9jKHJvb3QvJ3NvdXJjZS13cml0ZS1pbnRlbnQuanNvbicpO2xlZ2FjeT17J25hdGl2ZSc6bmF0aXZlLCdzZGsnOnNkaywnYXV0b21hdGljUmV0cnknOkZhbHNlLCdkZXNjcmlwdG9yQWN0aXZhdGlvbic6RmFsc2V9O25lZWQoaW50ZW50PT1sZWdhY3kgb3IgaW50ZW50PT17KipsZWdhY3ksJ2JhY2t1cFNjaGVtYSc6Mn0sJ2tub3duX2hpc3RvcmljYWxfaW50ZW50JykKIGJhY2t1cHM9ZG9jKHJvb3QvJ3NvdXJjZS1iYWNrdXBzLmpzb24nKTtuZWVkKHNldChiYWNrdXBzKT09YmFja3VwX3BhdGhzKG9yaWdpbmFsLG1hbmlmZXN0KSwnaGlzdG9yaWNhbF9iYWNrdXBfYm9tJyk7b2xkX3Jvd3M9e3JbJ3BhdGgnXTpyIGZvciByIGluIG9yaWdpbmFsWydmaWxlcyddfTtuZXdfcm93cz17clsncGF0aCddOnIgZm9yIHIgaW4gbWFuaWZlc3RbJ2ZpbGVzJ119CiBmb3IgbmFtZSxyb3cgaW4gYmFja3Vwcy5pdGVtcygpOgogIGlmIHJvdy5nZXQoJ3ByZXNlbnQnKWlzIEZhbHNlOgogICBuZWVkKHJvdyBpbih7J3ByZXNlbnQnOkZhbHNlfSx7J3ByZXNlbnQnOkZhbHNlLCd3cml0ZVJlcXVpcmVkJzpUcnVlfSlhbmQgbmFtZSBub3QgaW4gb2xkX3Jvd3MsJ2hpc3RvcmljYWxfYWJzZW5jZV9iYWNrdXAnKTtjb250aW51ZQogIHJhdyxyZWY9Y2hlY2tlZChyb3dbJ3BhdGgnXSxyb3cpO25lZWQocmVmWydzaGEyNTYnXT09cm93WydzaGEyNTYnXWFuZCByZWZbJ2J5dGVzJ109PXJvd1snYnl0ZXMnXSwnaGlzdG9yaWNhbF9iYWNrdXBfYnl0ZXMnKQogIGlmIG5hbWUgaW4gb2xkX3Jvd3M6bmVlZCgocmVmWydzaGEyNTYnXSxyZWZbJ2J5dGVzJ10scm93WydvcmlnaW5hbE1vZGUnXSk9PShvbGRfcm93c1tuYW1lXVsnc2hhMjU2J10sb2xkX3Jvd3NbbmFtZV1bJ2J5dGVzJ10saW50KG9sZF9yb3dzW25hbWVdWydtb2RlJ10sOCkpLCdyb290X3NvdXJjZV9wcmVpbWFnZScpCiAgZWxzZTpuZWVkKHJlZlsnc2hhMjU2J11pbiBuZXdfcm93c1tuYW1lXVsnYmVmb3JlX3NoYTI1NiddYW5kIHJvd1snb3JpZ2luYWxNb2RlJ109PWludChuZXdfcm93c1tuYW1lXVsnbW9kZSddLDgpLCd1bm1hbmFnZWRfc291cmNlX3ByZWltYWdlJykKIGZvciByb3cgaW4gcmVzdWx0Wydwcm90ZWN0ZWRPbGRIaXN0b3J5UmVmcyddOmNoZWNrZWQocm93WydwYXRoJ10scm93KQogbmVlZChkZWNvZGVfaGlzdG9yeV9saXN0KHJlZ2lzdHJ5LGNoZWNrZWQocm9vdC8nc2RrLWhpc3RvcnktcmVmcy5qc29uJylbMF0pPT1yZXN1bHRbJ3Byb3RlY3RlZE9sZEhpc3RvcnlSZWZzJ10sJ3Byb3RlY3RlZF9yb290X2hpc3RvcnlfbGlzdCcpCiBuZWVkKHNoYShjaGVja2VkKHJvb3QvJ29sZC1zY3JpcHRfaG9zdC5weScpWzBdKT09cmVnaXN0cnkuU0RLX0FGVEVSLCdvbGRfc2RrNzNfYnl0ZXMnKQogbmVlZChkb2Mocm9vdC8oJ29sZC0nK3JlZ2lzdHJ5LlBPSU5URVIucmVwbGFjZSgnLycsJ18nKSkpPT17J3NjaGVtYSc6cmVnaXN0cnkuU0NIRU1BLCduYXRpdmVNYW5pZmVzdFNoYTI1Nic6cHJvZmlsZVsncGFyZW50TmF0aXZlJ119YW5kIGRvYyhyb290Lygnb2xkLScrcmVnaXN0cnkuU0RLX1BPSU5URVIucmVwbGFjZSgnLycsJ18nKSkpPT17J3NjaGVtYSc6cmVnaXN0cnkuU0RLX1NDSEVNQSwnbWFuaWZlc3RTaGEyNTYnOnByb2ZpbGVbJ3BhcmVudFNkayddfSwncm9vdF9wb2ludGVyX3ByZWltYWdlcycpCiBqb3VybmFsPWRvYyhzb3VyY2Vfcm9vdC8nam91cm5hbC5qc29uJyk7bmVlZChqb3VybmFsLmdldCgnbWFuaWZlc3Rfc2hhMjU2Jyk9PW5hdGl2ZSBhbmQgam91cm5hbC5nZXQoJ2NvbXBsZXRlJylpcyBUcnVlIGFuZCBsZW4oam91cm5hbC5nZXQoJ2NvbXBsZXRlZCcsW10pKT09cHJvZmlsZVsnY291bnQnXWFuZCBzZXQoam91cm5hbFsnY29tcGxldGVkJ10pPT1zZXQobmV3X3Jvd3MpLCdvcmlnaW5hbF9wYXJlbnRfc291cmNlX2pvdXJuYWwnKQogbGl2ZT17fTtyYXcsZz1jaGVja2VkKGJhc2UvcmVnaXN0cnkuUE9JTlRFUik7bGl2ZVtnWydwYXRoJ11dPWc7bmVlZChyZWdpc3RyeS5kb2MocmF3KT09eydzY2hlbWEnOnJlZ2lzdHJ5LlNDSEVNQSwnbmF0aXZlTWFuaWZlc3RTaGEyNTYnOm5hdGl2ZX0sJ2N1cnJlbnRfbmF0aXZlX3BvaW50ZXInKTtyYXcscz1jaGVja2VkKGJhc2UvcmVnaXN0cnkuU0RLX1BPSU5URVIpO2xpdmVbc1sncGF0aCddXT1zO25lZWQocmVnaXN0cnkuZG9jKHJhdyk9PXsnc2NoZW1hJzpyZWdpc3RyeS5TREtfU0NIRU1BLCdtYW5pZmVzdFNoYTI1Nic6c2RrfSwnY3VycmVudF9zZGtfcG9pbnRlcicpCiBvYnNlcnZlZD1ub3JtYWxfb2JzZXJ2ZXIoKTtuZWVkKG9ic2VydmVkLmdldCgnb2snKWlzIFRydWUgYW5kIG9ic2VydmVkLmdldCgncmVhZE9ubHknKWlzIFRydWUgYW5kIG9ic2VydmVkLmdldCgnc3RhdGUnKT09J2NvbW1pdHRlZCdhbmQgb2JzZXJ2ZWQuZ2V0KCdtYW5pZmVzdFNoYTI1NicpPT1zZGsgYW5kIG9ic2VydmVkLmdldCgnbmF0aXZlTWFuaWZlc3RTaGEyNTYnKT09bmF0aXZlIGFuZCBvYnNlcnZlZC5nZXQoJ25hdGl2ZUZpbGVzVmVyaWZpZWQnKT09cHJvZmlsZVsnY291bnQnXWFuZCBvYnNlcnZlZC5nZXQoJ3Nka1NoYTI1NicpPT1yZWdpc3RyeS5TREtfQUZURVIgYW5kIG9ic2VydmVkLmdldCgnc2RrQ2hhbmdlcycpPT0wIGFuZCBvYnNlcnZlZC5nZXQoJ3JlZ2lzdHJhdGlvbkNoYW5nZXMnKT09MCBhbmQgb2JzZXJ2ZWQuZ2V0KCdtYW5hZ2VyRmlsZXNWZXJpZmllZCcpPT0yLCdub3JtYWxfcmVnaXN0ZXJlZF9vYnNlcnZhdGlvbicpCiBuZWVkKG9ic2VydmVkWyd0cmFuc2l0aW9uUmVjb3JkUmVmJ109PXtrOnJlY29yZHNbc3RyKHJvb3QvJ3Jlc3VsdC5qc29uJyldW2tdZm9yIGsgaW4oJ3BhdGgnLCdzaGEyNTYnLCdieXRlcycpfSwnbm9ybWFsX29ic2VydmF0aW9uX3Jlc3VsdF9qb2luJykKIGZvciBwYXRoLHJlZiBpbiBsaXN0KHJlY29yZHMuaXRlbXMoKSk6Y2hlY2tlZChwYXRoLHJlZikKIG5lZWQoe3N0cihyb290KTppbnZlbnRvcnkocm9vdCksc3RyKHNvdXJjZV9yb290KTppbnZlbnRvcnkoc291cmNlX3Jvb3QpfT09Zmlyc3RfaW52ZW50b3J5LCdoaXN0b3J5X21lbWJlcnNoaXBfcmFjZWQnKQogcmV0dXJuIHsncGFyZW50S2luZCc6J2Z1bmN0aW9uYWwnLCduYXRpdmVNYW5pZmVzdFNoYTI1Nic6bmF0aXZlLCdzZGtNYW5pZmVzdFNoYTI1Nic6c2RrLCdwYXJlbnRDb3VudCc6cHJvZmlsZVsnY291bnQnXSwncm9vdE5hdGl2ZU1hbmlmZXN0U2hhMjU2Jzpwcm9maWxlWydwYXJlbnROYXRpdmUnXSwncm9vdFNka01hbmlmZXN0U2hhMjU2Jzpwcm9maWxlWydwYXJlbnRTZGsnXSwncm9vdE5hdGl2ZUNvdW50JzoxMTMsJ25vcm1hbE9ic2VydmF0aW9uJzpvYnNlcnZlZCwnaW1tdXRhYmxlSGlzdG9yeVJlZnMnOltyIGZvciBwLHIgaW4gcmVjb3Jkcy5pdGVtcygpaWYgcCBub3QgaW4gbGl2ZV0sJ2xpdmVQb2ludGVyUmVmcyc6bGlzdChsaXZlLnZhbHVlcygpKSwnbmV3VGFyZ2V0QWRtaXR0ZWQnOkZhbHNlLCdydW50aW1lT3JTZGtDb250cm9sc1BlcmZvcm1lZCc6RmFsc2UsJ3dyaXRlc1BlcmZvcm1lZCc6RmFsc2V9Cg=='
QA_INSTALLED_TRANSITION = 'IiIiVHlwZWQgY29kZS1vbmx5IGZhbWlseSB0cmFuc2l0aW9uIHRocm91Z2ggdGhlIGV4aXN0aW5nIHNvdXJjZSBvd25lci4KCk5vIGRlc2NyaXB0b3IgYWN0aXZhdGlvbiwgcnVudGltZS9TREsgbGlmZWN5Y2xlLCBpZGVudGl0eSBvciBpbWFnZSB3cml0ZXIuClRoZSBjYWxsZXIgc3VwcGxpZXMgYXV0aGVudGljYXRlZCBvcmlnaW5hbCBvd25lci9vYnNlcnZlciBtb2R1bGVzIGFuZCBob2xkcyBpdHMKZXhpc3RpbmcgaG9zdCBzb3VyY2UgZ2F0ZTsgZXZlcnkgc291cmNlIHByZWltYWdlIGlzIHJldGFpbmVkIGJlZm9yZSBmaXJzdCB3cml0ZS4KIiIiCmltcG9ydCBmY250bCxoYXNobGliLGpzb24sb3Msc3RhdApmcm9tIHBhdGhsaWIgaW1wb3J0IFBhdGgKU0NIRU1BPSdkZXYueGVub2lkLmZ1bmN0aW9uYWwtc291cmNlLXRyYW5zaXRpb24vdjEnCmRlZiBwcm9jX2lkZW50aXR5KHBpZCk6CiB0ZXh0PVBhdGgoJy9wcm9jLycrc3RyKHBpZCkrJy9zdGF0JykucmVhZF90ZXh0KCk7dGFpbD10ZXh0W3RleHQucmZpbmQoJyknKSsyOl0uc3BsaXQoKTtyZXR1cm4geydwaWQnOmludChwaWQpLCdzdGFydFRpY2tzJzp0YWlsWzE5XX0KZGVmIGNsb3NlZF9vd25lcihvd25lcik6CiB0cnk6Y3VycmVudD1wcm9jX2lkZW50aXR5KG93bmVyWydwaWQnXSkKIGV4Y2VwdCAoRmlsZU5vdEZvdW5kRXJyb3IsUHJvY2Vzc0xvb2t1cEVycm9yKTpjdXJyZW50PU5vbmUKIG5lZWQoY3VycmVudCE9b3duZXIsJ3ByZXZpb3VzX293bmVyX2FjdGl2ZScpCmRlZiBuZWVkKHYsYyk6CiBpZiBub3QgdjpyYWlzZSBSdW50aW1lRXJyb3IoJ2Z1bmN0aW9uYWxfc291cmNlXycrYykKZGVmIHNoYShiKTpyZXR1cm4gaGFzaGxpYi5zaGEyNTYoYikuaGV4ZGlnZXN0KCkKZGVmIGVuYyh2KTpyZXR1cm4oanNvbi5kdW1wcyh2LHNvcnRfa2V5cz1UcnVlLHNlcGFyYXRvcnM9KCcsJywnOicpLGFsbG93X25hbj1GYWxzZSkrJ1xuJykuZW5jb2RlKCkKZGVmIGJhc2ljKHIpOnJldHVybntrOnJba11mb3IgayBpbigncGF0aCcsJ3NoYTI1NicsJ2J5dGVzJyl9CmRlZiByZWYocmVnaXN0cnkscGF0aCxvd25lcik6CiByYXcsbW9kZT1yZWdpc3RyeS5yZWd1bGFyKFBhdGgocGF0aCksb3duZXI9b3duZXIpO3M9UGF0aChwYXRoKS5sc3RhdCgpO3JldHVybiByYXcseydwYXRoJzpzdHIocGF0aCksJ3NoYTI1Nic6c2hhKHJhdyksJ2J5dGVzJzpsZW4ocmF3KSwnbW9kZSc6bW9kZSwnZnVsbDknOltzLnN0X2RldixzLnN0X2lubyxzLnN0X21vZGUscy5zdF91aWQscy5zdF9naWQscy5zdF9ubGluayxzLnN0X3NpemUscy5zdF9tdGltZV9ucyxzLnN0X2N0aW1lX25zXX0KZGVmIHNhdmUocmVnaXN0cnksb3AsbmFtZSx2YWx1ZSk6CiByYXc9dmFsdWUgaWYgdHlwZSh2YWx1ZSlpcyBieXRlcyBlbHNlIGVuYyh2YWx1ZSk7cD1vcC9uYW1lCiB3aXRoIG9zLmZkb3Blbihvcy5vcGVuKHAsb3MuT19XUk9OTFl8b3MuT19DUkVBVHxvcy5PX0VYQ0x8b3MuT19OT0ZPTExPVywwbzYwMCksJ3diJylhcyBmOmYud3JpdGUocmF3KTtmLmZsdXNoKCk7b3MuZnN5bmMoZi5maWxlbm8oKSkKIHJlZ2lzdHJ5LnN5bmMob3ApO25lZWQocmVnaXN0cnkucmVndWxhcihwKVswXT09cmF3LCdkdXJhYmxlX3JlYWRiYWNrJyk7cmV0dXJuIHJlZihyZWdpc3RyeSxwLDApWzFdCmRlZiB2ZXJpZnlfc291cmNlcyhyZWdpc3RyeSx1cHN0cmVhbSxuYXRpdmVfcmF3LCosb3duZXI9MCk6CiBwaW49c2hhKG5hdGl2ZV9yYXcpO209cmVnaXN0cnkuZG9jKG5hdGl2ZV9yYXcpCiBrbm93bj17dlsnbmF0aXZlJ11mb3IgdiBpbihyZWdpc3RyeS5mYW1pbHkoaylmb3IgayBpbiByZWdpc3RyeS5GVU5DVElPTkFMX0ZBTUlMSUVTKX0KIG5lZWQocGluIGluIGtub3duIGFuZCBsZW4obVsnZmlsZXMnXSlpbigxMTUsMTE2KWFuZCBsZW4oe3JbJ3BhdGgnXWZvciByIGluIG1bJ2ZpbGVzJ119KT09bGVuKG1bJ2ZpbGVzJ10pLCdrbm93bl9zb3VyY2VfZmFtaWx5JykKIGZvciByb3cgaW4gbVsnZmlsZXMnXToKICBwPVBhdGgocm93WydwYXRoJ10pO25lZWQobm90IHAuaXNfYWJzb2x1dGUoKWFuZCBhbGwodiBub3QgaW4oJy4uJywnLicpZm9yIHYgaW4gcC5wYXJ0cyksJ3NvdXJjZV9wYXRoJykKICByYXcsbW9kZT1yZWdpc3RyeS5yZWd1bGFyKFBhdGgodXBzdHJlYW0pL3Asb3duZXI9b3duZXIpCiAgbmVlZChzaGEocmF3KT09cm93WydzaGEyNTYnXWFuZCBsZW4ocmF3KT09cm93WydieXRlcyddYW5kIG1vZGU9PWludChyb3dbJ21vZGUnXSw4KSwnc291cmNlX2NoYW5nZWQnKQogcmV0dXJuIHsnb2snOlRydWUsJ25hdGl2ZU1hbmlmZXN0U2hhMjU2JzpwaW4sJ25hdGl2ZUZpbGVzVmVyaWZpZWQnOmxlbihtWydmaWxlcyddKX0KZGVmIHNlbGVjdGVkKHJlZ2lzdHJ5LGJhc2UsKixvd25lcj0wKToKIHJhdyxfPXJlZ2lzdHJ5LnJlZ3VsYXIoUGF0aChiYXNlKS9yZWdpc3RyeS5TREtfUE9JTlRFUixvd25lcj1vd25lcik7dmFsdWU9cmVnaXN0cnkuZG9jKHJhdykKIG5lZWQodmFsdWVbJ3NjaGVtYSddPT1yZWdpc3RyeS5TREtfU0NIRU1BLCdzZGtfcG9pbnRlcicpO3JldHVybiB2YWx1ZVsnbWFuaWZlc3RTaGEyNTYnXQpkZWYgb2JzZXJ2ZV9yZWdpc3RlcmVkKGJhc2UsdXBzdHJlYW0scmVnaXN0cnksb2xkX29ic2VydmVyLCosb3duZXI9MCk6CiAiIiJOZXcgZXhhY3QgZmFtaWxpZXMgaGF2ZSB0aGVpciBvd24gdHJ1dGhmdWwgbGluZWFnZTsgb2xkIGZhbWlsaWVzIHJldGFpbgogdGhlIG9yaWdpbmFsIG9ic2VydmVyLiBObyBjYWxsYmFjayBzdWJzdGl0dXRlcyB0aGUgbmV3LWZhbWlseSB2ZXJpZmllci4KICIiIgogc2RrPXNlbGVjdGVkKHJlZ2lzdHJ5LGJhc2Usb3duZXI9b3duZXIpCiBpZiBzZGsgbm90IGluIHJlZ2lzdHJ5LkZVTkNUSU9OQUxfRkFNSUxJRVM6cmV0dXJuIG9sZF9vYnNlcnZlcigpCiBuYXRpdmU9cmVnaXN0cnkuZmFtaWx5KHNkaylbJ25hdGl2ZSddO3BhY2thZ2U9UGF0aChiYXNlKS5wYXJlbnQvJ2dyYXBoaWNzLWFkZG9uLW92ZXJsYXlzJy9uYXRpdmUKIG5hdGl2ZV9yYXcsXz1yZWdpc3RyeS5yZWd1bGFyKHBhY2thZ2UvJ25hdGl2ZS1tYW5pZmVzdC5qc29uJyxvd25lcj1vd25lcik7bmVlZChzaGEobmF0aXZlX3Jhdyk9PW5hdGl2ZSwnbWFuaWZlc3RfcGluJyk7dmVyaWZpZWQ9dmVyaWZ5X3NvdXJjZXMocmVnaXN0cnksdXBzdHJlYW0sbmF0aXZlX3Jhdyxvd25lcj1vd25lcikKIHJlZ2lzdHJ5Ll9zZGtfcGFja2FnZShQYXRoKGJhc2UpLG93bmVyPW93bmVyKQogZ3JhcGhpY3MsXz1yZWdpc3RyeS5yZWd1bGFyKFBhdGgoYmFzZSkvcmVnaXN0cnkuUE9JTlRFUixvd25lcj1vd25lcik7bmVlZChyZWdpc3RyeS5kb2MoZ3JhcGhpY3MpPT17J3NjaGVtYSc6cmVnaXN0cnkuU0NIRU1BLCduYXRpdmVNYW5pZmVzdFNoYTI1Nic6bmF0aXZlfSwnZ3JhcGhpY3NfcmVnaXN0cmF0aW9uJykKIGZvciBuYW1lLHJvdyBpbiByZWdpc3RyeS5yb3dzKHJlZ2lzdHJ5LmRvYyhuYXRpdmVfcmF3KSkuaXRlbXMoKToKICByYXcsbW9kZT1yZWdpc3RyeS5yZWd1bGFyKFBhdGgoYmFzZSkvbmFtZSxvd25lcj1vd25lcik7bmVlZChzaGEocmF3KT09cm93WydzaGEyNTYnXWFuZCBsZW4ocmF3KT09cm93WydieXRlcyddYW5kIG1vZGU9PWludChyb3dbJ21vZGUnXSw4KSwnbWFuYWdlcl9oZWxwZXJfY2hhbmdlZCcpCiByZWNvcmRfcGF0aD1QYXRoKGJhc2UpLnBhcmVudC8nZnVuY3Rpb25hbC1zb3VyY2UtaGlzdG9yeScvc2RrLydyZXN1bHQuanNvbic7cmF3LF89cmVnaXN0cnkucmVndWxhcihyZWNvcmRfcGF0aCxvd25lcj1vd25lcik7cj1yZWdpc3RyeS5kb2MocmF3KQogbmVlZChyWydzY2hlbWEnXT09U0NIRU1BIGFuZCByWydvayddaXMgVHJ1ZSBhbmQgclsncGhhc2UnXT09J2NvbW1pdHRlZCdhbmQgclsnYWZ0ZXJOYXRpdmVNYW5pZmVzdFNoYTI1NiddPT1uYXRpdmUgYW5kIHJbJ2FmdGVyU2RrTWFuaWZlc3RTaGEyNTYnXT09c2RrCiAgICAgIGFuZCByWydiZWZvcmVTZGtNYW5pZmVzdFNoYTI1NiddPT1yZWdpc3RyeS5GVU5DVElPTkFMX0ZBTUlMSUVTW3Nka11bJ3BhcmVudCddLCd0cmFuc2l0aW9uX3JlY29yZCcpCiBmb3Igb2xkcmVmIGluIHJbJ3Byb3RlY3RlZE9sZEhpc3RvcnlSZWZzJ106CiAgXyxhY3R1YWw9cmVmKHJlZ2lzdHJ5LG9sZHJlZlsncGF0aCddLG93bmVyKTtuZWVkKGFjdHVhbD09b2xkcmVmLCdvbGRfaGlzdG9yeV9jaGFuZ2VkJykKIG9sZF9yYXcsXz1yZWdpc3RyeS5yZWd1bGFyKFBhdGgoclsnb3JpZ2luYWxPYnNlcnZhdGlvblJlZiddWydwYXRoJ10pLG93bmVyPW93bmVyKTtuZWVkKHNoYShvbGRfcmF3KT09clsnb3JpZ2luYWxPYnNlcnZhdGlvblJlZiddWydzaGEyNTYnXWFuZCBsZW4ob2xkX3Jhdyk9PXJbJ29yaWdpbmFsT2JzZXJ2YXRpb25SZWYnXVsnYnl0ZXMnXSwnb3JpZ2luYWxfb2JzZXJ2YXRpb25fY2hhbmdlZCcpCiBvbGQ9cmVnaXN0cnkuZG9jKG9sZF9yYXcpO25lZWQob2xkLmdldCgnb2snKWlzIFRydWUgYW5kIG9sZC5nZXQoJ3JlYWRPbmx5JylpcyBUcnVlIGFuZCBvbGQuZ2V0KCdzdGF0ZScpPT0nY29tbWl0dGVkJwogIGFuZCBvbGQuZ2V0KCdtYW5pZmVzdFNoYTI1NicpPT1yWydiZWZvcmVTZGtNYW5pZmVzdFNoYTI1NiddYW5kIG9sZC5nZXQoJ25hdGl2ZUZpbGVzVmVyaWZpZWQnKT09MTEzCiAgYW5kIG9sZC5nZXQoJ3Nka0NoYW5nZXMnKT09MCBhbmQgb2xkLmdldCgncmVnaXN0cmF0aW9uQ2hhbmdlcycpPT0wLCdvcmlnaW5hbF9vYnNlcnZhdGlvbl9zY29wZScpCiAjIFJlYWwgb3JpZ2luYWwgc291cmNlIGFwcGx5IG11c3QgaGF2ZSBjb21wbGV0ZWQgaXRzIG93biByZXRhaW5lZCBqb3VybmFsLgogam91cm5hbF9wYXRoPVBhdGgodXBzdHJlYW0pLycueGVub2lkL25hdGl2ZS1zb3VyY2UtYnVuZGxlcycvbmF0aXZlLydqb3VybmFsLmpzb24nO2pvdXJuYWxfcmF3LF89cmVnaXN0cnkucmVndWxhcihqb3VybmFsX3BhdGgsb3duZXI9b3duZXIpO2pvdXJuYWw9cmVnaXN0cnkuZG9jKGpvdXJuYWxfcmF3KQogbmVlZChqb3VybmFsLmdldCgnbWFuaWZlc3Rfc2hhMjU2Jyk9PW5hdGl2ZSBhbmQgam91cm5hbC5nZXQoJ2NvbXBsZXRlJylpcyBUcnVlIGFuZCBzZXQoam91cm5hbC5nZXQoJ2NvbXBsZXRlZCcsW10pKT09e3hbJ3BhdGgnXWZvciB4IGluIHJlZ2lzdHJ5LmRvYyhuYXRpdmVfcmF3KVsnZmlsZXMnXX1hbmQgbGVuKGpvdXJuYWwuZ2V0KCdjb21wbGV0ZWQnLFtdKSk9PWxlbihyZWdpc3RyeS5kb2MobmF0aXZlX3JhdylbJ2ZpbGVzJ10pLCdvcmlnaW5hbF9zb3VyY2Vfam91cm5hbCcpCiByZXR1cm4geyoqdmVyaWZpZWQsJ3JlYWRPbmx5JzpUcnVlLCdzdGF0ZSc6J2NvbW1pdHRlZCcsJ21hbmlmZXN0U2hhMjU2JzpzZGssJ3Nka1NoYTI1Nic6cmVnaXN0cnkuU0RLX0FGVEVSLCdzZGtDaGFuZ2VzJzowLCdyZWdpc3RyYXRpb25DaGFuZ2VzJzowLCdtYW5hZ2VyRmlsZXNWZXJpZmllZCc6MiwndHJhbnNpdGlvblJlY29yZFJlZic6YmFzaWMocmVmKHJlZ2lzdHJ5LHJlY29yZF9wYXRoLG93bmVyKVsxXSl9CgpkZWYgcHJvbW90ZSh1cHN0cmVhbSxiYXNlLG5ld19uYXRpdmVfcmF3LG5ld19zZGtfcmF3LHBheWxvYWQscGFyZW50X3JhdyxyZWdpc3RyeSxzb3VyY2Vfb3duZXIsYnVuZGxlLG9sZF9vYnNlcnZlciwqLGFzc2VydF9xdWllc2NlbnQsYXNzZXJ0X3ByZXNlcnZlZCxvd25lcj0wKToKICIiIlRoZSBvcmlnaW5hbCBjaGVja2VkIGFwcGx5LnB5IG1vZHVsZSBzdXBwbGllcyBsb2FkL2luc3BlY3QvX2FwcGx5X2xvY2tlZC4KCiBTREs3MyBieXRlcyBhcmUgbmV2ZXIgY2hhbmdlZC4gYXNzZXJ0X3ByZXNlcnZlZCBjaGVja3MgdGhlIGNhbGxlcidzIGZyb3plbgogcnVubmluZy9zdG9wcGVkIGJpbmRpbmdzLCBVVUlEcywgaW5wdXQvY29uZmlnIGFuZCBTREsgaW50ZW50IGJlZm9yZS9hZnRlci4KIERlc2NyaXB0b3IgQUJTRU5DRSBpcyBtYW5kYXRvcnkgZm9yIHRoaXMgY29kZS1vbmx5IHBoYXNlLgogIiIiCiB1cHN0cmVhbSxiYXNlPVBhdGgodXBzdHJlYW0pLFBhdGgoYmFzZSk7c2RrPXNoYShuZXdfc2RrX3Jhdyk7bmVlZChzZGsgaW4gcmVnaXN0cnkuRlVOQ1RJT05BTF9GQU1JTElFUywna25vd25fc2RrX2ZhbWlseScpO2ZhbWlseT1yZWdpc3RyeS5mYW1pbHkoc2RrKTtuYXRpdmU9ZmFtaWx5WyduYXRpdmUnXTtuZWVkKHNoYShuZXdfbmF0aXZlX3Jhdyk9PW5hdGl2ZSwnbmF0aXZlX3BhaXInKQogcGFyZW50PXJlZ2lzdHJ5LmRvYyhwYXJlbnRfcmF3KTtuZXc9cmVnaXN0cnkuZG9jKG5ld19uYXRpdmVfcmF3KTtuZWVkKGxlbihwYXJlbnRbJ2ZpbGVzJ10pPT0xMTMgYW5kIGxlbihuZXdbJ2ZpbGVzJ10paW4oMTE1LDExNiksJ2NvdW50cycpCiBleHBlY3RlZF9wYXJlbnQ9cmVnaXN0cnkuRlVOQ1RJT05BTF9GQU1JTElFU1tzZGtdWydwYXJlbnQnXTtvcD1iYXNlLnBhcmVudC8nZnVuY3Rpb25hbC1zb3VyY2UtaGlzdG9yeScvc2RrCiBuZWVkKG5vdCBvcy5wYXRoLmxleGlzdHMob3ApLCd0cmFuc2l0aW9uX2NvbnN1bWVkJyk7bmVlZChub3Qgb3MucGF0aC5sZXhpc3RzKFBhdGgoJy9vcHQveGVub2lkLWZsZWV0L2lucHV0LWFkZG9uL3ByZXN0YXJ0Lmpzb24nKSksJ2FjdGl2ZV9kZXNjcmlwdG9yX3JlZnVzZWQnKQogYXNzZXJ0X3F1aWVzY2VudCgpO2Fzc2VydF9wcmVzZXJ2ZWQoKTsKIGlmIG5vdCBvcy5wYXRoLmxleGlzdHMob3AucGFyZW50KTpyZWdpc3RyeS5kaXJlY3Rvcnkob3AucGFyZW50LnBhcmVudCxvd25lcj1vd25lcik7b3AucGFyZW50Lm1rZGlyKG1vZGU9MG83MDApO3JlZ2lzdHJ5LnN5bmMob3AucGFyZW50LnBhcmVudCkKIHJlZ2lzdHJ5LmRpcmVjdG9yeShvcC5wYXJlbnQsb3duZXI9b3duZXIpO29wLm1rZGlyKG1vZGU9MG83MDApO3JlZ2lzdHJ5LnN5bmMob3AucGFyZW50KQogc2F2ZShyZWdpc3RyeSxvcCwnb3duZXIuanNvbicseydvd25lcic6cHJvY19pZGVudGl0eShvcy5nZXRwaWQoKSksJ3NjaGVtYSc6U0NIRU1BLCdzZGsnOnNkaywnbmF0aXZlJzpuYXRpdmV9KQogd2l0aCBzb3VyY2Vfb3duZXIubG9ja2VkKHVwc3RyZWFtKWFzIHNvdXJjZV9zdGF0ZToKICBmZD1vcy5vcGVuKGJhc2UvJy5pbnN0YWxsZXItbG9jaycsb3MuT19SRFdSfG9zLk9fTk9GT0xMT1cpCiAgdHJ5OgogICBzPW9zLmZzdGF0KGZkKTtuZWVkKHN0YXQuU19JU1JFRyhzLnN0X21vZGUpYW5kIHMuc3RfdWlkPT1vd25lciBhbmQgcy5zdF9ubGluaz09MSBhbmQgbm90IHMuc3RfbW9kZSYwbzAyMiwnaW5zdGFsbGVyX2xvY2snKTtmY250bC5mbG9jayhmZCxmY250bC5MT0NLX1NIfGZjbnRsLkxPQ0tfTkIpCiAgIGFzc2VydF9xdWllc2NlbnQoKTthc3NlcnRfcHJlc2VydmVkKCk7bmVlZChzZWxlY3RlZChyZWdpc3RyeSxiYXNlLG93bmVyPW93bmVyKT09ZXhwZWN0ZWRfcGFyZW50LCdwYXJlbnRfc2RrX3BvaW50ZXInKQogICBvcmlnaW5hbD1vbGRfb2JzZXJ2ZXIoKTtuZWVkKG9yaWdpbmFsLmdldCgnb2snKWlzIFRydWUgYW5kIG9yaWdpbmFsLmdldCgncmVhZE9ubHknKWlzIFRydWUgYW5kIG9yaWdpbmFsLmdldCgnc3RhdGUnKT09J2NvbW1pdHRlZCdhbmQgb3JpZ2luYWwuZ2V0KCdtYW5pZmVzdFNoYTI1NicpPT1leHBlY3RlZF9wYXJlbnQKICAgIGFuZCBvcmlnaW5hbC5nZXQoJ25hdGl2ZUZpbGVzVmVyaWZpZWQnKT09MTEzIGFuZCBvcmlnaW5hbC5nZXQoJ3Nka0NoYW5nZXMnKT09MCBhbmQgb3JpZ2luYWwuZ2V0KCdyZWdpc3RyYXRpb25DaGFuZ2VzJyk9PTAsJ29yaWdpbmFsX29ic2VydmVyX25vdF9yZWFkeScpCiAgIG9sZF9vYnNlcnZhdGlvbj1zYXZlKHJlZ2lzdHJ5LG9wLCdvcmlnaW5hbC1vYnNlcnZhdGlvbi5qc29uJyxvcmlnaW5hbCkKICAgb2xkZyxfPXJlZ2lzdHJ5LnJlZ3VsYXIoYmFzZS9yZWdpc3RyeS5QT0lOVEVSLG93bmVyPW93bmVyKTtuZWVkKHJlZ2lzdHJ5LmRvYyhvbGRnKT09eydzY2hlbWEnOnJlZ2lzdHJ5LlNDSEVNQSwnbmF0aXZlTWFuaWZlc3RTaGEyNTYnOnNoYShwYXJlbnRfcmF3KX0sJ3BhcmVudF9ncmFwaGljc19wb2ludGVyJykKICAgb2xkcyxfPXJlZ2lzdHJ5LnJlZ3VsYXIoYmFzZS9yZWdpc3RyeS5TREtfUE9JTlRFUixvd25lcj1vd25lcik7c2NyaXB0LHNjcmlwdG1vZGU9cmVnaXN0cnkucmVndWxhcihiYXNlLydzY3JpcHRfaG9zdC5weScsb3duZXI9b3duZXIpO25lZWQoc2hhKHNjcmlwdCk9PXJlZ2lzdHJ5LlNES19BRlRFUiBhbmQgc2NyaXB0bW9kZT09MG83NTUsJ3Nka19ieXRlcycpCiAgICMgVmFsaWRhdGUgdGhlIENPTVBMRVRFIHdyaXRlciBCT00gdXNpbmcgdGhlIG9yaWdpbmFsIGluc3BlY3QgcGxhbi4KICAgY2hlY2tlZD1zb3VyY2Vfb3duZXIubG9hZF9idW5kbGUoUGF0aChidW5kbGUpLG5hdGl2ZSk7bmVlZChjaGVja2VkPT1uZXcsJ3NvdXJjZV9idW5kbGUnKQogICBpbml0aWFsX3BsYW49c291cmNlX293bmVyLmluc3BlY3QodXBzdHJlYW0sbmV3KQogICBwYXJlbnRfcGF0aHM9e3JbJ3BhdGgnXWZvciByIGluIHBhcmVudFsnZmlsZXMnXX0KICAgZm9yIGl0ZW0gaW4gaW5pdGlhbF9wbGFuOgogICAgaWYgaXRlbVsncmVjb3JkJ11bJ3BhdGgnXW5vdCBpbiBwYXJlbnRfcGF0aHM6CiAgICAgbmVlZChpdGVtWydiZWZvcmVfc2hhMjU2J11pbiBpdGVtWydyZWNvcmQnXVsnYmVmb3JlX3NoYTI1NiddYW5kKGl0ZW1bJ2JlZm9yZSddaXMgTm9uZSBvciBpdGVtWydiZWZvcmVfbW9kZSddPT1pbnQoaXRlbVsncmVjb3JkJ11bJ21vZGUnXSw4KSksJ3VubWFuYWdlZF9zb3VyY2VfcHJlaW1hZ2UnKQogICBjaGFuZ2VkPXt4WydyZWNvcmQnXVsncGF0aCddZm9yIHggaW4gaW5pdGlhbF9wbGFuIGlmIHhbJ2NoYW5nZSddfQogICBuZWVkKHNldChwYXlsb2FkKT09Y2hhbmdlZHx7J0BtYW5hZ2VyL3FhX2dyYXBoaWNzLnB5J30sJ2V4YWN0X2NoYW5nZWRfcGF5bG9hZF9ib20nKQogICBmb3IgaXRlbSBpbiBpbml0aWFsX3BsYW46CiAgICBpZiBpdGVtWydjaGFuZ2UnXTpuZWVkKHNoYShwYXlsb2FkW2l0ZW1bJ3JlY29yZCddWydwYXRoJ11dKT09aXRlbVsncmVjb3JkJ11bJ3NoYTI1NiddYW5kIGxlbihwYXlsb2FkW2l0ZW1bJ3JlY29yZCddWydwYXRoJ11dKT09aXRlbVsncmVjb3JkJ11bJ2J5dGVzJ10sJ3NvdXJjZV9wYXlsb2FkJykKICAgbmVlZChzaGEocGF5bG9hZFsnQG1hbmFnZXIvcWFfZ3JhcGhpY3MucHknXSk9PW5ld1sncm9vdGZzX2dyYXBoaWNzX2FkZG9uJ11bJ3NoYTI1NiddLCdxYV9wYXlsb2FkX3BpbicpCiAgICMgU21hbGwgc291cmNlL21ldGFkYXRhIHByZWltYWdlcywgbmV2ZXIgYSBmYWtlIHVzZXJkYXRhIGJhY2t1cC4KICAgcHJvdGVjdGVkPVtdO2JhY2t1cHM9e30KICAgZm9yIHJvdyBpbiBwYXJlbnRbJ2ZpbGVzJ106CiAgICByYXcsbW9kZT1yZWdpc3RyeS5yZWd1bGFyKHVwc3RyZWFtL3Jvd1sncGF0aCddLG93bmVyPW93bmVyKTtuZWVkKHNoYShyYXcpPT1yb3dbJ3NoYTI1NiddYW5kIGxlbihyYXcpPT1yb3dbJ2J5dGVzJ11hbmQgbW9kZT09aW50KHJvd1snbW9kZSddLDgpLCdwYXJlbnRfc291cmNlcycpCiAgIGZvciBwYXRoIGluIHBheWxvYWQ6CiAgICBpZiBwYXRoLnN0YXJ0c3dpdGgoJ0BtYW5hZ2VyLycpOmNvbnRpbnVlCiAgICB0YXJnZXQ9dXBzdHJlYW0vcGF0aAogICAgaWYgb3MucGF0aC5sZXhpc3RzKHRhcmdldCk6cmF3LGN1cnJlbnQ9cmVmKHJlZ2lzdHJ5LHRhcmdldCxvd25lcik7YmFja3Vwc1twYXRoXT1zYXZlKHJlZ2lzdHJ5LG9wLCdiZWZvcmUtJytzaGEocGF0aC5lbmNvZGUoKSkscmF3KTtiYWNrdXBzW3BhdGhdWydvcmlnaW5hbE1vZGUnXT1jdXJyZW50Wydtb2RlJ10KICAgIGVsc2U6YmFja3Vwc1twYXRoXT17J3ByZXNlbnQnOkZhbHNlfQogICBmb3IgbmFtZSBpbihyZWdpc3RyeS5QT0lOVEVSLHJlZ2lzdHJ5LlNES19QT0lOVEVSLCdzY3JpcHRfaG9zdC5weScpOgogICAgXyxvbGRyZWY9cmVmKHJlZ2lzdHJ5LGJhc2UvbmFtZSxvd25lcik7cHJvdGVjdGVkLmFwcGVuZChvbGRyZWYpO3NhdmUocmVnaXN0cnksb3AsJ29sZC0nK25hbWUucmVwbGFjZSgnLycsJ18nKSxyZWdpc3RyeS5yZWd1bGFyKGJhc2UvbmFtZSxvd25lcj1vd25lcilbMF0pCiAgICMgU291cmNlL1NESyBwb2ludGVyIGZpbGVzIGxlZ2l0aW1hdGVseSBjaGFuZ2U7IHRoZWlyIGltbXV0YWJsZSBiYWNrdXBzIGFuZAogICAjIG9yaWdpbmFsIFNESyBieXRlcywgcmF0aGVyIHRoYW4gbXV0YWJsZSBsaXZlIHBvaW50ZXJzLCBhbmNob3IgbGluZWFnZS4KICAgaGlzdG9yeT1bcmVmKHJlZ2lzdHJ5LG9wLygnb2xkLScrbmFtZS5yZXBsYWNlKCcvJywnXycpKSxvd25lcilbMV1mb3IgbmFtZSBpbihyZWdpc3RyeS5QT0lOVEVSLHJlZ2lzdHJ5LlNES19QT0lOVEVSLCdzY3JpcHRfaG9zdC5weScpXQogICBzYXZlKHJlZ2lzdHJ5LG9wLCduZXh0LW1hbmlmZXN0Lmpzb24nLG5ld19uYXRpdmVfcmF3KTtzYXZlKHJlZ2lzdHJ5LG9wLCduZXh0LXNkay1tYW5pZmVzdC5qc29uJyxuZXdfc2RrX3Jhdyk7c2F2ZShyZWdpc3RyeSxvcCwncGFyZW50LW1hbmlmZXN0Lmpzb24nLHBhcmVudF9yYXcpO3NhdmUocmVnaXN0cnksb3AsJ3NvdXJjZS1iYWNrdXBzLmpzb24nLGJhY2t1cHMpO3NhdmUocmVnaXN0cnksb3AsJ3NvdXJjZS13cml0ZS1pbnRlbnQuanNvbicseyduYXRpdmUnOm5hdGl2ZSwnc2RrJzpzZGssJ2F1dG9tYXRpY1JldHJ5JzpGYWxzZSwnZGVzY3JpcHRvckFjdGl2YXRpb24nOkZhbHNlfSkKICAgcWE9cGF5bG9hZC5nZXQoJ0BtYW5hZ2VyL3FhX2dyYXBoaWNzLnB5Jyk7bmVlZChxYSBpcyBub3QgTm9uZSwncWFfcGF5bG9hZCcpCiAgIHByaW9ycWEsb2xkcWFtb2RlPXJlZ2lzdHJ5LnJlZ3VsYXIoYmFzZS8ncWFfZ3JhcGhpY3MucHknLG93bmVyPW93bmVyKTtzYXZlKHJlZ2lzdHJ5LG9wLCdxYS5iZWZvcmUnLHByaW9ycWEpO3NhdmUocmVnaXN0cnksb3AsJ3FhLm1vZGUuanNvbicseydtb2RlJzpvbGRxYW1vZGV9KQogICAjIFRoZSBjb21wbGV0ZSBvcmlnaW5hbCBpbnN0YWxsIGhpc3RvcnkgcmVtYWlucyBpbW11dGFibGUgYW5kIG9ic2VydmVkLgogICBmb3Iga2luZCBpbignc2RrLWNvbXBhdC1pbnN0YWxsJywnc2RrLW5hdGl2ZS1yZWdpc3RyYXRpb24nKToKICAgIGhpc3Rvcnlfcm9vdD1iYXNlLnBhcmVudC9raW5kL2V4cGVjdGVkX3BhcmVudAogICAgaWYgbm90IG9zLnBhdGgubGV4aXN0cyhoaXN0b3J5X3Jvb3QpOmNvbnRpbnVlCiAgICByZWdpc3RyeS5kaXJlY3RvcnkoaGlzdG9yeV9yb290LG93bmVyPW93bmVyKQogICAgZmlsZXM9W3AgZm9yIHAgaW4gaGlzdG9yeV9yb290LnJnbG9iKCcqJylpZiBwLmlzX2ZpbGUoKW9yIHAuaXNfc3ltbGluaygpXTtuZWVkKGxlbihmaWxlcyk8PTEyOCwnaGlzdG9yeV9ib3VuZCcpCiAgICBmb3IgcGF0aCBpbiBmaWxlczpoaXN0b3J5LmFwcGVuZChyZWYocmVnaXN0cnkscGF0aCxvd25lcilbMV0pCiAgIG5lZWQobGVuKGhpc3RvcnkpPjMsJ29yaWdpbmFsX2luc3RhbGxfaGlzdG9yeV9taXNzaW5nJykKICAgc2F2ZShyZWdpc3RyeSxvcCwnc2RrLWhpc3RvcnktcmVmcy5qc29uJyxoaXN0b3J5KQogICAjIFRoZSBvcmlnaW5hbCBvYnNlcnZlciB1c2VkIGl0cyBub3JtYWwgU0ggd2hpbGUgb3VyIFNIIHByZXZlbnRlZCBTREsKICAgIyBtZXRhZGF0YSB3cml0ZXJzLiBVcGdyYWRlIHRoaXMgc2FtZSBGRCBhbmQgcmVjaGVjayBhbGwgY2FwdHVyZWQgZmFjdHMuCiAgIGZjbnRsLmZsb2NrKGZkLGZjbnRsLkxPQ0tfRVh8ZmNudGwuTE9DS19OQikKICAgZm9yIG9sZHJlZiBpbiBwcm90ZWN0ZWQraGlzdG9yeToKICAgIF8sb2JzZXJ2ZWQ9cmVmKHJlZ2lzdHJ5LG9sZHJlZlsncGF0aCddLG93bmVyKTtuZWVkKG9ic2VydmVkPT1vbGRyZWYsJ3Nka19tZXRhZGF0YV9yYWNlZCcpCiAgIGFzc2VydF9xdWllc2NlbnQoKTthc3NlcnRfcHJlc2VydmVkKCk7bmVlZChub3Qgb3MucGF0aC5sZXhpc3RzKFBhdGgoJy9vcHQveGVub2lkLWZsZWV0L2lucHV0LWFkZG9uL3ByZXN0YXJ0Lmpzb24nKSksJ2Rlc2NyaXB0b3JfYXBwZWFyZWQnKQogICAjIFVzZSB0aGUgb3JpZ2luYWwgbG9ja2VkIHByaW1pdGl2ZTsgbmV2ZXIgcmVjdXJzaXZlbHkgYWNxdWlyZSBpdHMgZmxvY2suCiAgIGNoZWNrZWQ9c291cmNlX293bmVyLmxvYWRfYnVuZGxlKFBhdGgoYnVuZGxlKSxuYXRpdmUpO25lZWQoY2hlY2tlZD09bmV3LCdzb3VyY2VfYnVuZGxlJykKICAgYmVmb3JlPXNvdXJjZV9vd25lci5pbnNwZWN0KHVwc3RyZWFtLG5ldyk7bmVlZChiZWZvcmU9PWluaXRpYWxfcGxhbiwnc291cmNlX3BsYW5fcmFjZWQnKTtzYXZlKHJlZ2lzdHJ5LG9wLCdvcmlnaW5hbC1zb3VyY2UtcHJlY2hlY2suanNvbicseydvayc6VHJ1ZSwnY2hlY2snOlRydWUsJ2ZpbGVzJzpsZW4oYmVmb3JlKSwnY2hhbmdlcyc6c3VtKHhbJ2NoYW5nZSddZm9yIHggaW4gYmVmb3JlKSwnbWFuaWZlc3Rfc2hhMjU2JzpuYXRpdmV9KQogICBwbGFuPXNvdXJjZV9vd25lci5fYXBwbHlfbG9ja2VkKHVwc3RyZWFtLFBhdGgoYnVuZGxlKSxuYXRpdmUsbmV3LHNvdXJjZV9zdGF0ZSkKICAgYXBwbGllZD17J29rJzpUcnVlLCdjaGVjayc6RmFsc2UsJ2ZpbGVzJzpsZW4ocGxhbiksJ2NoYW5nZXMnOnN1bSh4WydjaGFuZ2UnXWZvciB4IGluIHBsYW4pLCdtYW5pZmVzdF9zaGEyNTYnOm5hdGl2ZX07c2F2ZShyZWdpc3RyeSxvcCwnb3JpZ2luYWwtc291cmNlLWFwcGx5Lmpzb24nLGFwcGxpZWQpCiAgIHZlcmlmeV9zb3VyY2VzKHJlZ2lzdHJ5LHVwc3RyZWFtLG5ld19uYXRpdmVfcmF3LG93bmVyPW93bmVyKQogICAjIE1hbmFnZXIgUUEgc291cmNlIGlzIHVwZGF0ZWQgYnkgdGhlIHNhbWUgZXhpc3Rpbmcgc291cmNlIG93bmVyLCBTREs3MyBpcyBub3QuCiAgIHNvdXJjZV9vd25lci5hdG9taWMoYmFzZS8ncWFfZ3JhcGhpY3MucHknLHFhLDBvNjQ0KQogICBoZWxwZXJzPXtuYW1lOnJlZ2lzdHJ5LnJlZ3VsYXIoYmFzZS9uYW1lLG93bmVyPW93bmVyKVswXWZvciBuYW1lIGluIHJlZ2lzdHJ5Lk5BTUVTfTtyZWdpc3RyeS5yZWdpc3RlcihiYXNlLG5ld19uYXRpdmVfcmF3LGhlbHBlcnMsb3duZXI9b3duZXIpCiAgIHJlZ2lzdHJ5LnJlZ2lzdGVyX2Z1bmN0aW9uYWwoYmFzZSxuZXdfc2RrX3JhdyxzY3JpcHQsb3duZXI9b3duZXIscHJldmlvdXNfbWFuaWZlc3Rfc2hhMjU2PWV4cGVjdGVkX3BhcmVudCkKICAgYXNzZXJ0X3F1aWVzY2VudCgpO2Fzc2VydF9wcmVzZXJ2ZWQoKTtuZWVkKHJlZ2lzdHJ5LnJlZ3VsYXIoYmFzZS8nc2NyaXB0X2hvc3QucHknLG93bmVyPW93bmVyKT09KHNjcmlwdCxzY3JpcHRtb2RlKSwnc2RrX2NoYW5nZWQnKQogICByZXN1bHQ9eydzY2hlbWEnOlNDSEVNQSwnb2snOlRydWUsJ3BoYXNlJzonY29tbWl0dGVkJywnYmVmb3JlTmF0aXZlTWFuaWZlc3RTaGEyNTYnOnNoYShwYXJlbnRfcmF3KSwnYmVmb3JlU2RrTWFuaWZlc3RTaGEyNTYnOmV4cGVjdGVkX3BhcmVudCwnYWZ0ZXJOYXRpdmVNYW5pZmVzdFNoYTI1Nic6bmF0aXZlLCdhZnRlclNka01hbmlmZXN0U2hhMjU2JzpzZGssCiAgICAnb3JpZ2luYWxPYnNlcnZhdGlvblJlZic6b2xkX29ic2VydmF0aW9uLCdwcm90ZWN0ZWRPbGRIaXN0b3J5UmVmcyc6aGlzdG9yeSwnZGVzY3JpcHRvckFic2VudCc6VHJ1ZSwncnVudGltZU9yU2RrQ29udHJvbHNQZXJmb3JtZWQnOkZhbHNlLCdjb250cm9sUGxhbmVSZWxvYWRSZXF1aXJlZCc6VHJ1ZSwnc291cmNlVW5kb1JlcXVpcmVzSW5hY3RpdmVSZXZpZXdlZFJlc3RvcmF0aW9uJzpUcnVlfQogICBzYXZlKHJlZ2lzdHJ5LG9wLCdyZXN1bHQuanNvbicscmVzdWx0KTtyZXR1cm4gcmVzdWx0CiAgZmluYWxseTpvcy5jbG9zZShmZCkKCmRlZiB1bmRvX2NvZGVfb25seSh1cHN0cmVhbSxiYXNlLHNkayxyZWdpc3RyeSxzb3VyY2Vfb3duZXIsKixhc3NlcnRfcXVpZXNjZW50LGFzc2VydF9wcmVzZXJ2ZWQsb3duZXI9MCk6CiAgICBiYXNlPVBhdGgoYmFzZSk7b3A9YmFzZS5wYXJlbnQvJ2Z1bmN0aW9uYWwtc291cmNlLWhpc3RvcnknL3NkawogICAgcmVzdWx0PXJlZ2lzdHJ5LmRvYyhyZWdpc3RyeS5yZWd1bGFyKG9wLydyZXN1bHQuanNvbicsb3duZXI9b3duZXIpWzBdKTtuZWVkKHJlc3VsdC5nZXQoJ29rJylpcyBUcnVlIGFuZCByZXN1bHQuZ2V0KCdwaGFzZScpPT0nY29tbWl0dGVkJywnY29tcGxldGVkX3RyYW5zaXRpb25fcmVxdWlyZWQnKQogICAgcmV0dXJuIHJlY292ZXJfcGFydGlhbCh1cHN0cmVhbSxiYXNlLHNkayxyZWdpc3RyeSxzb3VyY2Vfb3duZXIsYXNzZXJ0X3F1aWVzY2VudD1hc3NlcnRfcXVpZXNjZW50LGFzc2VydF9wcmVzZXJ2ZWQ9YXNzZXJ0X3ByZXNlcnZlZCxvd25lcj1vd25lcikKCmRlZiByZWNvdmVyX3BhcnRpYWwodXBzdHJlYW0sYmFzZSxzZGsscmVnaXN0cnksc291cmNlX293bmVyLCosYXNzZXJ0X3F1aWVzY2VudCxhc3NlcnRfcHJlc2VydmVkLG93bmVyPTApOgogIiIiT25lIGV4cGxpY2l0IHNvdXJjZS1vbmx5IHJlY292ZXJ5LCBpbmNsdWRpbmcgaW50ZXJydXB0ZWQgcHJvbW90aW9ucy4KCiBFdmVyeSBsaXZlIHRhcmdldCBtdXN0IGJlIGV4YWN0bHkgaXRzIGJhY2tlZCBCRUZPUkUgb3IgZGVjbGFyZWQgQUZURVIuIFVua25vd24KIGJ5dGVzLCBtb2RlcywgcG9pbnRlcnMgb3IgYW4gYWN0aXZlIGZvcm1lciBvd25lciByZWZ1c2UgYmVmb3JlIGFueSByZXN0b3JhdGlvbi4KIEZhaWxlZCBhdHRlbXB0cyBhbmQgb3JpZ2luYWwgYXBwbHkgam91cm5hbHMgcmVtYWluIGhpc3RvcmljYWwsIG5ldmVyIGRlbGV0ZWQuCiAiIiIKIHVwc3RyZWFtLGJhc2U9UGF0aCh1cHN0cmVhbSksUGF0aChiYXNlKTtuZWVkKHNkayBpbiByZWdpc3RyeS5GVU5DVElPTkFMX0ZBTUlMSUVTLCdrbm93bl9mYW1pbHknKQogbmVlZChub3Qgb3MucGF0aC5sZXhpc3RzKFBhdGgoJy9vcHQveGVub2lkLWZsZWV0L2lucHV0LWFkZG9uL3ByZXN0YXJ0Lmpzb24nKSksJ2FjdGl2ZV9kZXNjcmlwdG9yX3JlZnVzZWQnKQogb3A9YmFzZS5wYXJlbnQvJ2Z1bmN0aW9uYWwtc291cmNlLWhpc3RvcnknL3Nkazt1b3A9b3AvJ3JlY292ZXJ5JztuZWVkKG5vdCBvcy5wYXRoLmxleGlzdHModW9wKSwncmVjb3ZlcnlfY29uc3VtZWQnKQogYWN0b3I9cmVnaXN0cnkuZG9jKHJlZ2lzdHJ5LnJlZ3VsYXIob3AvJ293bmVyLmpzb24nLG93bmVyPW93bmVyKVswXSk7bmVlZChhY3Rvclsnc2RrJ109PXNkayBhbmQgYWN0b3JbJ25hdGl2ZSddPT1yZWdpc3RyeS5mYW1pbHkoc2RrKVsnbmF0aXZlJ10sJ293bmVyX3Njb3BlJyk7Y2xvc2VkX293bmVyKGFjdG9yWydvd25lciddKQogaW50ZW50PXJlZ2lzdHJ5LmRvYyhyZWdpc3RyeS5yZWd1bGFyKG9wLydzb3VyY2Utd3JpdGUtaW50ZW50Lmpzb24nLG93bmVyPW93bmVyKVswXSk7bmVlZChpbnRlbnQ9PXsnbmF0aXZlJzphY3RvclsnbmF0aXZlJ10sJ3Nkayc6c2RrLCdhdXRvbWF0aWNSZXRyeSc6RmFsc2UsJ2Rlc2NyaXB0b3JBY3RpdmF0aW9uJzpGYWxzZX0sJ2ludGVudF9zY29wZScpCiBwcmV2aW91cz1yZWdpc3RyeS5yZWd1bGFyKG9wLydwYXJlbnQtbWFuaWZlc3QuanNvbicsb3duZXI9b3duZXIpWzBdO2ZvbGxvd2luZz1yZWdpc3RyeS5yZWd1bGFyKG9wLyduZXh0LW1hbmlmZXN0Lmpzb24nLG93bmVyPW93bmVyKVswXQogbmVlZChzaGEoZm9sbG93aW5nKT09YWN0b3JbJ25hdGl2ZSddLCduZXh0X21hbmlmZXN0X3BpbicpO3BhcmVudD1yZWdpc3RyeS5kb2MocHJldmlvdXMpO25ldz1yZWdpc3RyeS5kb2MoZm9sbG93aW5nKTtyb3dzPXtyWydwYXRoJ106ciBmb3IgciBpbiBuZXdbJ2ZpbGVzJ119O29sZHJvd3M9e3JbJ3BhdGgnXTpyIGZvciByIGluIHBhcmVudFsnZmlsZXMnXX0KIGJhY2t1cHM9cmVnaXN0cnkuZG9jKHJlZ2lzdHJ5LnJlZ3VsYXIob3AvJ3NvdXJjZS1iYWNrdXBzLmpzb24nLG93bmVyPW93bmVyKVswXSk7bmVlZChzZXQoYmFja3Vwcyk9PXtwIGZvciBwIGluIHJvd3MgaWYgcCBub3QgaW4gb2xkcm93cyBvciByb3dzW3BdWydzaGEyNTYnXSE9b2xkcm93c1twXVsnc2hhMjU2J119LCdiYWNrdXBfYm9tJykKIGJlZm9yZV9xYT1yZWdpc3RyeS5yZWd1bGFyKG9wLydxYS5iZWZvcmUnLG93bmVyPW93bmVyKVswXTtxYV9tb2RlPXJlZ2lzdHJ5LmRvYyhyZWdpc3RyeS5yZWd1bGFyKG9wLydxYS5tb2RlLmpzb24nLG93bmVyPW93bmVyKVswXSlbJ21vZGUnXTtvbGRnPXJlZ2lzdHJ5LnJlZ3VsYXIob3AvKCdvbGQtJytyZWdpc3RyeS5QT0lOVEVSKSxvd25lcj1vd25lcilbMF07b2xkcz1yZWdpc3RyeS5yZWd1bGFyKG9wLygnb2xkLScrcmVnaXN0cnkuU0RLX1BPSU5URVIpLG93bmVyPW93bmVyKVswXQogbmVlZChzaGEoYmVmb3JlX3FhKT09cGFyZW50Wydyb290ZnNfZ3JhcGhpY3NfYWRkb24nXVsnc2hhMjU2J11hbmQgcWFfbW9kZT09aW50KHBhcmVudFsncm9vdGZzX2dyYXBoaWNzX2FkZG9uJ11bJ21vZGUnXSw4KSwncWFfYmFja3VwX3Njb3BlJykKIGV4cGVjdGVkX3BhcmVudD1yZWdpc3RyeS5GVU5DVElPTkFMX0ZBTUlMSUVTW3Nka11bJ3BhcmVudCddO25lZWQocmVnaXN0cnkuZG9jKG9sZGcpPT17J3NjaGVtYSc6cmVnaXN0cnkuU0NIRU1BLCduYXRpdmVNYW5pZmVzdFNoYTI1Nic6c2hhKHByZXZpb3VzKX1hbmQgcmVnaXN0cnkuZG9jKG9sZHMpPT17J3NjaGVtYSc6cmVnaXN0cnkuU0RLX1NDSEVNQSwnbWFuaWZlc3RTaGEyNTYnOmV4cGVjdGVkX3BhcmVudH0sJ29sZF9wb2ludGVyX3Njb3BlJykKIHJlc3RvcmU9e30KIGZvciBwYXRoLGIgaW4gYmFja3Vwcy5pdGVtcygpOgogIGlmIGIuZ2V0KCdwcmVzZW50JylpcyBGYWxzZTpyZXN0b3JlW3BhdGhdPShOb25lLE5vbmUpCiAgZWxzZToKICAgcmF3LGFjdHVhbD1yZWYocmVnaXN0cnksYlsncGF0aCddLG93bmVyKTtuZWVkKGFsbChhY3R1YWxba109PWJba11mb3IgayBpbigncGF0aCcsJ3NoYTI1NicsJ2J5dGVzJywnZnVsbDknKSksJ2JhY2t1cF9jaGFuZ2VkJykKICAgaWYgcGF0aCBpbiBvbGRyb3dzOm5lZWQoc2hhKHJhdyk9PW9sZHJvd3NbcGF0aF1bJ3NoYTI1NiddYW5kIGxlbihyYXcpPT1vbGRyb3dzW3BhdGhdWydieXRlcyddYW5kIGJbJ29yaWdpbmFsTW9kZSddPT1pbnQob2xkcm93c1twYXRoXVsnbW9kZSddLDgpLCdvcmlnaW5hbF9zb3VyY2VfYmFja3VwX3Njb3BlJykKICAgZWxzZTpuZWVkKHNoYShyYXcpaW4gcm93c1twYXRoXVsnYmVmb3JlX3NoYTI1NiddYW5kIGJbJ29yaWdpbmFsTW9kZSddPT1pbnQocm93c1twYXRoXVsnbW9kZSddLDgpLCd1bm1hbmFnZWRfYmFja3VwX3Njb3BlJykKICAgcmVzdG9yZVtwYXRoXT0ocmF3LGJbJ29yaWdpbmFsTW9kZSddKQogYXNzZXJ0X3F1aWVzY2VudCgpO2Fzc2VydF9wcmVzZXJ2ZWQoKQogd2l0aCBzb3VyY2Vfb3duZXIubG9ja2VkKHVwc3RyZWFtKToKICBmZD1vcy5vcGVuKGJhc2UvJy5pbnN0YWxsZXItbG9jaycsb3MuT19SRFdSfG9zLk9fTk9GT0xMT1cpCiAgdHJ5OgogICBmY250bC5mbG9jayhmZCxmY250bC5MT0NLX0VYfGZjbnRsLkxPQ0tfTkIpO2Nsb3NlZF9vd25lcihhY3Rvclsnb3duZXInXSk7YXNzZXJ0X3F1aWVzY2VudCgpO2Fzc2VydF9wcmVzZXJ2ZWQoKQogICBoaXN0b3J5PWpzb24ubG9hZHMocmVnaXN0cnkucmVndWxhcihvcC8nc2RrLWhpc3RvcnktcmVmcy5qc29uJyxvd25lcj1vd25lcilbMF0pCiAgIG5lZWQodHlwZShoaXN0b3J5KWlzIGxpc3QgYW5kIGxlbihoaXN0b3J5KT4zLCdvbGRfaGlzdG9yeV9zY29wZScpCiAgIGZvciBvbGRyZWYgaW4gaGlzdG9yeToKICAgIF8sb2JzZXJ2ZWQ9cmVmKHJlZ2lzdHJ5LG9sZHJlZlsncGF0aCddLG93bmVyKTtuZWVkKG9ic2VydmVkPT1vbGRyZWYsJ29sZF9oaXN0b3J5X2NoYW5nZWQnKQogICBzY3JpcHQsbW9kZT1yZWdpc3RyeS5yZWd1bGFyKGJhc2UvJ3NjcmlwdF9ob3N0LnB5Jyxvd25lcj1vd25lcik7bmVlZChzaGEoc2NyaXB0KT09cmVnaXN0cnkuU0RLX0FGVEVSIGFuZCBtb2RlPT0wbzc1NSwnc2RrX2NoYW5nZWQnKQogICBmb3IgbmFtZSxvbGQsYWZ0ZXIgaW4oKHJlZ2lzdHJ5LlBPSU5URVIsb2xkZyx7J3NjaGVtYSc6cmVnaXN0cnkuU0NIRU1BLCduYXRpdmVNYW5pZmVzdFNoYTI1Nic6YWN0b3JbJ25hdGl2ZSddfSksKHJlZ2lzdHJ5LlNES19QT0lOVEVSLG9sZHMseydzY2hlbWEnOnJlZ2lzdHJ5LlNES19TQ0hFTUEsJ21hbmlmZXN0U2hhMjU2JzpzZGt9KSk6CiAgICByYXcsbW9kZT1yZWdpc3RyeS5yZWd1bGFyKGJhc2UvbmFtZSxvd25lcj1vd25lcik7bmVlZChtb2RlPT0wbzYwMCBhbmQocmVnaXN0cnkuZG9jKHJhdyk9PXJlZ2lzdHJ5LmRvYyhvbGQpb3IgcmVnaXN0cnkuZG9jKHJhdyk9PWFmdGVyKSwndW5rbm93bl9wb2ludGVyJykKICAgbGl2ZT17fQogICBmb3IgcGF0aCxyb3cgaW4gcm93cy5pdGVtcygpOgogICAgcD11cHN0cmVhbS9wYXRoO2N1cnJlbnQ9cmVnaXN0cnkucmVndWxhcihwLG93bmVyPW93bmVyKWlmIG9zLnBhdGgubGV4aXN0cyhwKWVsc2UoTm9uZSxOb25lKQogICAgaWYgcGF0aCBpbiByZXN0b3JlOgogICAgIGFmdGVyPShyb3dbJ3NoYTI1NiddLHJvd1snYnl0ZXMnXSxpbnQocm93Wydtb2RlJ10sOCkpO2JlZm9yZT1yZXN0b3JlW3BhdGhdO3N0YXRlPShzaGEoY3VycmVudFswXSksbGVuKGN1cnJlbnRbMF0pLGN1cnJlbnRbMV0paWYgY3VycmVudFswXWlzIG5vdCBOb25lIGVsc2UoTm9uZSwwLE5vbmUpCiAgICAgcHJpb3I9KHNoYShiZWZvcmVbMF0pLGxlbihiZWZvcmVbMF0pLGJlZm9yZVsxXSlpZiBiZWZvcmVbMF1pcyBub3QgTm9uZSBlbHNlKE5vbmUsMCxOb25lKTtuZWVkKHN0YXRlIGluKHByaW9yLGFmdGVyKSwndW5rbm93bl9zb3VyY2Vfc3RhdGUnKQogICAgZWxzZTpuZWVkKGN1cnJlbnRbMF1pcyBub3QgTm9uZSBhbmQgc2hhKGN1cnJlbnRbMF0pPT1vbGRyb3dzW3BhdGhdWydzaGEyNTYnXWFuZCBjdXJyZW50WzFdPT1pbnQob2xkcm93c1twYXRoXVsnbW9kZSddLDgpLCd1bmNoYW5nZWRfc291cmNlX2RyaWZ0JykKICAgIGxpdmVbcGF0aF09Y3VycmVudAogICBxYSxtb2RlPXJlZ2lzdHJ5LnJlZ3VsYXIoYmFzZS8ncWFfZ3JhcGhpY3MucHknLG93bmVyPW93bmVyKTtuZWVkKChxYT09YmVmb3JlX3FhIGFuZCBtb2RlPT1xYV9tb2RlKW9yKHNoYShxYSk9PW5ld1sncm9vdGZzX2dyYXBoaWNzX2FkZG9uJ11bJ3NoYTI1NiddYW5kIG1vZGU9PWludChuZXdbJ3Jvb3Rmc19ncmFwaGljc19hZGRvbiddWydtb2RlJ10sOCkpLCd1bmtub3duX3FhX3N0YXRlJykKICAgIyBQcmVzZXJ2ZSB0aGUgY29tcGxldGUgaW50ZXJydXB0ZWQgc3RhdGUgZHVyYWJseSBiZWZvcmUgcmVzdG9yYXRpb24uCiAgIHVvcC5ta2Rpcihtb2RlPTBvNzAwKTtyZWdpc3RyeS5zeW5jKG9wKQogICBmb3IgcGF0aCBpbiByZXN0b3JlOgogICAgcmF3LGN1cnJlbnRfbW9kZT1saXZlW3BhdGhdCiAgICBpZiByYXcgaXMgbm90IE5vbmU6c2F2ZShyZWdpc3RyeSx1b3AsJ2ludGVycnVwdGVkLScrc2hhKHBhdGguZW5jb2RlKCkpLHJhdykKICAgc2F2ZShyZWdpc3RyeSx1b3AsJ2ludGVycnVwdGVkLXFhLnB5JyxxYSkKICAgZm9yIG5hbWUgaW4ocmVnaXN0cnkuUE9JTlRFUixyZWdpc3RyeS5TREtfUE9JTlRFUik6c2F2ZShyZWdpc3RyeSx1b3AsJ2ludGVycnVwdGVkLScrbmFtZSxyZWdpc3RyeS5yZWd1bGFyKGJhc2UvbmFtZSxvd25lcj1vd25lcilbMF0pCiAgIHNhdmUocmVnaXN0cnksdW9wLCdyZWNvdmVyeS1pbnRlbnQuanNvbicseydyZXN0b3JlUGFyZW50JzpzaGEocHJldmlvdXMpLCdydW50aW1lT3JTZGtDb250cm9scyc6RmFsc2UsJ2F1dG9tYXRpY1JldHJ5JzpGYWxzZX0pCiAgIGFzc2VydF9xdWllc2NlbnQoKTthc3NlcnRfcHJlc2VydmVkKCkKICAgZm9yIHBhdGgsKHJhdyxjdXJyZW50X21vZGUpaW4gcmVzdG9yZS5pdGVtcygpOgogICAgdGFyZ2V0PXVwc3RyZWFtL3BhdGgKICAgIGlmIHJhdyBpcyBOb25lOgogICAgIGlmIG9zLnBhdGgubGV4aXN0cyh0YXJnZXQpOnRhcmdldC51bmxpbmsoKTtyZWdpc3RyeS5zeW5jKHRhcmdldC5wYXJlbnQpCiAgICBlbHNlOnNvdXJjZV9vd25lci5hdG9taWModGFyZ2V0LHJhdyxjdXJyZW50X21vZGUpCiAgIHNvdXJjZV9vd25lci5hdG9taWMoYmFzZS8ncWFfZ3JhcGhpY3MucHknLGJlZm9yZV9xYSxxYV9tb2RlKQogICByZWdpc3RyeS5wdWJsaXNoKGJhc2UvcmVnaXN0cnkuUE9JTlRFUixvbGRnLDBvNjAwKTtyZWdpc3RyeS5wdWJsaXNoKGJhc2UvcmVnaXN0cnkuU0RLX1BPSU5URVIsb2xkcywwbzYwMCkKICAgZm9yIHJvdyBpbiBwYXJlbnRbJ2ZpbGVzJ106CiAgICByYXcsbW9kZT1yZWdpc3RyeS5yZWd1bGFyKHVwc3RyZWFtL3Jvd1sncGF0aCddLG93bmVyPW93bmVyKTtuZWVkKHNoYShyYXcpPT1yb3dbJ3NoYTI1NiddYW5kIGxlbihyYXcpPT1yb3dbJ2J5dGVzJ11hbmQgbW9kZT09aW50KHJvd1snbW9kZSddLDgpLCdwYXJlbnRfcmVzdG9yZV9yZWFkYmFjaycpCiAgIGZvciBwYXRoLChyYXcsXylpbiByZXN0b3JlLml0ZW1zKCk6CiAgICBpZiByYXcgaXMgTm9uZTpuZWVkKG5vdCBvcy5wYXRoLmxleGlzdHModXBzdHJlYW0vcGF0aCksJ25ld19zb3VyY2Vfbm90X3JlbW92ZWQnKQogICByZWdpc3RyeS5fc2RrX3BhY2thZ2UoYmFzZSxvd25lcj1vd25lcik7YXNzZXJ0X3F1aWVzY2VudCgpO2Fzc2VydF9wcmVzZXJ2ZWQoKQogICByZXN1bHQ9eydzY2hlbWEnOlNDSEVNQSwnb2snOlRydWUsJ3BoYXNlJzoncHJpb3Itc291cmNlLXJlc3RvcmVkLXNkay1oZWxkJywncnVudGltZU9yU2RrQ29udHJvbHNQZXJmb3JtZWQnOkZhbHNlLCdzZGtSZXN1bWVQZXJtaXR0ZWQnOkZhbHNlLCdwYXJ0aWFsSGlzdG9yeVJldGFpbmVkJzpUcnVlLCduZXdDb21wb25lbnRRdWFsaWZpY2F0aW9uQ2xhaW1lZCc6RmFsc2V9O3NhdmUocmVnaXN0cnksdW9wLCdyZXN1bHQuanNvbicscmVzdWx0KTtyZXR1cm4gcmVzdWx0CiAgZmluYWxseTpvcy5jbG9zZShmZCkK'
_QA_OLD_PROMOTE = promote
_QA_OLD_OBSERVE = observe_registered
_QA_OLD_RECOVER = recover_partial
_QA_OLD_UNDO = undo_code_only

def _qa_target():
 need(QA_TARGET is not None,'qa_target_held');return QA_TARGET

def _qa_module(encoded,pin,name):
 raw=_qa_base64.b64decode(encoded,validate=True);need(sha(raw)==pin,'qa_parent_helper_pin');m=_qa_types.ModuleType(name);m.__file__=name+'.py';exec(compile(raw,m.__file__,'exec'),m.__dict__);return m

def _qa_sources():
 need(QA_PARENT_VALIDATOR is not None and QA_INSTALLED_TRANSITION is not None,'qa_parent_sources_held')
 return(_qa_module(QA_PARENT_VALIDATOR,'b0577c8488a24641c957a54c2de6df64970a828402493a608c1f88ef0f44147d','_frozen_functional_parent_validator'),_qa_module(QA_INSTALLED_TRANSITION,'6b0069f0babca281556709c5f31dadb94ea7d5b1a70b1ca4314523065a5a4dc7','_actually_installed_functional_parent_transition'))

def _qa_parent_admission(base,upstream,registry,parent_raw,evidence,old_observer,owner):
 target=_qa_target();need(type(evidence)is dict and set(evidence)=={'sdkManifestRaw','expectedRefs'}and type(evidence['sdkManifestRaw'])is bytes and sha(evidence['sdkManifestRaw'])==target['parentSdk'],'qa_parent_evidence_required')
 validator,installed=_qa_sources()
 proof=validator.validate_functional_parent(base,upstream,registry,installed,parent_raw,evidence['sdkManifestRaw'],expected_refs=evidence['expectedRefs'],normal_observer=old_observer,owner=owner)
 need(proof['parentKind']=='functional'and proof['nativeManifestSha256']==target['parentNative']and proof['sdkManifestSha256']==target['parentSdk']and proof['parentCount']==115 and proof['rootNativeCount']==113 and proof['newTargetAdmitted']is False and proof['runtimeOrSdkControlsPerformed']is False and proof['writesPerformed']is False,'qa_parent_admission_scope')
 return proof

def _qa_list_document(registry,raw):
 # Only the two declared list-valued QA history files use this reader.
 # Preserve the actual registry's recursive duplicate-key rejection.
 need(type(raw)is bytes and 0<len(raw)<=4*1024**2,'qa_list_bytes')
 wrapped=registry.doc(b'{"items":'+raw+b'}')
 need(type(wrapped)is dict and set(wrapped)=={'items'}and type(wrapped['items'])is list,'qa_list_shape')
 return wrapped['items']

def _qa_parent_record(registry,op,proof_ref,profile,owner):
 raw,actual=ref(registry,proof_ref['path'],owner);need(actual==proof_ref and Path(actual['path'])==op/'functional-parent-proof.json','qa_parent_proof_changed');proof=registry.doc(raw)
 root=SOURCE_PROFILES[profile['parentNative']]
 need(proof['parentKind']=='functional'and proof['nativeManifestSha256']==profile['parentNative']and proof['sdkManifestSha256']==profile['parentSdk']and proof['parentCount']==115 and proof['rootNativeCount']==113 and proof['rootNativeManifestSha256']==root['parentNative']and proof['rootSdkManifestSha256']==root['parentSdk']and proof['newTargetAdmitted']is False and proof['runtimeOrSdkControlsPerformed']is False and proof['writesPerformed']is False,'qa_parent_record_scope')
 observation=registry.doc(registry.regular(op/'original-observation.json',owner=owner)[0]);need(observation==proof['normalObservation'],'qa_parent_normal_observation_changed')
 history=_qa_list_document(registry,registry.regular(op/'sdk-history-refs.json',owner=owner)[0]);need(all(row in history for row in proof['immutableHistoryRefs'])and proof_ref in history,'qa_parent_history_scope')
 return proof

def _qa_prepared_matches(prepared,actual):
 return all(prepared[k]==actual[k]for k in('sha256','bytes','mode'))and prepared['full9'][:8]==actual['full9'][:8]

def _qa_receipt_name(relative,kind):return 'owned-source-'+sha(relative.encode())+'.'+kind+'.json'

def _qa_owned_writer(registry,op,upstream,native,source_owner,backups,plan,owner):
 expected={r['record']['path']:r['record']for r in plan if r['change']};receipts=[]
 def writer(path,data,mode):
  path=Path(path);relative=path.relative_to(upstream).as_posix();need(relative in expected and path==upstream/relative and path.parent.resolve(strict=True)==path.parent,'qa_writer_path');row=expected[relative];backup=backups[relative]
  need(sha(data)==row['sha256']and len(data)==row['bytes']and mode==int(row['mode'],8),'qa_writer_payload')
  def before():
   if backup.get('present')is False:need(not os.path.lexists(path),'qa_writer_before_changed')
   else:
    _,observed=ref(registry,path,owner);need(observed==backup['originalSourceRef'],'qa_writer_before_changed')
  before();prepared_ref={}
  def prepared(temporary):
   temporary=Path(temporary);need(temporary.parent==path.parent and temporary.name.startswith('.'+path.name+'.'),'qa_prepared_path')
   raw,proof=ref(registry,temporary,owner);need(raw==data and proof['mode']==mode,'qa_prepared_payload');prepared_ref.update(proof)
   receipts.append(save(registry,op,_qa_receipt_name(relative,'prepared'),{'relative':relative,'target':str(path),'native':native,'preparedRef':proof}));before()
  source_owner.atomic(path,data,mode,prepared=prepared)
  _,observed=ref(registry,path,owner);need(prepared_ref and _qa_prepared_matches(prepared_ref,observed),'qa_owned_after_changed')
  receipts.append(save(registry,op,_qa_receipt_name(relative,'after'),{'relative':relative,'target':str(path),'native':native,'afterRef':observed}))
 return writer,receipts

def _qa_writer_owned(registry,op,upstream,native,relative,backup,current,before,owner):
 target=upstream/relative;after_path=op/_qa_receipt_name(relative,'after');prepared_path=op/_qa_receipt_name(relative,'prepared')
 if current==before:
  if current[0]is None:need(not os.path.lexists(after_path)and not os.path.lexists(prepared_path),'qa_writer_absence_needs_manual_review')
  else:
   _,observed=ref(registry,target,owner);need(observed==backup['originalSourceRef'],'qa_writer_before_full9_changed')
  return
 _,actual=ref(registry,target,owner)
 if os.path.lexists(after_path):
  record=registry.doc(registry.regular(after_path,owner=owner)[0]);need(set(record)=={'relative','target','native','afterRef'}and record['relative']==relative and record['target']==str(target)and record['native']==native and record['afterRef']==actual,'qa_writer_after_full9_changed');return
 need(os.path.lexists(prepared_path),'qa_writer_after_needs_manual_review');record=registry.doc(registry.regular(prepared_path,owner=owner)[0]);proof=record['preparedRef'];temporary=Path(proof['path'])
 need(set(record)=={'relative','target','native','preparedRef'}and record['relative']==relative and record['target']==str(target)and record['native']==native and temporary.parent==target.parent and temporary.name.startswith('.'+target.name+'.')and not os.path.lexists(temporary)and _qa_prepared_matches(proof,actual),'qa_writer_prepared_identity_changed')

def _qa_metadata_owned(registry,op,base,name,before_bytes,after_doc,before_refs,owner):
 raw,actual=ref(registry,base/name,owner)
 if raw==before_bytes:need(actual==before_refs[str(base/name)],'qa_metadata_before_full9_changed');return
 need(registry.doc(raw)==after_doc,'unknown_pointer');record=registry.doc(registry.regular(op/('owned-metadata-'+sha(name.encode())+'.json'),owner=owner)[0]);need(record=={'name':name,'afterRef':actual},'qa_metadata_after_full9_changed')


def _qa_completed_metadata_receipts(registry,base,op,rows,owner):
 need(type(rows)is list and len(rows)==2,'qa_completed_metadata_scope');names=set()
 for declared in rows:
  raw,actual=ref(registry,declared['path'],owner);need(actual==declared and Path(actual['path']).parent==op,'qa_metadata_receipt_changed');record=registry.doc(raw);need(set(record)=={'name','afterRef'}and record['name']in(registry.POINTER,registry.SDK_POINTER)and record['name']not in names and Path(actual['path'])==op/('owned-metadata-'+sha(record['name'].encode())+'.json')and actual['mode']==0o600,'qa_completed_metadata_scope');names.add(record['name']);_,observed=ref(registry,Path(base)/record['name'],owner);need(observed==record['afterRef'],'qa_completed_metadata_identity_changed')


def _qa_backup_policy(registry,upstream,op,native,owner):
 parent_raw=registry.regular(op/'parent-manifest.json',owner=owner)[0];new_raw=registry.regular(op/'next-manifest.json',owner=owner)[0];profile=source_profile(registry,native);need(sha(parent_raw)==profile['parentNative']and sha(new_raw)==native,'qa_archived_manifest_pins');parent=registry.doc(parent_raw);new=registry.doc(new_raw);need(len(parent['files'])==115 and len(new['files'])==profile['count'],'qa_archived_manifest_counts')
 oldrows={r['path']:r for r in parent['files']};newrows={r['path']:r for r in new['files']};backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'qa_manifest_backup_bom');validate_backup_records(backups);writers=set()
 for relative,record in backups.items():
  row=newrows[relative]
  if record.get('present')is False:
   need(relative not in oldrows and None in row['before_sha256']and record['writeRequired']is True,'qa_manifest_absence_scope');writers.add(relative);continue
  original=record['originalSourceRef'];proof=original['full9'];need(original['path']==str(upstream/relative)and type(proof)is list and len(proof)==9 and all(type(v)is int for v in proof)and proof[6]==original['bytes']and proof[2]&0o777==original['mode'],'qa_manifest_original_ref')
  raw,archived=ref(registry,record['path'],owner);need(record['path']==str(op/('before-'+sha(relative.encode())))and all(archived[k]==record[k]for k in('path','sha256','bytes','full9')),'qa_source_backup_changed')
  if relative in oldrows:
   before=oldrows[relative];need((original['sha256'],original['bytes'],original['mode'])==(before['sha256'],before['bytes'],int(before['mode'],8))and record['writeRequired']is True,'qa_changed_parent_must_write');writers.add(relative)
  else:
   need(original['sha256']in row['before_sha256']and original['mode']==int(row['mode'],8),'qa_new_source_preimage');write=(original['sha256'],original['bytes'],original['mode'])!=(row['sha256'],row['bytes'],int(row['mode'],8));need(record['writeRequired']is write,'qa_new_source_write_scope')
   if write:writers.add(relative)
   else:
    _,observed=ref(registry,upstream/relative,owner);need(observed==original,'qa_nonwriter_full9_changed')
 return backups,writers


def _qa_completed_receipts(registry,upstream,op,rows,native,owner):
 backups,writers=_qa_backup_policy(registry,upstream,op,native,owner);expected={str(op/_qa_receipt_name(relative,kind)):(relative,kind)for relative in writers for kind in('prepared','after')}
 need(type(rows)is list and len(rows)==len(expected)and all(type(r)is dict and type(r.get('path'))is str for r in rows)and {r['path']for r in rows}==set(expected),'qa_write_receipt_bom')
 for declared in rows:
  raw,actual=ref(registry,declared['path'],owner);relative,kind=expected[declared['path']];need(actual==declared and actual['mode']==0o600,'qa_write_receipt_changed');record=registry.doc(raw);field='preparedRef'if kind=='prepared'else'afterRef';target=upstream/relative
  need(type(record)is dict and set(record)=={'relative','target','native',field}and record['relative']==relative and record['target']==str(target)and record['native']==native,'qa_write_receipt_scope');_,observed=ref(registry,target,owner);proof=record[field]
  if kind=='after':need(observed==proof,'qa_completed_source_identity_changed')
  else:
   temporary=Path(proof['path']);need(temporary.parent==target.parent and temporary.name.startswith('.'+target.name+'.')and not os.path.lexists(temporary)and _qa_prepared_matches(proof,observed),'qa_completed_prepared_identity_changed')


SOURCE_PROFILES = {**SOURCE_PROFILES, '3ba56589cbf3eb27a7b5f2e64466696f691d06cd46f86c53d7b4c3cb2abfb211': {'sdk': '5d362d369b13c701c8469dfe2b2f71a3ce8caff1dfafab02844cd496eb9de871', 'parentNative': 'a1fe83627a4ad0823ce3ebdc344b0d0784eb59824301216a070ebe3aa379a03f', 'parentSdk': 'b14f8cbe4aac62401698b4628efceb49ce853fac562d6eb176570966b0fc473f', 'count': 117, 'parentKind': 'functional', 'parentCount': 115}}


def _qa_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0,parent_evidence=None):
 """The original checked apply.py module supplies load/inspect/_apply_locked.

 SDK73 bytes are never changed. assert_preserved checks the caller's frozen
 running/stopped bindings, UUIDs, input/config and SDK intent before/after.
 Descriptor ABSENCE is mandatory for this code-only phase.
 """
 upstream,base=Path(upstream),Path(base);sdk=sha(new_sdk_raw);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_sdk_family');family=registry.family(sdk);native=family['native'];need(sha(new_native_raw)==native,'native_pair')
 profile=source_profile(registry,native);need(sdk==profile['sdk'],'sdk_profile')
 parent=registry.doc(parent_raw);new=registry.doc(new_native_raw);need(sha(parent_raw)==profile['parentNative']and len(parent['files'])==115 and len(new['files'])==profile['count'],'counts')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];op=base.parent/'functional-source-history'/sdk
 need(not os.path.lexists(op),'transition_consumed');need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 assert_quiescent();assert_preserved();
 if not os.path.lexists(op.parent):registry.directory(op.parent.parent,owner=owner);op.parent.mkdir(mode=0o700);registry.sync(op.parent.parent)
 registry.directory(op.parent,owner=owner);op.mkdir(mode=0o700);registry.sync(op.parent)
 save(registry,op,'owner.json',{'owner':proc_identity(os.getpid()),'schema':SCHEMA,'sdk':sdk,'native':native})
 with source_owner.locked(upstream)as source_state:
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   s=os.fstat(fd);need(stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022,'installer_lock');fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
   assert_quiescent();assert_preserved();need(selected(registry,base,owner=owner)==expected_parent,'parent_sdk_pointer')
   parent_proof=_qa_parent_admission(base,upstream,registry,parent_raw,parent_evidence,old_observer,owner)
   original=parent_proof['normalObservation'];old_observation=save(registry,op,'original-observation.json',original)
   parent_proof_ref=save(registry,op,'functional-parent-proof.json',parent_proof)
   save(registry,op,'parent-sdk-manifest.json',parent_evidence['sdkManifestRaw'])
   need(new['rootfs_graphics_addon']==parent['rootfs_graphics_addon']and registry.rows(new)==registry.rows(parent),'qa_manager_metadata_must_not_change')
   oldg,_=registry.regular(base/registry.POINTER,owner=owner);need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(parent_raw)},'parent_graphics_pointer')
   olds,_=registry.regular(base/registry.SDK_POINTER,owner=owner);script,scriptmode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and scriptmode==0o755,'sdk_bytes')
   # Validate the COMPLETE writer BOM using the original inspect plan.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   initial_plan=source_owner.inspect(upstream,new)
   parent_paths={r['path']for r in parent['files']}
   for item in initial_plan:
    if item['record']['path']not in parent_paths:
     need(item['before_sha256']in item['record']['before_sha256']and(item['before']is None or item['before_mode']==int(item['record']['mode'],8)),'unmanaged_source_preimage')
   changed={x['record']['path']for x in initial_plan if x['change']}
   need(set(payload)==changed,'exact_changed_payload_bom')
   for item in initial_plan:
    if item['change']:need(sha(payload[item['record']['path']])==item['record']['sha256']and len(payload[item['record']['path']])==item['record']['bytes'],'source_payload')
   # Small source/metadata preimages, never a fake userdata backup.
   protected=[];backups={}
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_sources')
   backups=backup_sources(registry,op,upstream,parent,new,changed,owner=owner)
   for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py'):
    _,oldref=ref(registry,base/name,owner);protected.append(oldref);save(registry,op,'old-'+name.replace('/','_'),registry.regular(base/name,owner=owner)[0])
   # Source/SDK pointer files legitimately change; their immutable backups and
   # original SDK bytes, rather than mutable live pointers, anchor lineage.
   metadata_before_ref=save(registry,op,'metadata-before-refs.json',protected)
   history=[ref(registry,op/('old-'+name.replace('/','_')),owner)[1]for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py')]
   save(registry,op,'next-manifest.json',new_native_raw);save(registry,op,'next-sdk-manifest.json',new_sdk_raw);save(registry,op,'parent-manifest.json',parent_raw);save(registry,op,'source-backups.json',backups);save(registry,op,'source-write-intent.json',{'native':native,'sdk':sdk,'automaticRetry':False,'descriptorActivation':False,'backupSchema':2,'parentKind':'functional','parentProofRef':parent_proof_ref,'metadataBeforeRef':metadata_before_ref})
   priorqa,oldqamode=registry.regular(base/'qa_graphics.py',owner=owner);need(sha(priorqa)==parent['rootfs_graphics_addon']['sha256']and oldqamode==int(parent['rootfs_graphics_addon']['mode'],8),'qa_parent_bytes_changed');save(registry,op,'qa.before',priorqa);save(registry,op,'qa.mode.json',{'mode':oldqamode})
   # The actual functional115 owner/history/source-journal is the parent.
   # No sdk-compat-install/<functional-sdk> history is invented.
   history.extend(parent_proof['immutableHistoryRefs']);history.extend((parent_proof_ref,metadata_before_ref));history.append(protected[-1])
   unchanged_manager_refs=[]
   for name,row in registry.rows(parent).items():
    _,observed=ref(registry,base/name,owner);need(observed['sha256']==row['sha256']and observed['bytes']==row['bytes']and observed['mode']==int(row['mode'],8),'qa_manager_parent_changed');unchanged_manager_refs.append(observed);history.append(observed)
   need(len(history)>3,'functional_parent_history_missing')
   save(registry,op,'sdk-history-refs.json',history)
   # The original observer used its normal SH while our SH prevented SDK
   # metadata writers. Upgrade this same FD and recheck all captured facts.
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
   for oldref in protected+history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'sdk_metadata_raced')
   assert_quiescent();assert_preserved();need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'descriptor_appeared')
   # Use the original locked primitive; never recursively acquire its flock.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   before=source_owner.inspect(upstream,new);need(before==initial_plan,'source_plan_raced');save(registry,op,'original-source-precheck.json',{'ok':True,'check':True,'files':len(before),'changes':sum(x['change']for x in before),'manifest_sha256':native})
   verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   owned_writer,owned_source_receipts=_qa_owned_writer(registry,op,upstream,native,source_owner,backups,before,owner)
   plan=source_owner._apply_locked(upstream,Path(bundle),native,new,source_state,source_writer=owned_writer)
   applied={'ok':True,'check':False,'files':len(plan),'changes':sum(x['change']for x in plan),'manifest_sha256':native};save(registry,op,'original-source-apply.json',applied)
   verify_sources(registry,upstream,new_native_raw,owner=owner)
   # Manager QA source is updated by the same existing source owner, SDK73 is not.
   for oldref in unchanged_manager_refs:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'qa_unchanged_source_raced')
   helpers={name:registry.regular(base/name,owner=owner)[0]for name in registry.NAMES};registry.register(base,new_native_raw,helpers,owner=owner)
   owned_metadata_receipts=[save(registry,op,'owned-metadata-'+sha(registry.POINTER.encode())+'.json',{'name':registry.POINTER,'afterRef':ref(registry,base/registry.POINTER,owner)[1]})]
   registry.register_functional(base,new_sdk_raw,script,owner=owner,previous_manifest_sha256=expected_parent)
   owned_metadata_receipts.append(save(registry,op,'owned-metadata-'+sha(registry.SDK_POINTER.encode())+'.json',{'name':registry.SDK_POINTER,'afterRef':ref(registry,base/registry.SDK_POINTER,owner)[1]}))
   assert_quiescent();assert_preserved();need(registry.regular(base/'script_host.py',owner=owner)==(script,scriptmode),'sdk_changed')
   result={'schema':SCHEMA,'ok':True,'phase':'committed','beforeNativeManifestSha256':sha(parent_raw),'beforeSdkManifestSha256':expected_parent,'afterNativeManifestSha256':native,'afterSdkManifestSha256':sdk,
    'parentKind':'functional','functionalParentProofRef':parent_proof_ref,'ownedSourceWriteRefs':owned_source_receipts,'ownedMetadataWriteRefs':owned_metadata_receipts,'originalObservationRef':old_observation,'protectedOldHistoryRefs':history,'descriptorAbsent':True,'runtimeOrSdkControlsPerformed':False,'controlPlaneReloadRequired':True,'sourceUndoRequiresInactiveReviewedRestoration':True}
   save(registry,op,'result.json',result);return result
  finally:os.close(fd)

def _qa_observe(base,upstream,registry,old_observer,*,owner=0):
 """New exact families have their own truthful lineage; old families retain
 the original observer. No callback substitutes the new-family verifier.
 """
 sdk=selected(registry,base,owner=owner)
 if sdk not in registry.FUNCTIONAL_FAMILIES:return old_observer()
 native=registry.family(sdk)['native'];package=Path(base).parent/'graphics-addon-overlays'/native
 native_raw,_=registry.regular(package/'native-manifest.json',owner=owner);need(sha(native_raw)==native,'manifest_pin');verified=verify_sources(registry,upstream,native_raw,owner=owner)
 registry._sdk_package(Path(base),owner=owner)
 graphics,_=registry.regular(Path(base)/registry.POINTER,owner=owner);need(registry.doc(graphics)=={'schema':registry.SCHEMA,'nativeManifestSha256':native},'graphics_registration')
 for name,row in registry.rows(registry.doc(native_raw)).items():
  raw,mode=registry.regular(Path(base)/name,owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'manager_helper_changed')
 record_path=Path(base).parent/'functional-source-history'/sdk/'result.json';raw,_=registry.regular(record_path,owner=owner);r=registry.doc(raw)
 need(r['schema']==SCHEMA and r['ok']is True and r['phase']=='committed'and r['afterNativeManifestSha256']==native and r['afterSdkManifestSha256']==sdk
      and r['beforeSdkManifestSha256']==registry.FUNCTIONAL_FAMILIES[sdk]['parent'],'transition_record')
 for oldref in r['protectedOldHistoryRefs']:
  _,actual=ref(registry,oldref['path'],owner);need(actual==oldref,'old_history_changed')
 old_raw,_=registry.regular(Path(r['originalObservationRef']['path']),owner=owner);need(sha(old_raw)==r['originalObservationRef']['sha256']and len(old_raw)==r['originalObservationRef']['bytes'],'original_observation_changed')
 old=registry.doc(old_raw);need(old.get('ok')is True and old.get('readOnly')is True and old.get('state')=='committed'
  and old.get('manifestSha256')==r['beforeSdkManifestSha256']and old.get('nativeFilesVerified')==115 and old.get('nativeManifestSha256')==_qa_target()['parentNative'] and old.get('sdkSha256')==registry.SDK_AFTER and old.get('managerFilesVerified')==2
  and old.get('sdkChanges')==0 and old.get('registrationChanges')==0,'original_observation_scope')
 need(r.get('parentKind')=='functional','qa_record_parent_kind');_qa_parent_record(registry,record_path.parent,r['functionalParentProofRef'],source_profile(registry,native),owner)
 _qa_completed_receipts(registry,Path(upstream),record_path.parent,r['ownedSourceWriteRefs'],native,owner)
 _qa_completed_metadata_receipts(registry,Path(base),record_path.parent,r['ownedMetadataWriteRefs'],owner)
 # Real original source apply must have completed its own retained journal.
 journal_path=Path(upstream)/'.xenoid/native-source-bundles'/native/'journal.json';journal_raw,_=registry.regular(journal_path,owner=owner);journal=registry.doc(journal_raw)
 need(journal.get('manifest_sha256')==native and journal.get('complete')is True and set(journal.get('completed',[]))=={x['path']for x in registry.doc(native_raw)['files']}and len(journal.get('completed',[]))==len(registry.doc(native_raw)['files']),'original_source_journal')
 return {**verified,'readOnly':True,'state':'committed','manifestSha256':sdk,'sdkSha256':registry.SDK_AFTER,'sdkChanges':0,'registrationChanges':0,'managerFilesVerified':2,'transitionRecordRef':basic(ref(registry,record_path,owner)[1])}

def _qa_recover(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 """One explicit source-only recovery, including interrupted promotions.

 Every live target must be exactly its backed BEFORE or declared AFTER. Unknown
 bytes, modes, pointers or an active former owner refuse before any restoration.
 Failed attempts and original apply journals remain historical, never deleted.
 """
 upstream,base=Path(upstream),Path(base);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_family')
 need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 op=base.parent/'functional-source-history'/sdk;uop=op/'recovery';need(not os.path.lexists(uop),'recovery_consumed')
 actor=registry.doc(registry.regular(op/'owner.json',owner=owner)[0]);need(actor['sdk']==sdk and actor['native']==registry.family(sdk)['native'],'owner_scope');closed_owner(actor['owner'])
 intent=registry.doc(registry.regular(op/'source-write-intent.json',owner=owner)[0]);expected_intent={'native':actor['native'],'sdk':sdk,'automaticRetry':False,'descriptorActivation':False,'parentKind':'functional','parentProofRef':intent.get('parentProofRef'),'metadataBeforeRef':intent.get('metadataBeforeRef')}
 modern=intent=={**expected_intent,'backupSchema':2};need(modern,'intent_scope')
 previous=registry.regular(op/'parent-manifest.json',owner=owner)[0];following=registry.regular(op/'next-manifest.json',owner=owner)[0]
 need(sha(following)==actor['native'],'next_manifest_pin');parent=registry.doc(previous);new=registry.doc(following);rows={r['path']:r for r in new['files']};oldrows={r['path']:r for r in parent['files']}
 profile=source_profile(registry,actor['native']);need(sdk==profile['sdk']and sha(previous)==profile['parentNative']and len(parent['files'])==115 and len(new['files'])==profile['count'],'recovery_family_scope')
 backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'backup_bom')
 if modern:validate_backup_records(backups)
 _qa_backup_policy(registry,upstream,op,actor['native'],owner)
 before_qa=registry.regular(op/'qa.before',owner=owner)[0];qa_mode=registry.doc(registry.regular(op/'qa.mode.json',owner=owner)[0])['mode'];oldg=registry.regular(op/('old-'+registry.POINTER),owner=owner)[0];olds=registry.regular(op/('old-'+registry.SDK_POINTER),owner=owner)[0]
 need(sha(before_qa)==parent['rootfs_graphics_addon']['sha256']and qa_mode==int(parent['rootfs_graphics_addon']['mode'],8),'qa_backup_scope')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(previous)}and registry.doc(olds)=={'schema':registry.SDK_SCHEMA,'manifestSha256':expected_parent},'old_pointer_scope')
 restore={}
 for path,b in backups.items():
  if b.get('present')is False:restore[path]=(None,None)
  else:
   raw,actual=ref(registry,b['path'],owner);need(all(actual[k]==b[k]for k in('path','sha256','bytes','full9')),'backup_changed')
   if path in oldrows:need(sha(raw)==oldrows[path]['sha256']and len(raw)==oldrows[path]['bytes']and b['originalMode']==int(oldrows[path]['mode'],8),'original_source_backup_scope')
   else:need(sha(raw)in rows[path]['before_sha256']and b['originalMode']==int(rows[path]['mode'],8),'unmanaged_backup_scope')
   restore[path]=(raw,b['originalMode'])
 assert_quiescent();assert_preserved()
 with source_owner.locked(upstream):
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);closed_owner(actor['owner']);assert_quiescent();assert_preserved()
   history=json.loads(registry.regular(op/'sdk-history-refs.json',owner=owner)[0])
   need(type(history)is list and len(history)>3,'old_history_scope')
   for oldref in history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'old_history_changed')
   metadata_raw,metadata_actual=ref(registry,intent['metadataBeforeRef']['path'],owner);need(metadata_actual==intent['metadataBeforeRef'],'qa_metadata_before_record_changed');metadata_before={r['path']:r for r in _qa_list_document(registry,metadata_raw)}
   _qa_parent_record(registry,op,intent['parentProofRef'],profile,owner)
   script,mode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and mode==0o755,'sdk_changed')
   for name,old,after in((registry.POINTER,oldg,{'schema':registry.SCHEMA,'nativeManifestSha256':actor['native']}),(registry.SDK_POINTER,olds,{'schema':registry.SDK_SCHEMA,'manifestSha256':sdk})):
    raw,mode=registry.regular(base/name,owner=owner);need(mode==0o600 and(registry.doc(raw)==registry.doc(old)or registry.doc(raw)==after),'unknown_pointer')
    _qa_metadata_owned(registry,op,base,name,old,after,metadata_before,owner)
   if modern:verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   live={}
   for path,row in rows.items():
    p=upstream/path;current=registry.regular(p,owner=owner)if os.path.lexists(p)else(None,None)
    if path in restore:
     after=(row['sha256'],row['bytes'],int(row['mode'],8));before=restore[path];state=(sha(current[0]),len(current[0]),current[1])if current[0]is not None else(None,0,None)
     prior=(sha(before[0]),len(before[0]),before[1])if before[0]is not None else(None,0,None);need(state in(prior,after),'unknown_source_state')
     if backups[path].get('writeRequired')is True:_qa_writer_owned(registry,op,upstream,actor['native'],path,backups[path],current,before,owner)
    else:need(current[0]is not None and sha(current[0])==oldrows[path]['sha256']and current[1]==int(oldrows[path]['mode'],8),'unchanged_source_drift')
    live[path]=current
   qa,mode=registry.regular(base/'qa_graphics.py',owner=owner);need((qa==before_qa and mode==qa_mode)or(sha(qa)==new['rootfs_graphics_addon']['sha256']and mode==int(new['rootfs_graphics_addon']['mode'],8)),'unknown_qa_state')
   # Preserve the complete interrupted state durably before restoration.
   uop.mkdir(mode=0o700);registry.sync(op)
   for path in restore:
    raw,current_mode=live[path]
    if raw is not None:save(registry,uop,'interrupted-'+sha(path.encode()),raw)
   save(registry,uop,'interrupted-qa.py',qa)
   for name in(registry.POINTER,registry.SDK_POINTER):save(registry,uop,'interrupted-'+name,registry.regular(base/name,owner=owner)[0])
   save(registry,uop,'recovery-intent.json',{'restoreParent':sha(previous),'runtimeOrSdkControls':False,'automaticRetry':False})
   assert_quiescent();assert_preserved()
   restore_sources(registry,source_owner,upstream,restore,live)
   if (qa,mode)!=(before_qa,qa_mode):source_owner.atomic(base/'qa_graphics.py',before_qa,qa_mode)
   for name,old in((registry.POINTER,oldg),(registry.SDK_POINTER,olds)):
    if registry.regular(base/name,owner=owner)!=(old,0o600):registry.publish(base/name,old,0o600)
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_restore_readback')
   for path,(raw,_)in restore.items():
    if raw is None:need(not os.path.lexists(upstream/path),'new_source_not_removed')
   registry._sdk_package(base,owner=owner);assert_quiescent();assert_preserved()
   result={'schema':SCHEMA,'ok':True,'phase':'prior-source-restored-sdk-held','runtimeOrSdkControlsPerformed':False,'sdkResumePermitted':False,'partialHistoryRetained':True,'newComponentQualificationClaimed':False};save(registry,uop,'result.json',result);return result
  finally:os.close(fd)

def promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0,parent_evidence=None):
 if sha(new_native_raw)!=_qa_target()['native']:
  need(parent_evidence is None,'qa_evidence_for_legacy_family');return _QA_OLD_PROMOTE(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _qa_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner,parent_evidence=parent_evidence)

def observe_registered(base,upstream,registry,old_observer,*,owner=0):
 if selected(registry,base,owner=owner)!=_qa_target()['sdk']:return _QA_OLD_OBSERVE(base,upstream,registry,old_observer,owner=owner)
 return _qa_observe(base,upstream,registry,old_observer,owner=owner)

def recover_partial(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 if sdk!=_qa_target()['sdk']:return _QA_OLD_RECOVER(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _qa_recover(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)

def undo_code_only(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 if sdk!=_qa_target()['sdk']:return _QA_OLD_UNDO(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 op=Path(base).parent/'functional-source-history'/sdk;result=registry.doc(registry.regular(op/'result.json',owner=owner)[0]);need(result.get('ok')is True and result.get('phase')=='committed','completed_transition_required')
 return _qa_recover(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)


# Inert exact public128 root113 path; consumed CBC prefix is unchanged.
PUBLIC128_NATIVE='08906f46c448a336cf617eebbf0ab1c48e7c890333c6c996b53beba0bc4957f1'
PUBLIC128_SDK='996adad4531d6f84551de5ae431f9bd486bdd4f5b3ac20ce84287e1db3b4e488'
SOURCE_PROFILES={**SOURCE_PROFILES,'08906f46c448a336cf617eebbf0ab1c48e7c890333c6c996b53beba0bc4957f1':{'sdk': '996adad4531d6f84551de5ae431f9bd486bdd4f5b3ac20ce84287e1db3b4e488', 'parentNative': '6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f', 'parentSdk': '7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed', 'count': 128}}
def _public128_metadata_receipt(registry,op,base,name,owner):
 return save(registry,op,'owned-metadata-'+sha(name.encode())+'.json',{'name':name,'afterRef':ref(registry,base/name,owner)[1]})
def _public128_metadata_names(registry):return {registry.POINTER,registry.SDK_POINTER,'qa_graphics.py'}
def _public128_completed_metadata(registry,base,op,rows,owner):
 need(type(rows)is list and len(rows)==3,'public128_metadata_receipt_bom');seen=set()
 for declared in rows:
  raw,actual=ref(registry,declared['path'],owner);need(actual==declared and actual['mode']==0o600,'public128_metadata_receipt_changed');record=registry.doc(raw);name=record['name'];need(set(record)=={'name','afterRef'}and name in _public128_metadata_names(registry)and name not in seen and Path(actual['path'])==op/('owned-metadata-'+sha(name.encode())+'.json'),'public128_metadata_receipt_scope');seen.add(name);_,observed=ref(registry,base/name,owner);need(observed==record['afterRef'],'public128_metadata_after_identity_changed')
def _public128_before_metadata(registry,op,base,raw,owner):
 rows=_qa_list_document(registry,raw);names=_public128_metadata_names(registry)|{'script_host.py'}
 need(type(rows)is list and len(rows)==4 and {r['path']for r in rows}=={str(base/n)for n in names},'public128_metadata_before_bom')
 for row in rows:
  name=Path(row['path']).name;old=registry.regular(op/('old-'+name),owner=owner)[0];need((sha(old),len(old))==(row['sha256'],row['bytes'])and row['full9'][6]==row['bytes'],'public128_metadata_before_binding')
 return {r['path']:r for r in rows}
def _public128_metadata_owned(registry,op,base,name,before_bytes,after_doc,before_refs,owner):
 raw,actual=ref(registry,base/name,owner)
 if raw==before_bytes:need(actual==before_refs[str(base/name)],'public128_metadata_before_identity_changed');return
 need(registry.doc(raw)==after_doc,'unknown_pointer');record=registry.doc(registry.regular(op/('owned-metadata-'+sha(name.encode())+'.json'),owner=owner)[0]);need(record=={'name':name,'afterRef':actual},'public128_metadata_after_identity_changed')
def _public128_qa_owned(registry,op,base,raw,mode,before,previous_mode,new,before_refs,owner):
 _,actual=ref(registry,base/'qa_graphics.py',owner)
 if(raw,mode)==(before,previous_mode):need(actual==before_refs[str(base/'qa_graphics.py')],'public128_qa_before_identity_changed');return
 need(sha(raw)==new['rootfs_graphics_addon']['sha256']and mode==int(new['rootfs_graphics_addon']['mode'],8),'unknown_qa_state');record=registry.doc(registry.regular(op/('owned-metadata-'+sha(b'qa_graphics.py')+'.json'),owner=owner)[0]);need(record=={'name':'qa_graphics.py','afterRef':actual},'public128_qa_after_identity_changed')


def _public128_backup_policy(registry,upstream,op,native,owner):
 parent_raw=registry.regular(op/'parent-manifest.json',owner=owner)[0];new_raw=registry.regular(op/'next-manifest.json',owner=owner)[0];profile=source_profile(registry,native);need(sha(parent_raw)==profile['parentNative']and sha(new_raw)==native,'qa_archived_manifest_pins');parent=registry.doc(parent_raw);new=registry.doc(new_raw);need(len(parent['files'])==113 and len(new['files'])==profile['count'],'qa_archived_manifest_counts')
 oldrows={r['path']:r for r in parent['files']};newrows={r['path']:r for r in new['files']};backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'qa_manifest_backup_bom');validate_backup_records(backups);writers=set()
 for relative,record in backups.items():
  row=newrows[relative]
  if record.get('present')is False:
   need(relative not in oldrows and None in row['before_sha256']and record['writeRequired']is True,'qa_manifest_absence_scope');writers.add(relative);continue
  original=record['originalSourceRef'];proof=original['full9'];need(original['path']==str(upstream/relative)and type(proof)is list and len(proof)==9 and all(type(v)is int for v in proof)and proof[6]==original['bytes']and proof[2]&0o777==original['mode'],'qa_manifest_original_ref')
  raw,archived=ref(registry,record['path'],owner);need(record['path']==str(op/('before-'+sha(relative.encode())))and all(archived[k]==record[k]for k in('path','sha256','bytes','full9')),'qa_source_backup_changed')
  if relative in oldrows:
   before=oldrows[relative];need((original['sha256'],original['bytes'],original['mode'])==(before['sha256'],before['bytes'],int(before['mode'],8))and record['writeRequired']is True,'qa_changed_parent_must_write');writers.add(relative)
  else:
   need(original['sha256']in row['before_sha256']and original['mode']==int(row['mode'],8),'qa_new_source_preimage');write=(original['sha256'],original['bytes'],original['mode'])!=(row['sha256'],row['bytes'],int(row['mode'],8));need(record['writeRequired']is write,'qa_new_source_write_scope')
   if write:writers.add(relative)
   else:
    _,observed=ref(registry,upstream/relative,owner);need(observed==original,'qa_nonwriter_full9_changed')
 return backups,writers

def _public128_completed_receipts(registry,upstream,op,rows,native,owner):
 backups,writers=_public128_backup_policy(registry,upstream,op,native,owner);expected={str(op/_qa_receipt_name(relative,kind)):(relative,kind)for relative in writers for kind in('prepared','after')}
 need(type(rows)is list and len(rows)==len(expected)and all(type(r)is dict and type(r.get('path'))is str for r in rows)and {r['path']for r in rows}==set(expected),'qa_write_receipt_bom')
 for declared in rows:
  raw,actual=ref(registry,declared['path'],owner);relative,kind=expected[declared['path']];need(actual==declared and actual['mode']==0o600,'qa_write_receipt_changed');record=registry.doc(raw);field='preparedRef'if kind=='prepared'else'afterRef';target=upstream/relative
  need(type(record)is dict and set(record)=={'relative','target','native',field}and record['relative']==relative and record['target']==str(target)and record['native']==native,'qa_write_receipt_scope');_,observed=ref(registry,target,owner);proof=record[field]
  if kind=='after':need(observed==proof,'qa_completed_source_identity_changed')
  else:
   temporary=Path(proof['path']);need(temporary.parent==target.parent and temporary.name.startswith('.'+target.name+'.')and not os.path.lexists(temporary)and _qa_prepared_matches(proof,observed),'qa_completed_prepared_identity_changed')

def _public128_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0):
 """The original checked apply.py module supplies load/inspect/_apply_locked.

 SDK73 bytes are never changed. assert_preserved checks the caller's frozen
 running/stopped bindings, UUIDs, input/config and SDK intent before/after.
 Descriptor ABSENCE is mandatory for this code-only phase.
 """
 upstream,base=Path(upstream),Path(base);sdk=sha(new_sdk_raw);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_sdk_family');family=registry.family(sdk);native=family['native'];need(sha(new_native_raw)==native,'native_pair')
 profile=source_profile(registry,native);need(sdk==profile['sdk'],'sdk_profile')
 parent=registry.doc(parent_raw);new=registry.doc(new_native_raw);need(sha(parent_raw)==profile['parentNative']and len(parent['files'])==113 and len(new['files'])==profile['count'],'counts')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];op=base.parent/'functional-source-history'/sdk
 need(not os.path.lexists(op),'transition_consumed');need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 assert_quiescent();assert_preserved();
 if not os.path.lexists(op.parent):registry.directory(op.parent.parent,owner=owner);op.parent.mkdir(mode=0o700);registry.sync(op.parent.parent)
 registry.directory(op.parent,owner=owner);op.mkdir(mode=0o700);registry.sync(op.parent)
 save(registry,op,'owner.json',{'owner':proc_identity(os.getpid()),'schema':SCHEMA,'sdk':sdk,'native':native})
 with source_owner.locked(upstream)as source_state:
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   s=os.fstat(fd);need(stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022,'installer_lock');fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
   assert_quiescent();assert_preserved();need(selected(registry,base,owner=owner)==expected_parent,'parent_sdk_pointer')
   original=old_observer();need(original.get('ok')is True and original.get('readOnly')is True and original.get('state')=='committed'and original.get('manifestSha256')==expected_parent
    and original.get('nativeFilesVerified')==113 and original.get('sdkChanges')==0 and original.get('registrationChanges')==0,'original_observer_not_ready')
   old_observation=save(registry,op,'original-observation.json',original)
   oldg,_=registry.regular(base/registry.POINTER,owner=owner);need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(parent_raw)},'parent_graphics_pointer')
   olds,_=registry.regular(base/registry.SDK_POINTER,owner=owner);script,scriptmode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and scriptmode==0o755,'sdk_bytes')
   # Validate the COMPLETE writer BOM using the original inspect plan.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   initial_plan=source_owner.inspect(upstream,new)
   parent_paths={r['path']for r in parent['files']}
   for item in initial_plan:
    if item['record']['path']not in parent_paths:
     need(item['before_sha256']in item['record']['before_sha256']and(item['before']is None or item['before_mode']==int(item['record']['mode'],8)),'unmanaged_source_preimage')
   changed={x['record']['path']for x in initial_plan if x['change']}
   need(set(payload)==changed|{'@manager/qa_graphics.py'},'exact_changed_payload_bom')
   for item in initial_plan:
    if item['change']:need(sha(payload[item['record']['path']])==item['record']['sha256']and len(payload[item['record']['path']])==item['record']['bytes'],'source_payload')
   need(sha(payload['@manager/qa_graphics.py'])==new['rootfs_graphics_addon']['sha256'],'qa_payload_pin')
   # Small source/metadata preimages, never a fake userdata backup.
   protected=[];backups={}
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_sources')
   backups=backup_sources(registry,op,upstream,parent,new,changed,owner=owner)
   for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py','qa_graphics.py'):
    _,oldref=ref(registry,base/name,owner);protected.append(oldref);save(registry,op,'old-'+name.replace('/','_'),registry.regular(base/name,owner=owner)[0])
   # Source/SDK pointer files legitimately change; their immutable backups and
   # original SDK bytes, rather than mutable live pointers, anchor lineage.
   metadata_before_ref=save(registry,op,'metadata-before-refs.json',protected)
   history=[ref(registry,op/('old-'+name.replace('/','_')),owner)[1]for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py','qa_graphics.py')]
   history.append(metadata_before_ref)
   save(registry,op,'next-manifest.json',new_native_raw);save(registry,op,'next-sdk-manifest.json',new_sdk_raw);save(registry,op,'parent-manifest.json',parent_raw);save(registry,op,'source-backups.json',backups);save(registry,op,'source-write-intent.json',{'native':native,'sdk':sdk,'automaticRetry':False,'descriptorActivation':False,'backupSchema':2,'metadataBeforeRef':metadata_before_ref})
   qa=payload.get('@manager/qa_graphics.py');need(qa is not None,'qa_payload')
   priorqa,oldqamode=registry.regular(base/'qa_graphics.py',owner=owner);need(sha(priorqa)==parent['rootfs_graphics_addon']['sha256']and oldqamode==int(parent['rootfs_graphics_addon']['mode'],8),'public128_parent_qa_changed');save(registry,op,'qa.before',priorqa);save(registry,op,'qa.mode.json',{'mode':oldqamode})
   # The complete original install history remains immutable and observed.
   for kind in('sdk-compat-install','sdk-native-registration'):
    history_root=base.parent/kind/expected_parent
    if not os.path.lexists(history_root):continue
    registry.directory(history_root,owner=owner)
    files=[p for p in history_root.rglob('*')if p.is_file()or p.is_symlink()];need(len(files)<=128,'history_bound')
    for path in files:history.append(ref(registry,path,owner)[1])
   need(len(history)>3,'original_install_history_missing')
   save(registry,op,'sdk-history-refs.json',history)
   # The original observer used its normal SH while our SH prevented SDK
   # metadata writers. Upgrade this same FD and recheck all captured facts.
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
   for oldref in protected+history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'sdk_metadata_raced')
   assert_quiescent();assert_preserved();need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'descriptor_appeared')
   # Use the original locked primitive; never recursively acquire its flock.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   before=source_owner.inspect(upstream,new);need(before==initial_plan,'source_plan_raced');save(registry,op,'original-source-precheck.json',{'ok':True,'check':True,'files':len(before),'changes':sum(x['change']for x in before),'manifest_sha256':native})
   verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   owned_writer,owned_source_receipts=_qa_owned_writer(registry,op,upstream,native,source_owner,backups,before,owner)
   plan=source_owner._apply_locked(upstream,Path(bundle),native,new,source_state,source_writer=owned_writer)
   applied={'ok':True,'check':False,'files':len(plan),'changes':sum(x['change']for x in plan),'manifest_sha256':native};save(registry,op,'original-source-apply.json',applied)
   verify_sources(registry,upstream,new_native_raw,owner=owner)
   # Manager QA source is updated by the same existing source owner, SDK73 is not.
   if(priorqa,oldqamode)!=(qa,0o644):source_owner.atomic(base/'qa_graphics.py',qa,0o644)
   owned_metadata_receipts=[_public128_metadata_receipt(registry,op,base,'qa_graphics.py',owner)]
   helpers={name:registry.regular(base/name,owner=owner)[0]for name in registry.NAMES};registry.register(base,new_native_raw,helpers,owner=owner)
   owned_metadata_receipts.append(_public128_metadata_receipt(registry,op,base,registry.POINTER,owner))
   registry.register_functional(base,new_sdk_raw,script,owner=owner,previous_manifest_sha256=expected_parent)
   owned_metadata_receipts.append(_public128_metadata_receipt(registry,op,base,registry.SDK_POINTER,owner))
   assert_quiescent();assert_preserved();need(registry.regular(base/'script_host.py',owner=owner)==(script,scriptmode),'sdk_changed')
   result={'schema':SCHEMA,'ok':True,'phase':'committed','beforeNativeManifestSha256':sha(parent_raw),'beforeSdkManifestSha256':expected_parent,'afterNativeManifestSha256':native,'afterSdkManifestSha256':sdk,
    'ownedSourceWriteRefs':owned_source_receipts,'ownedMetadataWriteRefs':owned_metadata_receipts,'originalObservationRef':old_observation,'protectedOldHistoryRefs':history,'descriptorAbsent':True,'runtimeOrSdkControlsPerformed':False,'controlPlaneReloadRequired':True,'sourceUndoRequiresInactiveReviewedRestoration':True}
   save(registry,op,'result.json',result);return result
  finally:os.close(fd)

def _public128_observe(base,upstream,registry,old_observer,*,owner=0):
 """New exact families have their own truthful lineage; old families retain
 the original observer. No callback substitutes the new-family verifier.
 """
 sdk=selected(registry,base,owner=owner)
 if sdk not in registry.FUNCTIONAL_FAMILIES:return old_observer()
 native=registry.family(sdk)['native'];package=Path(base).parent/'graphics-addon-overlays'/native
 native_raw,_=registry.regular(package/'native-manifest.json',owner=owner);need(sha(native_raw)==native,'manifest_pin');verified=verify_sources(registry,upstream,native_raw,owner=owner)
 registry._sdk_package(Path(base),owner=owner)
 graphics,_=registry.regular(Path(base)/registry.POINTER,owner=owner);need(registry.doc(graphics)=={'schema':registry.SCHEMA,'nativeManifestSha256':native},'graphics_registration')
 for name,row in registry.rows(registry.doc(native_raw)).items():
  raw,mode=registry.regular(Path(base)/name,owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'manager_helper_changed')
 record_path=Path(base).parent/'functional-source-history'/sdk/'result.json';raw,_=registry.regular(record_path,owner=owner);r=registry.doc(raw)
 need(r['schema']==SCHEMA and r['ok']is True and r['phase']=='committed'and r['afterNativeManifestSha256']==native and r['afterSdkManifestSha256']==sdk
      and r['beforeSdkManifestSha256']==registry.FUNCTIONAL_FAMILIES[sdk]['parent'],'transition_record')
 for oldref in r['protectedOldHistoryRefs']:
  _,actual=ref(registry,oldref['path'],owner);need(actual==oldref,'old_history_changed')
 old_raw,_=registry.regular(Path(r['originalObservationRef']['path']),owner=owner);need(sha(old_raw)==r['originalObservationRef']['sha256']and len(old_raw)==r['originalObservationRef']['bytes'],'original_observation_changed')
 old=registry.doc(old_raw);need(old.get('ok')is True and old.get('readOnly')is True and old.get('state')=='committed'
  and old.get('manifestSha256')==r['beforeSdkManifestSha256']and old.get('nativeFilesVerified')==113
  and old.get('sdkChanges')==0 and old.get('registrationChanges')==0,'original_observation_scope')
 _public128_completed_receipts(registry,Path(upstream),record_path.parent,r['ownedSourceWriteRefs'],native,owner)
 _public128_completed_metadata(registry,Path(base),record_path.parent,r['ownedMetadataWriteRefs'],owner)
 # Real original source apply must have completed its own retained journal.
 journal_path=Path(upstream)/'.xenoid/native-source-bundles'/native/'journal.json';journal_raw,_=registry.regular(journal_path,owner=owner);journal=registry.doc(journal_raw)
 need(journal.get('manifest_sha256')==native and journal.get('complete')is True and set(journal.get('completed',[]))=={x['path']for x in registry.doc(native_raw)['files']}and len(journal.get('completed',[]))==len(registry.doc(native_raw)['files']),'original_source_journal')
 return {**verified,'readOnly':True,'state':'committed','manifestSha256':sdk,'sdkSha256':registry.SDK_AFTER,'sdkChanges':0,'registrationChanges':0,'managerFilesVerified':2,'transitionRecordRef':basic(ref(registry,record_path,owner)[1])}

def _public128_recover(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 """One explicit source-only recovery, including interrupted promotions.

 Every live target must be exactly its backed BEFORE or declared AFTER. Unknown
 bytes, modes, pointers or an active former owner refuse before any restoration.
 Failed attempts and original apply journals remain historical, never deleted.
 """
 upstream,base=Path(upstream),Path(base);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_family')
 need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 op=base.parent/'functional-source-history'/sdk;uop=op/'recovery';need(not os.path.lexists(uop),'recovery_consumed')
 actor=registry.doc(registry.regular(op/'owner.json',owner=owner)[0]);need(actor['sdk']==sdk and actor['native']==registry.family(sdk)['native'],'owner_scope');closed_owner(actor['owner'])
 intent=registry.doc(registry.regular(op/'source-write-intent.json',owner=owner)[0]);expected_intent={'native':actor['native'],'sdk':sdk,'automaticRetry':False,'descriptorActivation':False}
 modern=intent=={**expected_intent,'backupSchema':2,'metadataBeforeRef':intent.get('metadataBeforeRef')};need(modern,'intent_scope')
 previous=registry.regular(op/'parent-manifest.json',owner=owner)[0];following=registry.regular(op/'next-manifest.json',owner=owner)[0]
 need(sha(following)==actor['native'],'next_manifest_pin');parent=registry.doc(previous);new=registry.doc(following);rows={r['path']:r for r in new['files']};oldrows={r['path']:r for r in parent['files']}
 profile=source_profile(registry,actor['native']);need(sdk==profile['sdk']and sha(previous)==profile['parentNative']and len(parent['files'])==113 and len(new['files'])==profile['count'],'recovery_family_scope')
 backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'backup_bom')
 validate_backup_records(backups)
 _public128_backup_policy(registry,upstream,op,actor['native'],owner)
 before_qa=registry.regular(op/'qa.before',owner=owner)[0];qa_mode=registry.doc(registry.regular(op/'qa.mode.json',owner=owner)[0])['mode'];oldg=registry.regular(op/('old-'+registry.POINTER),owner=owner)[0];olds=registry.regular(op/('old-'+registry.SDK_POINTER),owner=owner)[0]
 need(sha(before_qa)==parent['rootfs_graphics_addon']['sha256']and qa_mode==int(parent['rootfs_graphics_addon']['mode'],8),'qa_backup_scope')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(previous)}and registry.doc(olds)=={'schema':registry.SDK_SCHEMA,'manifestSha256':expected_parent},'old_pointer_scope')
 restore={}
 for path,b in backups.items():
  if b.get('present')is False:restore[path]=(None,None)
  else:
   raw,actual=ref(registry,b['path'],owner);need(all(actual[k]==b[k]for k in('path','sha256','bytes','full9')),'backup_changed')
   if path in oldrows:need(sha(raw)==oldrows[path]['sha256']and len(raw)==oldrows[path]['bytes']and b['originalMode']==int(oldrows[path]['mode'],8),'original_source_backup_scope')
   else:need(sha(raw)in rows[path]['before_sha256']and b['originalMode']==int(rows[path]['mode'],8),'unmanaged_backup_scope')
   restore[path]=(raw,b['originalMode'])
 assert_quiescent();assert_preserved()
 with source_owner.locked(upstream):
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);closed_owner(actor['owner']);assert_quiescent();assert_preserved()
   history=_qa_list_document(registry,registry.regular(op/'sdk-history-refs.json',owner=owner)[0])
   need(type(history)is list and len(history)>3,'old_history_scope')
   for oldref in history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'old_history_changed')
   metadata_raw,metadata_ref=ref(registry,intent['metadataBeforeRef']['path'],owner);need(metadata_ref==intent['metadataBeforeRef'],'public128_metadata_before_changed');metadata_before=_public128_before_metadata(registry,op,base,metadata_raw,owner)
   script,mode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and mode==0o755,'sdk_changed')
   for name,old,after in((registry.POINTER,oldg,{'schema':registry.SCHEMA,'nativeManifestSha256':actor['native']}),(registry.SDK_POINTER,olds,{'schema':registry.SDK_SCHEMA,'manifestSha256':sdk})):
    raw,mode=registry.regular(base/name,owner=owner);need(mode==0o600 and(registry.doc(raw)==registry.doc(old)or registry.doc(raw)==after),'unknown_pointer')
    _public128_metadata_owned(registry,op,base,name,old,after,metadata_before,owner)
   if modern:verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   live={}
   for path,row in rows.items():
    p=upstream/path;current=registry.regular(p,owner=owner)if os.path.lexists(p)else(None,None)
    if path in restore:
     after=(row['sha256'],row['bytes'],int(row['mode'],8));before=restore[path];state=(sha(current[0]),len(current[0]),current[1])if current[0]is not None else(None,0,None)
     prior=(sha(before[0]),len(before[0]),before[1])if before[0]is not None else(None,0,None);need(state in(prior,after),'unknown_source_state')
     if backups[path]['writeRequired']:_qa_writer_owned(registry,op,upstream,actor['native'],path,backups[path],current,before,owner)
    else:need(current[0]is not None and sha(current[0])==oldrows[path]['sha256']and current[1]==int(oldrows[path]['mode'],8),'unchanged_source_drift')
    live[path]=current
   qa,mode=registry.regular(base/'qa_graphics.py',owner=owner);need((qa==before_qa and mode==qa_mode)or(sha(qa)==new['rootfs_graphics_addon']['sha256']and mode==int(new['rootfs_graphics_addon']['mode'],8)),'unknown_qa_state')
   _public128_qa_owned(registry,op,base,qa,mode,before_qa,qa_mode,new,metadata_before,owner)
   # Preserve the complete interrupted state durably before restoration.
   uop.mkdir(mode=0o700);registry.sync(op)
   for path in restore:
    raw,current_mode=live[path]
    if raw is not None:save(registry,uop,'interrupted-'+sha(path.encode()),raw)
   save(registry,uop,'interrupted-qa.py',qa)
   for name in(registry.POINTER,registry.SDK_POINTER):save(registry,uop,'interrupted-'+name,registry.regular(base/name,owner=owner)[0])
   save(registry,uop,'recovery-intent.json',{'restoreParent':sha(previous),'runtimeOrSdkControls':False,'automaticRetry':False})
   assert_quiescent();assert_preserved()
   restore_sources(registry,source_owner,upstream,restore,live)
   if(qa,mode)!=(before_qa,qa_mode):source_owner.atomic(base/'qa_graphics.py',before_qa,qa_mode)
   for name,old in((registry.POINTER,oldg),(registry.SDK_POINTER,olds)):
    if registry.regular(base/name,owner=owner)!=(old,0o600):registry.publish(base/name,old,0o600)
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_restore_readback')
   for path,(raw,_)in restore.items():
    if raw is None:need(not os.path.lexists(upstream/path),'new_source_not_removed')
   registry._sdk_package(base,owner=owner);assert_quiescent();assert_preserved()
   result={'schema':SCHEMA,'ok':True,'phase':'prior-source-restored-sdk-held','runtimeOrSdkControlsPerformed':False,'sdkResumePermitted':False,'partialHistoryRetained':True,'newComponentQualificationClaimed':False};save(registry,uop,'result.json',result);return result
  finally:os.close(fd)

_PUBLIC128_OLD_PROMOTE=promote
_PUBLIC128_OLD_OBSERVE=observe_registered
_PUBLIC128_OLD_RECOVER=recover_partial
_PUBLIC128_OLD_UNDO=undo_code_only
def promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0,parent_evidence=None):
 if sha(new_native_raw)==PUBLIC128_NATIVE:
  return _public128_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _PUBLIC128_OLD_PROMOTE(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner,parent_evidence=parent_evidence)
def observe_registered(base,upstream,registry,old_observer,*,owner=0):
 if selected(registry,base,owner=owner)==PUBLIC128_SDK:return _public128_observe(base,upstream,registry,old_observer,owner=owner)
 return _PUBLIC128_OLD_OBSERVE(base,upstream,registry,old_observer,owner=owner)
def recover_partial(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 if sdk==PUBLIC128_SDK:return _public128_recover(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _PUBLIC128_OLD_RECOVER(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
def undo_code_only(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 if sdk==PUBLIC128_SDK:
  op=Path(base).parent/'functional-source-history'/sdk;result=registry.doc(registry.regular(op/'result.json',owner=owner)[0]);need(result.get('ok')is True and result.get('phase')=='committed','completed_transition_required')
  return _public128_recover(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _PUBLIC128_OLD_UNDO(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)


# Public128 only: original a99 safe_parent permits declared missing parents;
# original atomic owns mkdir, temporary creation, prepared callback and rename.
def _public128_owned_writer(registry,op,upstream,native,source_owner,backups,plan,owner):
 expected={r['record']['path']:r['record']for r in plan if r['change']};receipts=[]
 def writer(path,data,mode):
  path=Path(path);relative=path.relative_to(upstream).as_posix();need(relative in expected and upstream.resolve(strict=True)==upstream and path==source_owner.safe_parent(upstream,relative),'qa_writer_path');row=expected[relative];backup=backups[relative]
  need(sha(data)==row['sha256']and len(data)==row['bytes']and mode==int(row['mode'],8),'qa_writer_payload')
  def before():
   if backup.get('present')is False:need(not os.path.lexists(path),'qa_writer_before_changed')
   else:
    _,observed=ref(registry,path,owner);need(observed==backup['originalSourceRef'],'qa_writer_before_changed')
  before();prepared_ref={}
  def prepared(temporary):
   need(path==source_owner.safe_parent(upstream,relative)and path.parent.resolve(strict=True)==path.parent,'qa_writer_parent_changed')
   temporary=Path(temporary);need(temporary.parent==path.parent and temporary.name.startswith('.'+path.name+'.'),'qa_prepared_path')
   raw,proof=ref(registry,temporary,owner);need(raw==data and proof['mode']==mode,'qa_prepared_payload');prepared_ref.update(proof)
   receipts.append(save(registry,op,_qa_receipt_name(relative,'prepared'),{'relative':relative,'target':str(path),'native':native,'preparedRef':proof}));before()
  source_owner.atomic(path,data,mode,prepared=prepared)
  _,observed=ref(registry,path,owner);need(prepared_ref and _qa_prepared_matches(prepared_ref,observed),'qa_owned_after_changed')
  receipts.append(save(registry,op,_qa_receipt_name(relative,'after'),{'relative':relative,'target':str(path),'native':native,'afterRef':observed}))
 return writer,receipts

def _public128_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0):
 """The original checked apply.py module supplies load/inspect/_apply_locked.

 SDK73 bytes are never changed. assert_preserved checks the caller's frozen
 running/stopped bindings, UUIDs, input/config and SDK intent before/after.
 Descriptor ABSENCE is mandatory for this code-only phase.
 """
 upstream,base=Path(upstream),Path(base);sdk=sha(new_sdk_raw);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_sdk_family');family=registry.family(sdk);native=family['native'];need(sha(new_native_raw)==native,'native_pair')
 profile=source_profile(registry,native);need(sdk==profile['sdk'],'sdk_profile')
 parent=registry.doc(parent_raw);new=registry.doc(new_native_raw);need(sha(parent_raw)==profile['parentNative']and len(parent['files'])==113 and len(new['files'])==profile['count'],'counts')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];op=base.parent/'functional-source-history'/sdk
 need(not os.path.lexists(op),'transition_consumed');need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 assert_quiescent();assert_preserved();
 if not os.path.lexists(op.parent):registry.directory(op.parent.parent,owner=owner);op.parent.mkdir(mode=0o700);registry.sync(op.parent.parent)
 registry.directory(op.parent,owner=owner);op.mkdir(mode=0o700);registry.sync(op.parent)
 save(registry,op,'owner.json',{'owner':proc_identity(os.getpid()),'schema':SCHEMA,'sdk':sdk,'native':native})
 with source_owner.locked(upstream)as source_state:
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   s=os.fstat(fd);need(stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022,'installer_lock');fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
   assert_quiescent();assert_preserved();need(selected(registry,base,owner=owner)==expected_parent,'parent_sdk_pointer')
   original=old_observer();need(original.get('ok')is True and original.get('readOnly')is True and original.get('state')=='committed'and original.get('manifestSha256')==expected_parent
    and original.get('nativeFilesVerified')==113 and original.get('sdkChanges')==0 and original.get('registrationChanges')==0,'original_observer_not_ready')
   old_observation=save(registry,op,'original-observation.json',original)
   oldg,_=registry.regular(base/registry.POINTER,owner=owner);need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(parent_raw)},'parent_graphics_pointer')
   olds,_=registry.regular(base/registry.SDK_POINTER,owner=owner);script,scriptmode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and scriptmode==0o755,'sdk_bytes')
   # Validate the COMPLETE writer BOM using the original inspect plan.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   initial_plan=source_owner.inspect(upstream,new)
   parent_paths={r['path']for r in parent['files']}
   for item in initial_plan:
    if item['record']['path']not in parent_paths:
     need(item['before_sha256']in item['record']['before_sha256']and(item['before']is None or item['before_mode']==int(item['record']['mode'],8)),'unmanaged_source_preimage')
   changed={x['record']['path']for x in initial_plan if x['change']}
   need(set(payload)==changed|{'@manager/qa_graphics.py'},'exact_changed_payload_bom')
   for item in initial_plan:
    if item['change']:need(sha(payload[item['record']['path']])==item['record']['sha256']and len(payload[item['record']['path']])==item['record']['bytes'],'source_payload')
   need(sha(payload['@manager/qa_graphics.py'])==new['rootfs_graphics_addon']['sha256'],'qa_payload_pin')
   # Small source/metadata preimages, never a fake userdata backup.
   protected=[];backups={}
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_sources')
   backups=backup_sources(registry,op,upstream,parent,new,changed,owner=owner)
   for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py','qa_graphics.py'):
    _,oldref=ref(registry,base/name,owner);protected.append(oldref);save(registry,op,'old-'+name.replace('/','_'),registry.regular(base/name,owner=owner)[0])
   # Source/SDK pointer files legitimately change; their immutable backups and
   # original SDK bytes, rather than mutable live pointers, anchor lineage.
   metadata_before_ref=save(registry,op,'metadata-before-refs.json',protected)
   history=[ref(registry,op/('old-'+name.replace('/','_')),owner)[1]for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py','qa_graphics.py')]
   history.append(metadata_before_ref)
   save(registry,op,'next-manifest.json',new_native_raw);save(registry,op,'next-sdk-manifest.json',new_sdk_raw);save(registry,op,'parent-manifest.json',parent_raw);save(registry,op,'source-backups.json',backups);save(registry,op,'source-write-intent.json',{'native':native,'sdk':sdk,'automaticRetry':False,'descriptorActivation':False,'backupSchema':2,'metadataBeforeRef':metadata_before_ref})
   qa=payload.get('@manager/qa_graphics.py');need(qa is not None,'qa_payload')
   priorqa,oldqamode=registry.regular(base/'qa_graphics.py',owner=owner);need(sha(priorqa)==parent['rootfs_graphics_addon']['sha256']and oldqamode==int(parent['rootfs_graphics_addon']['mode'],8),'public128_parent_qa_changed');save(registry,op,'qa.before',priorqa);save(registry,op,'qa.mode.json',{'mode':oldqamode})
   # The complete original install history remains immutable and observed.
   for kind in('sdk-compat-install','sdk-native-registration'):
    history_root=base.parent/kind/expected_parent
    if not os.path.lexists(history_root):continue
    registry.directory(history_root,owner=owner)
    files=[p for p in history_root.rglob('*')if p.is_file()or p.is_symlink()];need(len(files)<=128,'history_bound')
    for path in files:history.append(ref(registry,path,owner)[1])
   need(len(history)>3,'original_install_history_missing')
   save(registry,op,'sdk-history-refs.json',history)
   # The original observer used its normal SH while our SH prevented SDK
   # metadata writers. Upgrade this same FD and recheck all captured facts.
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
   for oldref in protected+history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'sdk_metadata_raced')
   assert_quiescent();assert_preserved();need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'descriptor_appeared')
   # Use the original locked primitive; never recursively acquire its flock.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   before=source_owner.inspect(upstream,new);need(before==initial_plan,'source_plan_raced');save(registry,op,'original-source-precheck.json',{'ok':True,'check':True,'files':len(before),'changes':sum(x['change']for x in before),'manifest_sha256':native})
   verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   owned_writer,owned_source_receipts=_public128_owned_writer(registry,op,upstream,native,source_owner,backups,before,owner)
   plan=source_owner._apply_locked(upstream,Path(bundle),native,new,source_state,source_writer=owned_writer)
   applied={'ok':True,'check':False,'files':len(plan),'changes':sum(x['change']for x in plan),'manifest_sha256':native};save(registry,op,'original-source-apply.json',applied)
   verify_sources(registry,upstream,new_native_raw,owner=owner)
   # Manager QA source is updated by the same existing source owner, SDK73 is not.
   if(priorqa,oldqamode)!=(qa,0o644):source_owner.atomic(base/'qa_graphics.py',qa,0o644)
   owned_metadata_receipts=[_public128_metadata_receipt(registry,op,base,'qa_graphics.py',owner)]
   helpers={name:registry.regular(base/name,owner=owner)[0]for name in registry.NAMES};registry.register(base,new_native_raw,helpers,owner=owner)
   owned_metadata_receipts.append(_public128_metadata_receipt(registry,op,base,registry.POINTER,owner))
   registry.register_functional(base,new_sdk_raw,script,owner=owner,previous_manifest_sha256=expected_parent)
   owned_metadata_receipts.append(_public128_metadata_receipt(registry,op,base,registry.SDK_POINTER,owner))
   assert_quiescent();assert_preserved();need(registry.regular(base/'script_host.py',owner=owner)==(script,scriptmode),'sdk_changed')
   result={'schema':SCHEMA,'ok':True,'phase':'committed','beforeNativeManifestSha256':sha(parent_raw),'beforeSdkManifestSha256':expected_parent,'afterNativeManifestSha256':native,'afterSdkManifestSha256':sdk,
    'ownedSourceWriteRefs':owned_source_receipts,'ownedMetadataWriteRefs':owned_metadata_receipts,'originalObservationRef':old_observation,'protectedOldHistoryRefs':history,'descriptorAbsent':True,'runtimeOrSdkControlsPerformed':False,'controlPlaneReloadRequired':True,'sourceUndoRequiresInactiveReviewedRestoration':True}
   save(registry,op,'result.json',result);return result
  finally:os.close(fd)

# One exact compatible source family; all prior implementations stay byte exact.
COMPATIBLE_NATIVE='0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965'
COMPATIBLE_SDK='ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019'
COMPATIBLE_PARENT_NATIVE='3ba56589cbf3eb27a7b5f2e64466696f691d06cd46f86c53d7b4c3cb2abfb211'
COMPATIBLE_PARENT_SDK='5d362d369b13c701c8469dfe2b2f71a3ce8caff1dfafab02844cd496eb9de871'
COMPATIBLE_PARENT_WRITERS=('scripts/google_services_smoke_contract.py', 'tests/camera-runtime-probe/java/org/example/cameraruntimeprobe/ReplayProbeActivity.java', 'tests/test_camera_reopen_phase.py', 'tests/test_google_smoke_owner_pins.py')
COMPATIBLE_CHANGED_PARENT_PATHS=('src/xenoid/graphics_patch.py', 'tests/test_graphics_patch.py')
SOURCE_PROFILES={**SOURCE_PROFILES,'0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965':{'sdk': 'ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019', 'parentNative': '3ba56589cbf3eb27a7b5f2e64466696f691d06cd46f86c53d7b4c3cb2abfb211', 'parentSdk': '5d362d369b13c701c8469dfe2b2f71a3ce8caff1dfafab02844cd496eb9de871', 'count': 128, 'parentKind': 'functional', 'parentCount': 117}}
_COMPATIBLE_PREVIOUS_PROMOTE=promote
_COMPATIBLE_PREVIOUS_OBSERVE=observe_registered
_COMPATIBLE_PREVIOUS_RECOVER=recover_partial
_COMPATIBLE_PREVIOUS_UNDO=undo_code_only
COMPATIBLE_PARENT_OBSERVER_FUNCTION='def _qa_observe(base,upstream,registry,old_observer,*,owner=0):\n """New exact families have their own truthful lineage; old families retain\n the original observer. No callback substitutes the new-family verifier.\n """\n sdk=selected(registry,base,owner=owner)\n if sdk not in registry.FUNCTIONAL_FAMILIES:return old_observer()\n native=registry.family(sdk)[\'native\'];package=Path(base).parent/\'graphics-addon-overlays\'/native\n native_raw,_=registry.regular(package/\'native-manifest.json\',owner=owner);need(sha(native_raw)==native,\'manifest_pin\');verified=verify_sources(registry,upstream,native_raw,owner=owner)\n registry._sdk_package(Path(base),owner=owner)\n graphics,_=registry.regular(Path(base)/registry.POINTER,owner=owner);need(registry.doc(graphics)=={\'schema\':registry.SCHEMA,\'nativeManifestSha256\':native},\'graphics_registration\')\n for name,row in registry.rows(registry.doc(native_raw)).items():\n  raw,mode=registry.regular(Path(base)/name,owner=owner);need(sha(raw)==row[\'sha256\']and len(raw)==row[\'bytes\']and mode==int(row[\'mode\'],8),\'manager_helper_changed\')\n record_path=Path(base).parent/\'functional-source-history\'/sdk/\'result.json\';raw,_=registry.regular(record_path,owner=owner);r=registry.doc(raw)\n need(r[\'schema\']==SCHEMA and r[\'ok\']is True and r[\'phase\']==\'committed\'and r[\'afterNativeManifestSha256\']==native and r[\'afterSdkManifestSha256\']==sdk\n      and r[\'beforeSdkManifestSha256\']==registry.FUNCTIONAL_FAMILIES[sdk][\'parent\'],\'transition_record\')\n for oldref in r[\'protectedOldHistoryRefs\']:\n  _,actual=ref(registry,oldref[\'path\'],owner);need(actual==oldref,\'old_history_changed\')\n old_raw,_=registry.regular(Path(r[\'originalObservationRef\'][\'path\']),owner=owner);need(sha(old_raw)==r[\'originalObservationRef\'][\'sha256\']and len(old_raw)==r[\'originalObservationRef\'][\'bytes\'],\'original_observation_changed\')\n old=registry.doc(old_raw);need(old.get(\'ok\')is True and old.get(\'readOnly\')is True and old.get(\'state\')==\'committed\'\n  and old.get(\'manifestSha256\')==r[\'beforeSdkManifestSha256\']and old.get(\'nativeFilesVerified\')==115 and old.get(\'nativeManifestSha256\')==_qa_target()[\'parentNative\'] and old.get(\'sdkSha256\')==registry.SDK_AFTER and old.get(\'managerFilesVerified\')==2\n  and old.get(\'sdkChanges\')==0 and old.get(\'registrationChanges\')==0,\'original_observation_scope\')\n need(r.get(\'parentKind\')==\'functional\',\'qa_record_parent_kind\');_qa_parent_record(registry,record_path.parent,r[\'functionalParentProofRef\'],source_profile(registry,native),owner)\n _qa_completed_receipts(registry,Path(upstream),record_path.parent,r[\'ownedSourceWriteRefs\'],native,owner)\n _qa_completed_metadata_receipts(registry,Path(base),record_path.parent,r[\'ownedMetadataWriteRefs\'],owner)\n # Real original source apply must have completed its own retained journal.\n journal_path=Path(upstream)/\'.xenoid/native-source-bundles\'/native/\'journal.json\';journal_raw,_=registry.regular(journal_path,owner=owner);journal=registry.doc(journal_raw)\n need(journal.get(\'manifest_sha256\')==native and journal.get(\'complete\')is True and set(journal.get(\'completed\',[]))=={x[\'path\']for x in registry.doc(native_raw)[\'files\']}and len(journal.get(\'completed\',[]))==len(registry.doc(native_raw)[\'files\']),\'original_source_journal\')\n return {**verified,\'readOnly\':True,\'state\':\'committed\',\'manifestSha256\':sdk,\'sdkSha256\':registry.SDK_AFTER,\'sdkChanges\':0,\'registrationChanges\':0,\'managerFilesVerified\':2,\'transitionRecordRef\':basic(ref(registry,record_path,owner)[1])}'
COMPATIBLE_PARENT_SCHEMA='dev.xenoid.compatible-graphics-functional117-parent/v1'

def compatible_parent_facts(base,upstream,registry,parent_raw,parent_sdk_raw,old_observer,*,owner=0):
 """Strict prior117 normal route plus bounded immutable original history.

 Caller pins every resulting ref before the typed writer is entered. No
 current bytes are substituted as an older registration or source baseline.
 """
 base,upstream=Path(base),Path(upstream)
 need(sha(parent_raw)==COMPATIBLE_PARENT_NATIVE and sha(parent_sdk_raw)==COMPATIBLE_PARENT_SDK,'compatible_parent_pair')
 manifest=registry.doc(parent_raw);need(len(manifest['files'])==117,'compatible_parent_count')
 need(registry.sdk_manifest(parent_sdk_raw)['nativeManifestSha256']==COMPATIBLE_PARENT_NATIVE,'compatible_parent_sdk')
 observed=_COMPATIBLE_PREVIOUS_OBSERVE(base,upstream,registry,old_observer,owner=owner)
 need(observed.get('ok')is True and observed.get('readOnly')is True and observed.get('state')=='committed'and observed.get('manifestSha256')==COMPATIBLE_PARENT_SDK and observed.get('nativeManifestSha256')==COMPATIBLE_PARENT_NATIVE and observed.get('nativeFilesVerified')==117 and observed.get('sdkSha256')==registry.SDK_AFTER and observed.get('sdkChanges')==observed.get('registrationChanges')==0,'compatible_real_parent_normal')
 root=base.parent/'functional-source-history'/COMPATIBLE_PARENT_SDK;source_root=upstream/'.xenoid/native-source-bundles'/COMPATIBLE_PARENT_NATIVE
 need(not os.path.lexists(root/'recovery'),'compatible_parent_recovered')
 result=registry.doc(registry.regular(root/'result.json',owner=owner)[0]);actor=registry.doc(registry.regular(root/'owner.json',owner=owner)[0]);closed_owner(actor['owner'])
 need(actor['sdk']==COMPATIBLE_PARENT_SDK and actor['native']==COMPATIBLE_PARENT_NATIVE and result['ok']is True and result['phase']=='committed'and result.get('parentKind')=='functional','compatible_parent_result')
 need(registry.regular(root/'next-manifest.json',owner=owner)[0]==parent_raw and registry.regular(root/'next-sdk-manifest.json',owner=owner)[0]==parent_sdk_raw,'compatible_parent_archives')
 writers=set()
 for r in result['ownedSourceWriteRefs']:
  raw,actual=ref(registry,r['path'],owner);need(actual==r,'compatible_parent_writer_receipt');record=registry.doc(raw);writers.add(record['relative'])
 need(writers==set(COMPATIBLE_PARENT_WRITERS)and not writers.intersection(COMPATIBLE_CHANGED_PARENT_PATHS),'compatible_parent_writer_disjointness')
 records={};total=0
 def checked(path,declared=None):
  nonlocal total
  raw,current=ref(registry,path,owner);need(current['bytes']<=2*1024**2,'compatible_parent_file_bound')
  if declared is not None:need(all(current[k]==declared[k]for k in('path','sha256','bytes','full9')),'compatible_parent_declared_ref')
  if current['path']not in records:total+=len(raw);need(total<=32*1024**2 and len(records)<4096,'compatible_parent_history_bound')
  records[current['path']]=current;return raw,current
 inventories={}
 for directory in(root,source_root):
  registry.directory(directory,owner=owner);paths=[]
  for path in sorted(directory.rglob('*')):
   st=path.lstat();need(not stat.S_ISLNK(st.st_mode),'compatible_parent_history_alias')
   if stat.S_ISDIR(st.st_mode):registry.directory(path,owner=owner)
   else:need(stat.S_ISREG(st.st_mode),'compatible_parent_history_special');checked(path);paths.append(str(path))
  need(paths,'compatible_parent_empty_history');inventories[str(directory)]=paths
 for r in result['protectedOldHistoryRefs']:checked(r['path'],r)
 need(observed['transitionRecordRef']==basic(records[str(root/'result.json')]),'compatible_parent_observation_ref')
 live=[]
 for name in(registry.POINTER,registry.SDK_POINTER):
  raw,current=ref(registry,base/name,owner);live.append(current)
  expected={'schema':registry.SCHEMA,'nativeManifestSha256':COMPATIBLE_PARENT_NATIVE}if name==registry.POINTER else{'schema':registry.SDK_SCHEMA,'manifestSha256':COMPATIBLE_PARENT_SDK}
  need(registry.doc(raw)==expected,'compatible_parent_live_pointer')
 for path,r in list(records.items()):checked(path,r)
 for directory,paths in inventories.items():need(sorted(str(p)for p in Path(directory).rglob('*')if p.is_file()or p.is_symlink())==paths,'compatible_parent_inventory_raced')
 return {'schema':COMPATIBLE_PARENT_SCHEMA,'parentKind':'functional','nativeManifestSha256':COMPATIBLE_PARENT_NATIVE,'sdkManifestSha256':COMPATIBLE_PARENT_SDK,'parentCount':117,'normalObservation':observed,'immutableHistoryRefs':list(records.values()),'livePointerRefs':live,'newTargetAdmitted':False,'runtimeOrSdkControlsPerformed':False,'writesPerformed':False}

def _compatible_parent_admission(base,upstream,registry,parent_raw,evidence,old_observer,owner):
 need(type(evidence)is dict and set(evidence)=={'sdkManifestRaw','expectedRefs'}and type(evidence['sdkManifestRaw'])is bytes,'compatible_parent_evidence')
 facts=compatible_parent_facts(base,upstream,registry,parent_raw,evidence['sdkManifestRaw'],old_observer,owner=owner)
 refs=[*facts['immutableHistoryRefs'],*facts['livePointerRefs']];expected=evidence['expectedRefs']
 need(type(expected)is dict and set(expected)=={r['path']for r in refs},'compatible_parent_exact_anchors')
 for r in refs:need(expected[r['path']]==r,'compatible_parent_expected_full9')
 return facts

def _compatible_parent_record(registry,op,proof_ref,profile,owner):
 raw,actual=ref(registry,proof_ref['path'],owner);need(actual==proof_ref and Path(actual['path'])==op/'functional-parent-proof.json','compatible_parent_proof_changed');proof=registry.doc(raw)
 need(proof['schema']==COMPATIBLE_PARENT_SCHEMA and proof['parentKind']=='functional'and proof['nativeManifestSha256']==profile['parentNative']and proof['sdkManifestSha256']==profile['parentSdk']and proof['parentCount']==117 and proof['newTargetAdmitted']is False and proof['runtimeOrSdkControlsPerformed']is False and proof['writesPerformed']is False,'compatible_parent_record_scope')
 sdk_raw=registry.regular(op/'parent-sdk-manifest.json',owner=owner)[0];need(sha(sdk_raw)==profile['parentSdk']and registry.sdk_manifest(sdk_raw)['nativeManifestSha256']==profile['parentNative'],'compatible_parent_retained_sdk')
 observation=registry.doc(registry.regular(op/'original-observation.json',owner=owner)[0]);need(observation==proof['normalObservation']and observation.get('nativeFilesVerified')==117 and observation.get('nativeManifestSha256')==profile['parentNative']and observation.get('manifestSha256')==profile['parentSdk'],'compatible_parent_normal_record')
 history=_qa_list_document(registry,registry.regular(op/'sdk-history-refs.json',owner=owner)[0]);need(proof_ref in history and all(r in history for r in proof['immutableHistoryRefs']),'compatible_parent_history_scope')
 return proof

def _compatible_restoration_receipt(registry,upstream,base,op,uop,sdk,actor,intent,metadata_before,backups,committed_ref,owner):
 """Record our exact restored objects; never rewrite a parent's old receipt."""
 restored={}
 for name in(registry.POINTER,registry.SDK_POINTER):
  raw,after=ref(registry,base/name,owner);old=registry.regular(op/('old-'+name),owner=owner)[0]
  need(raw==old and after['mode']==0o600,'compatible_restored_pointer_payload');restored[name]=after
 sources={}
 for relative,backup in backups.items():
  path=upstream/relative
  if backup.get('present')is False:need(not os.path.lexists(path),'compatible_restored_absence');sources[relative]={'present':False}
  else:
   raw,current=ref(registry,path,owner);need(current['sha256']==backup['sha256']and current['bytes']==backup['bytes']and current['mode']==backup['originalMode'],'compatible_restored_source_payload');sources[relative]=current
 original={name:metadata_before[str(base/name)]for name in(registry.POINTER,registry.SDK_POINTER)}
 own=proc_identity(os.getpid());need(type(own)is dict and set(own)=={'pid','startTicks'},'compatible_restore_owner')
 return save(registry,uop,'owned-restored-metadata.json',{
  'schema':'dev.xenoid.compatible-source-owned-parent-restoration/v1',
  'childNative':actor['native'],'childSdk':sdk,'parentNative':COMPATIBLE_PARENT_NATIVE,'parentSdk':COMPATIBLE_PARENT_SDK,
  'sourceTransitionResultRef':committed_ref,'sourceTransitionCommittedBeforeUndo':committed_ref is not None,
  'sourceIntentRef':ref(registry,op/'source-write-intent.json',owner)[1],
  'originalMetadataBeforeRef':intent['metadataBeforeRef'],'originalParentPointerRefs':original,
  'ownedRestoredPointerRefs':restored,'ownedRestoredSourceRefs':sources,'restorationOwner':own,
  'runtimeOrSdkControlsPerformed':False,'originalParentReceiptsModified':False})

def _compatible_restored_parent_observe(base,upstream,registry,old_observer,*,owner=0):
 """Only a completed, owned child undo admits its two new pointer inodes.

 Recompile the exact old parent-observer function in a private namespace; its
 source/hash/journal/history/QA/receipt predicates remain unchanged. The one
 supplied metadata checker binds old parent AFTER refs to the exact BEFORE
 refs archived by this child, and current refs to this child's owned restore.
 """
 import types
 base,upstream=Path(base),Path(upstream);op=base.parent/'functional-source-history'/COMPATIBLE_SDK;uop=op/'recovery'
 result=registry.doc(registry.regular(uop/'result.json',owner=owner)[0]);need(result.get('ok')is True and result.get('phase')=='prior-source-restored-sdk-held'and result.get('runtimeOrSdkControlsPerformed')is False,'compatible_completed_undo_required')
 declared=result.get('ownedRestorationReceiptRef');need(type(declared)is dict and declared.get('path')==str(uop/'owned-restored-metadata.json'),'compatible_restoration_receipt_scope')
 raw,actual=ref(registry,declared['path'],owner);need(actual==declared,'compatible_restoration_receipt_changed');receipt=registry.doc(raw)
 need(receipt.get('schema')=='dev.xenoid.compatible-source-owned-parent-restoration/v1'and receipt.get('childNative')==COMPATIBLE_NATIVE and receipt.get('childSdk')==COMPATIBLE_SDK and receipt.get('parentNative')==COMPATIBLE_PARENT_NATIVE and receipt.get('parentSdk')==COMPATIBLE_PARENT_SDK and receipt.get('sourceTransitionCommittedBeforeUndo')is True and receipt.get('runtimeOrSdkControlsPerformed')is False and receipt.get('originalParentReceiptsModified')is False,'compatible_restoration_family')
 closed_owner(receipt['restorationOwner'])
 actor=registry.doc(registry.regular(op/'owner.json',owner=owner)[0]);need(actor['native']==COMPATIBLE_NATIVE and actor['sdk']==COMPATIBLE_SDK,'compatible_restore_child_owner');closed_owner(actor['owner'])
 raw,transition_ref=ref(registry,op/'result.json',owner);need(transition_ref==receipt['sourceTransitionResultRef'],'compatible_restore_committed_result');transition=registry.doc(raw);need(transition['ok']is True and transition['phase']=='committed'and transition['afterNativeManifestSha256']==COMPATIBLE_NATIVE and transition['afterSdkManifestSha256']==COMPATIBLE_SDK and transition['beforeNativeManifestSha256']==COMPATIBLE_PARENT_NATIVE and transition['beforeSdkManifestSha256']==COMPATIBLE_PARENT_SDK,'compatible_restore_committed_scope')
 raw,intent_ref=ref(registry,op/'source-write-intent.json',owner);need(intent_ref==receipt['sourceIntentRef'],'compatible_restore_intent_changed');intent=registry.doc(raw);need(intent['metadataBeforeRef']==receipt['originalMetadataBeforeRef'],'compatible_restore_metadata_join')
 raw,before_ref=ref(registry,intent['metadataBeforeRef']['path'],owner);need(before_ref==intent['metadataBeforeRef'],'compatible_restore_before_changed');before={r['path']:r for r in _qa_list_document(registry,raw)}
 names={registry.POINTER,registry.SDK_POINTER};need(set(receipt['originalParentPointerRefs'])==set(receipt['ownedRestoredPointerRefs'])==names,'compatible_restore_only_two_pointers')
 for name in names:
  original=before[str(base/name)];need(receipt['originalParentPointerRefs'][name]==original,'compatible_restore_original_parent_identity');old=registry.regular(op/('old-'+name),owner=owner)[0];current,observed=ref(registry,base/name,owner);need(current==old and observed==receipt['ownedRestoredPointerRefs'][name]and observed['mode']==0o600,'compatible_restored_pointer_identity')
 backups,writers=_compatible_backup_policy(registry,upstream,op,COMPATIBLE_NATIVE,owner)
 need(set(receipt['ownedRestoredSourceRefs'])==set(backups),'compatible_restore_source_bom')
 for relative,backup in backups.items():
  path=upstream/relative;declared=receipt['ownedRestoredSourceRefs'][relative]
  if backup.get('present')is False:need(declared=={'present':False}and not os.path.lexists(path),'compatible_restore_new_path_present')
  else:need(ref(registry,path,owner)[1]==declared and declared['sha256']==backup['sha256']and declared['bytes']==backup['bytes']and declared['mode']==backup['originalMode'],'compatible_restore_source_identity')
 def metadata(checked_registry,checked_base,parent_op,rows,checked_owner):
  need(checked_registry is registry and Path(checked_base)==base and Path(parent_op)==base.parent/'functional-source-history'/COMPATIBLE_PARENT_SDK and checked_owner==owner,'compatible_parent_metadata_call')
  need(type(rows)is list and len(rows)==2,'qa_completed_metadata_scope');seen=set()
  for declared in rows:
   raw,actual=ref(registry,declared['path'],owner);need(actual==declared and Path(actual['path']).parent==parent_op,'qa_metadata_receipt_changed');record=registry.doc(raw);name=record.get('name')
   need(set(record)=={'name','afterRef'}and name in names and name not in seen and Path(actual['path'])==parent_op/('owned-metadata-'+sha(name.encode())+'.json')and actual['mode']==0o600,'qa_completed_metadata_scope');seen.add(name)
   need(record['afterRef']==receipt['originalParentPointerRefs'][name]and ref(registry,base/name,owner)[1]==receipt['ownedRestoredPointerRefs'][name],'compatible_parent_metadata_identity_join')
 private=types.ModuleType('_exact_parent_observer_after_owned_child_undo');private.__dict__.update(globals());exec(compile(COMPATIBLE_PARENT_OBSERVER_FUNCTION,'unchanged-parent-observer.py','exec'),private.__dict__);private._qa_completed_metadata_receipts=metadata
 observed=private._qa_observe(base,upstream,registry,old_observer,owner=owner)
 return {**observed,'compatibleOwnedChildUndoVerified':True,'ownedChildUndoReceiptRef':actual,'originalParentReceiptsUnchanged':True}


def _compatible_backup_policy(registry,upstream,op,native,owner):
 parent_raw=registry.regular(op/'parent-manifest.json',owner=owner)[0];new_raw=registry.regular(op/'next-manifest.json',owner=owner)[0];profile=source_profile(registry,native);need(sha(parent_raw)==profile['parentNative']and sha(new_raw)==native,'qa_archived_manifest_pins');parent=registry.doc(parent_raw);new=registry.doc(new_raw);need(len(parent['files'])==117 and len(new['files'])==profile['count'],'qa_archived_manifest_counts')
 oldrows={r['path']:r for r in parent['files']};newrows={r['path']:r for r in new['files']};backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'qa_manifest_backup_bom');validate_backup_records(backups);writers=set()
 for relative,record in backups.items():
  row=newrows[relative]
  if record.get('present')is False:
   need(relative not in oldrows and None in row['before_sha256']and record['writeRequired']is True,'qa_manifest_absence_scope');writers.add(relative);continue
  original=record['originalSourceRef'];proof=original['full9'];need(original['path']==str(upstream/relative)and type(proof)is list and len(proof)==9 and all(type(v)is int for v in proof)and proof[6]==original['bytes']and proof[2]&0o777==original['mode'],'qa_manifest_original_ref')
  raw,archived=ref(registry,record['path'],owner);need(record['path']==str(op/('before-'+sha(relative.encode())))and all(archived[k]==record[k]for k in('path','sha256','bytes','full9')),'qa_source_backup_changed')
  if relative in oldrows:
   before=oldrows[relative];need((original['sha256'],original['bytes'],original['mode'])==(before['sha256'],before['bytes'],int(before['mode'],8))and record['writeRequired']is True,'qa_changed_parent_must_write');writers.add(relative)
  else:
   need(original['sha256']in row['before_sha256']and original['mode']==int(row['mode'],8),'qa_new_source_preimage');write=(original['sha256'],original['bytes'],original['mode'])!=(row['sha256'],row['bytes'],int(row['mode'],8));need(record['writeRequired']is write,'qa_new_source_write_scope')
   if write:writers.add(relative)
   else:
    _,observed=ref(registry,upstream/relative,owner);need(observed==original,'qa_nonwriter_full9_changed')
 return backups,writers

def _compatible_completed_receipts(registry,upstream,op,rows,native,owner):
 backups,writers=_compatible_backup_policy(registry,upstream,op,native,owner);expected={str(op/_qa_receipt_name(relative,kind)):(relative,kind)for relative in writers for kind in('prepared','after')}
 need(type(rows)is list and len(rows)==len(expected)and all(type(r)is dict and type(r.get('path'))is str for r in rows)and {r['path']for r in rows}==set(expected),'qa_write_receipt_bom')
 for declared in rows:
  raw,actual=ref(registry,declared['path'],owner);relative,kind=expected[declared['path']];need(actual==declared and actual['mode']==0o600,'qa_write_receipt_changed');record=registry.doc(raw);field='preparedRef'if kind=='prepared'else'afterRef';target=upstream/relative
  need(type(record)is dict and set(record)=={'relative','target','native',field}and record['relative']==relative and record['target']==str(target)and record['native']==native,'qa_write_receipt_scope');_,observed=ref(registry,target,owner);proof=record[field]
  if kind=='after':need(observed==proof,'qa_completed_source_identity_changed')
  else:
   temporary=Path(proof['path']);need(temporary.parent==target.parent and temporary.name.startswith('.'+target.name+'.')and not os.path.lexists(temporary)and _qa_prepared_matches(proof,observed),'qa_completed_prepared_identity_changed')

def _compatible_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0,parent_evidence=None):
 """The original checked apply.py module supplies load/inspect/_apply_locked.

 SDK73 bytes are never changed. assert_preserved checks the caller's frozen
 running/stopped bindings, UUIDs, input/config and SDK intent before/after.
 Descriptor ABSENCE is mandatory for this code-only phase.
 """
 upstream,base=Path(upstream),Path(base);sdk=sha(new_sdk_raw);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_sdk_family');family=registry.family(sdk);native=family['native'];need(sha(new_native_raw)==native,'native_pair')
 profile=source_profile(registry,native);need(sdk==profile['sdk'],'sdk_profile')
 parent=registry.doc(parent_raw);new=registry.doc(new_native_raw);need(sha(parent_raw)==profile['parentNative']and len(parent['files'])==117 and len(new['files'])==profile['count'],'counts')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];op=base.parent/'functional-source-history'/sdk
 need(not os.path.lexists(op),'transition_consumed');need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 assert_quiescent();assert_preserved();
 if not os.path.lexists(op.parent):registry.directory(op.parent.parent,owner=owner);op.parent.mkdir(mode=0o700);registry.sync(op.parent.parent)
 registry.directory(op.parent,owner=owner);op.mkdir(mode=0o700);registry.sync(op.parent)
 save(registry,op,'owner.json',{'owner':proc_identity(os.getpid()),'schema':SCHEMA,'sdk':sdk,'native':native})
 with source_owner.locked(upstream)as source_state:
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   s=os.fstat(fd);need(stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022,'installer_lock');fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
   assert_quiescent();assert_preserved();need(selected(registry,base,owner=owner)==expected_parent,'parent_sdk_pointer')
   parent_proof=_compatible_parent_admission(base,upstream,registry,parent_raw,parent_evidence,old_observer,owner)
   original=parent_proof['normalObservation'];old_observation=save(registry,op,'original-observation.json',original)
   parent_proof_ref=save(registry,op,'functional-parent-proof.json',parent_proof)
   save(registry,op,'parent-sdk-manifest.json',parent_evidence['sdkManifestRaw'])
   need(new['rootfs_graphics_addon']==parent['rootfs_graphics_addon']and registry.rows(new)==registry.rows(parent),'qa_manager_metadata_must_not_change')
   oldg,_=registry.regular(base/registry.POINTER,owner=owner);need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(parent_raw)},'parent_graphics_pointer')
   olds,_=registry.regular(base/registry.SDK_POINTER,owner=owner);script,scriptmode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and scriptmode==0o755,'sdk_bytes')
   # Validate the COMPLETE writer BOM using the original inspect plan.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   initial_plan=source_owner.inspect(upstream,new)
   parent_paths={r['path']for r in parent['files']}
   for item in initial_plan:
    if item['record']['path']not in parent_paths:
     need(item['before_sha256']in item['record']['before_sha256']and(item['before']is None or item['before_mode']==int(item['record']['mode'],8)),'unmanaged_source_preimage')
   changed={x['record']['path']for x in initial_plan if x['change']}
   need(set(payload)==changed,'exact_changed_payload_bom')
   for item in initial_plan:
    if item['change']:need(sha(payload[item['record']['path']])==item['record']['sha256']and len(payload[item['record']['path']])==item['record']['bytes'],'source_payload')
   # Small source/metadata preimages, never a fake userdata backup.
   protected=[];backups={}
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_sources')
   backups=backup_sources(registry,op,upstream,parent,new,changed,owner=owner)
   for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py'):
    _,oldref=ref(registry,base/name,owner);protected.append(oldref);save(registry,op,'old-'+name.replace('/','_'),registry.regular(base/name,owner=owner)[0])
   # Source/SDK pointer files legitimately change; their immutable backups and
   # original SDK bytes, rather than mutable live pointers, anchor lineage.
   metadata_before_ref=save(registry,op,'metadata-before-refs.json',protected)
   history=[ref(registry,op/('old-'+name.replace('/','_')),owner)[1]for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py')]
   save(registry,op,'next-manifest.json',new_native_raw);save(registry,op,'next-sdk-manifest.json',new_sdk_raw);save(registry,op,'parent-manifest.json',parent_raw);save(registry,op,'source-backups.json',backups);save(registry,op,'source-write-intent.json',{'native':native,'sdk':sdk,'automaticRetry':False,'descriptorActivation':False,'backupSchema':2,'parentKind':'functional','parentProofRef':parent_proof_ref,'metadataBeforeRef':metadata_before_ref})
   priorqa,oldqamode=registry.regular(base/'qa_graphics.py',owner=owner);need(sha(priorqa)==parent['rootfs_graphics_addon']['sha256']and oldqamode==int(parent['rootfs_graphics_addon']['mode'],8),'qa_parent_bytes_changed');save(registry,op,'qa.before',priorqa);save(registry,op,'qa.mode.json',{'mode':oldqamode})
   # The actual functional115 owner/history/source-journal is the parent.
   # No sdk-compat-install/<functional-sdk> history is invented.
   history.extend(parent_proof['immutableHistoryRefs']);history.extend((parent_proof_ref,metadata_before_ref));history.append(protected[-1])
   unchanged_manager_refs=[]
   for name,row in registry.rows(parent).items():
    _,observed=ref(registry,base/name,owner);need(observed['sha256']==row['sha256']and observed['bytes']==row['bytes']and observed['mode']==int(row['mode'],8),'qa_manager_parent_changed');unchanged_manager_refs.append(observed);history.append(observed)
   need(len(history)>3,'functional_parent_history_missing')
   save(registry,op,'sdk-history-refs.json',history)
   # The original observer used its normal SH while our SH prevented SDK
   # metadata writers. Upgrade this same FD and recheck all captured facts.
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
   for oldref in protected+history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'sdk_metadata_raced')
   assert_quiescent();assert_preserved();need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'descriptor_appeared')
   # Use the original locked primitive; never recursively acquire its flock.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   before=source_owner.inspect(upstream,new);need(before==initial_plan,'source_plan_raced');save(registry,op,'original-source-precheck.json',{'ok':True,'check':True,'files':len(before),'changes':sum(x['change']for x in before),'manifest_sha256':native})
   verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   owned_writer,owned_source_receipts=_public128_owned_writer(registry,op,upstream,native,source_owner,backups,before,owner)
   plan=source_owner._apply_locked(upstream,Path(bundle),native,new,source_state,source_writer=owned_writer)
   applied={'ok':True,'check':False,'files':len(plan),'changes':sum(x['change']for x in plan),'manifest_sha256':native};save(registry,op,'original-source-apply.json',applied)
   verify_sources(registry,upstream,new_native_raw,owner=owner)
   # Manager QA source is updated by the same existing source owner, SDK73 is not.
   for oldref in unchanged_manager_refs:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'qa_unchanged_source_raced')
   helpers={name:registry.regular(base/name,owner=owner)[0]for name in registry.NAMES};registry.register(base,new_native_raw,helpers,owner=owner)
   owned_metadata_receipts=[save(registry,op,'owned-metadata-'+sha(registry.POINTER.encode())+'.json',{'name':registry.POINTER,'afterRef':ref(registry,base/registry.POINTER,owner)[1]})]
   registry.register_functional(base,new_sdk_raw,script,owner=owner,previous_manifest_sha256=expected_parent)
   owned_metadata_receipts.append(save(registry,op,'owned-metadata-'+sha(registry.SDK_POINTER.encode())+'.json',{'name':registry.SDK_POINTER,'afterRef':ref(registry,base/registry.SDK_POINTER,owner)[1]}))
   assert_quiescent();assert_preserved();need(registry.regular(base/'script_host.py',owner=owner)==(script,scriptmode),'sdk_changed')
   result={'schema':SCHEMA,'ok':True,'phase':'committed','beforeNativeManifestSha256':sha(parent_raw),'beforeSdkManifestSha256':expected_parent,'afterNativeManifestSha256':native,'afterSdkManifestSha256':sdk,
    'parentKind':'functional','functionalParentProofRef':parent_proof_ref,'ownedSourceWriteRefs':owned_source_receipts,'ownedMetadataWriteRefs':owned_metadata_receipts,'originalObservationRef':old_observation,'protectedOldHistoryRefs':history,'descriptorAbsent':True,'runtimeOrSdkControlsPerformed':False,'controlPlaneReloadRequired':True,'sourceUndoRequiresInactiveReviewedRestoration':True}
   save(registry,op,'result.json',result);return result
  finally:os.close(fd)

def _compatible_observe(base,upstream,registry,old_observer,*,owner=0):
 """New exact families have their own truthful lineage; old families retain
 the original observer. No callback substitutes the new-family verifier.
 """
 sdk=selected(registry,base,owner=owner)
 if sdk not in registry.FUNCTIONAL_FAMILIES:return old_observer()
 native=registry.family(sdk)['native'];package=Path(base).parent/'graphics-addon-overlays'/native
 native_raw,_=registry.regular(package/'native-manifest.json',owner=owner);need(sha(native_raw)==native,'manifest_pin');verified=verify_sources(registry,upstream,native_raw,owner=owner)
 registry._sdk_package(Path(base),owner=owner)
 graphics,_=registry.regular(Path(base)/registry.POINTER,owner=owner);need(registry.doc(graphics)=={'schema':registry.SCHEMA,'nativeManifestSha256':native},'graphics_registration')
 for name,row in registry.rows(registry.doc(native_raw)).items():
  raw,mode=registry.regular(Path(base)/name,owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'manager_helper_changed')
 record_path=Path(base).parent/'functional-source-history'/sdk/'result.json';raw,_=registry.regular(record_path,owner=owner);r=registry.doc(raw)
 need(r['schema']==SCHEMA and r['ok']is True and r['phase']=='committed'and r['afterNativeManifestSha256']==native and r['afterSdkManifestSha256']==sdk
      and r['beforeSdkManifestSha256']==registry.FUNCTIONAL_FAMILIES[sdk]['parent'],'transition_record')
 for oldref in r['protectedOldHistoryRefs']:
  _,actual=ref(registry,oldref['path'],owner);need(actual==oldref,'old_history_changed')
 old_raw,_=registry.regular(Path(r['originalObservationRef']['path']),owner=owner);need(sha(old_raw)==r['originalObservationRef']['sha256']and len(old_raw)==r['originalObservationRef']['bytes'],'original_observation_changed')
 old=registry.doc(old_raw);need(old.get('ok')is True and old.get('readOnly')is True and old.get('state')=='committed'
  and old.get('manifestSha256')==r['beforeSdkManifestSha256']and old.get('nativeFilesVerified')==117 and old.get('nativeManifestSha256')==COMPATIBLE_PARENT_NATIVE and old.get('sdkSha256')==registry.SDK_AFTER and old.get('managerFilesVerified')==2
  and old.get('sdkChanges')==0 and old.get('registrationChanges')==0,'original_observation_scope')
 need(r.get('parentKind')=='functional','qa_record_parent_kind');_compatible_parent_record(registry,record_path.parent,r['functionalParentProofRef'],source_profile(registry,native),owner)
 _compatible_completed_receipts(registry,Path(upstream),record_path.parent,r['ownedSourceWriteRefs'],native,owner)
 _qa_completed_metadata_receipts(registry,Path(base),record_path.parent,r['ownedMetadataWriteRefs'],owner)
 # Real original source apply must have completed its own retained journal.
 journal_path=Path(upstream)/'.xenoid/native-source-bundles'/native/'journal.json';journal_raw,_=registry.regular(journal_path,owner=owner);journal=registry.doc(journal_raw)
 need(journal.get('manifest_sha256')==native and journal.get('complete')is True and set(journal.get('completed',[]))=={x['path']for x in registry.doc(native_raw)['files']}and len(journal.get('completed',[]))==len(registry.doc(native_raw)['files']),'original_source_journal')
 return {**verified,'readOnly':True,'state':'committed','manifestSha256':sdk,'sdkSha256':registry.SDK_AFTER,'sdkChanges':0,'registrationChanges':0,'managerFilesVerified':2,'transitionRecordRef':basic(ref(registry,record_path,owner)[1])}

def _compatible_recover(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 """One explicit source-only recovery, including interrupted promotions.

 Every live target must be exactly its backed BEFORE or declared AFTER. Unknown
 bytes, modes, pointers or an active former owner refuse before any restoration.
 Failed attempts and original apply journals remain historical, never deleted.
 """
 upstream,base=Path(upstream),Path(base);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_family')
 need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 op=base.parent/'functional-source-history'/sdk;uop=op/'recovery';need(not os.path.lexists(uop),'recovery_consumed')
 actor=registry.doc(registry.regular(op/'owner.json',owner=owner)[0]);need(actor['sdk']==sdk and actor['native']==registry.family(sdk)['native'],'owner_scope');closed_owner(actor['owner'])
 committed_ref=None
 if os.path.lexists(op/'result.json'):
  committed_raw,committed_ref=ref(registry,op/'result.json',owner);committed=registry.doc(committed_raw)
  need(committed.get('ok')is True and committed.get('phase')=='committed'and committed.get('afterNativeManifestSha256')==COMPATIBLE_NATIVE and committed.get('afterSdkManifestSha256')==sdk,'compatible_committed_undo_scope')
  _compatible_observe(base,upstream,registry,lambda:None,owner=owner)
 intent=registry.doc(registry.regular(op/'source-write-intent.json',owner=owner)[0]);expected_intent={'native':actor['native'],'sdk':sdk,'automaticRetry':False,'descriptorActivation':False,'parentKind':'functional','parentProofRef':intent.get('parentProofRef'),'metadataBeforeRef':intent.get('metadataBeforeRef')}
 modern=intent=={**expected_intent,'backupSchema':2};need(modern,'intent_scope')
 previous=registry.regular(op/'parent-manifest.json',owner=owner)[0];following=registry.regular(op/'next-manifest.json',owner=owner)[0]
 need(sha(following)==actor['native'],'next_manifest_pin');parent=registry.doc(previous);new=registry.doc(following);rows={r['path']:r for r in new['files']};oldrows={r['path']:r for r in parent['files']}
 profile=source_profile(registry,actor['native']);need(sdk==profile['sdk']and sha(previous)==profile['parentNative']and len(parent['files'])==117 and len(new['files'])==profile['count'],'recovery_family_scope')
 backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'backup_bom')
 if modern:validate_backup_records(backups)
 _compatible_backup_policy(registry,upstream,op,actor['native'],owner)
 before_qa=registry.regular(op/'qa.before',owner=owner)[0];qa_mode=registry.doc(registry.regular(op/'qa.mode.json',owner=owner)[0])['mode'];oldg=registry.regular(op/('old-'+registry.POINTER),owner=owner)[0];olds=registry.regular(op/('old-'+registry.SDK_POINTER),owner=owner)[0]
 need(sha(before_qa)==parent['rootfs_graphics_addon']['sha256']and qa_mode==int(parent['rootfs_graphics_addon']['mode'],8),'qa_backup_scope')
 expected_parent=registry.FUNCTIONAL_FAMILIES[sdk]['parent'];need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(previous)}and registry.doc(olds)=={'schema':registry.SDK_SCHEMA,'manifestSha256':expected_parent},'old_pointer_scope')
 restore={}
 for path,b in backups.items():
  if b.get('present')is False:restore[path]=(None,None)
  else:
   raw,actual=ref(registry,b['path'],owner);need(all(actual[k]==b[k]for k in('path','sha256','bytes','full9')),'backup_changed')
   if path in oldrows:need(sha(raw)==oldrows[path]['sha256']and len(raw)==oldrows[path]['bytes']and b['originalMode']==int(oldrows[path]['mode'],8),'original_source_backup_scope')
   else:need(sha(raw)in rows[path]['before_sha256']and b['originalMode']==int(rows[path]['mode'],8),'unmanaged_backup_scope')
   restore[path]=(raw,b['originalMode'])
 assert_quiescent();assert_preserved()
 with source_owner.locked(upstream):
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);closed_owner(actor['owner']);assert_quiescent();assert_preserved()
   history=_qa_list_document(registry,registry.regular(op/'sdk-history-refs.json',owner=owner)[0])
   need(type(history)is list and len(history)>3,'old_history_scope')
   for oldref in history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'old_history_changed')
   metadata_raw,metadata_actual=ref(registry,intent['metadataBeforeRef']['path'],owner);need(metadata_actual==intent['metadataBeforeRef'],'qa_metadata_before_record_changed');metadata_before={r['path']:r for r in _qa_list_document(registry,metadata_raw)}
   _compatible_parent_record(registry,op,intent['parentProofRef'],profile,owner)
   script,mode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and mode==0o755,'sdk_changed')
   for name,old,after in((registry.POINTER,oldg,{'schema':registry.SCHEMA,'nativeManifestSha256':actor['native']}),(registry.SDK_POINTER,olds,{'schema':registry.SDK_SCHEMA,'manifestSha256':sdk})):
    raw,mode=registry.regular(base/name,owner=owner);need(mode==0o600 and(registry.doc(raw)==registry.doc(old)or registry.doc(raw)==after),'unknown_pointer')
    _qa_metadata_owned(registry,op,base,name,old,after,metadata_before,owner)
   if modern:verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   live={}
   for path,row in rows.items():
    p=upstream/path;current=registry.regular(p,owner=owner)if os.path.lexists(p)else(None,None)
    if path in restore:
     after=(row['sha256'],row['bytes'],int(row['mode'],8));before=restore[path];state=(sha(current[0]),len(current[0]),current[1])if current[0]is not None else(None,0,None)
     prior=(sha(before[0]),len(before[0]),before[1])if before[0]is not None else(None,0,None);need(state in(prior,after),'unknown_source_state')
     if backups[path].get('writeRequired')is True:_qa_writer_owned(registry,op,upstream,actor['native'],path,backups[path],current,before,owner)
    else:need(current[0]is not None and sha(current[0])==oldrows[path]['sha256']and current[1]==int(oldrows[path]['mode'],8),'unchanged_source_drift')
    live[path]=current
   qa,mode=registry.regular(base/'qa_graphics.py',owner=owner);need((qa==before_qa and mode==qa_mode)or(sha(qa)==new['rootfs_graphics_addon']['sha256']and mode==int(new['rootfs_graphics_addon']['mode'],8)),'unknown_qa_state')
   # Preserve the complete interrupted state durably before restoration.
   uop.mkdir(mode=0o700);registry.sync(op)
   for path in restore:
    raw,current_mode=live[path]
    if raw is not None:save(registry,uop,'interrupted-'+sha(path.encode()),raw)
   save(registry,uop,'interrupted-qa.py',qa)
   for name in(registry.POINTER,registry.SDK_POINTER):save(registry,uop,'interrupted-'+name,registry.regular(base/name,owner=owner)[0])
   save(registry,uop,'recovery-intent.json',{'restoreParent':sha(previous),'runtimeOrSdkControls':False,'automaticRetry':False})
   assert_quiescent();assert_preserved()
   restore_sources(registry,source_owner,upstream,restore,live)
   if (qa,mode)!=(before_qa,qa_mode):source_owner.atomic(base/'qa_graphics.py',before_qa,qa_mode)
   for name,old in((registry.POINTER,oldg),(registry.SDK_POINTER,olds)):
    if registry.regular(base/name,owner=owner)!=(old,0o600):registry.publish(base/name,old,0o600)
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_restore_readback')
   for path,(raw,_)in restore.items():
    if raw is None:need(not os.path.lexists(upstream/path),'new_source_not_removed')
   registry._sdk_package(base,owner=owner);assert_quiescent();assert_preserved()
   owned_restoration=_compatible_restoration_receipt(registry,upstream,base,op,uop,sdk,actor,intent,metadata_before,backups,committed_ref,owner)
   result={'schema':SCHEMA,'ok':True,'phase':'prior-source-restored-sdk-held','runtimeOrSdkControlsPerformed':False,'sdkResumePermitted':False,'partialHistoryRetained':True,'newComponentQualificationClaimed':False};result['ownedRestorationReceiptRef']=owned_restoration;result['parentNormalQualifiedByCompletedChildUndo']=committed_ref is not None;save(registry,uop,'result.json',result);return result
  finally:os.close(fd)

def promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0,parent_evidence=None):
 if sha(new_native_raw)==COMPATIBLE_NATIVE:
  return _compatible_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner,parent_evidence=parent_evidence)
 return _COMPATIBLE_PREVIOUS_PROMOTE(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner,parent_evidence=parent_evidence)
def observe_registered(base,upstream,registry,old_observer,*,owner=0):
 chosen=selected(registry,base,owner=owner)
 if chosen==COMPATIBLE_SDK:return _compatible_observe(base,upstream,registry,old_observer,owner=owner)
 if chosen==COMPATIBLE_PARENT_SDK and os.path.lexists(Path(base).parent/'functional-source-history'/COMPATIBLE_SDK/'recovery'):return _compatible_restored_parent_observe(base,upstream,registry,old_observer,owner=owner)
 return _COMPATIBLE_PREVIOUS_OBSERVE(base,upstream,registry,old_observer,owner=owner)
def recover_partial(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 if sdk==COMPATIBLE_SDK:return _compatible_recover(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _COMPATIBLE_PREVIOUS_RECOVER(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
def undo_code_only(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 if sdk==COMPATIBLE_SDK:
  op=Path(base).parent/'functional-source-history'/sdk;result=registry.doc(registry.regular(op/'result.json',owner=owner)[0]);need(result.get('ok')is True and result.get('phase')=='committed','completed_transition_required')
  return _compatible_recover(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _COMPATIBLE_PREVIOUS_UNDO(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)

# Explicit public113 route, separate from the frozen private117 branch.
COMPATIBLE_ROOT113_NATIVE='6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f'
COMPATIBLE_ROOT113_SDK='7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'
COMPATIBLE_ROOT113_PROFILE='dev.xenoid.public113-compatible128-source/v1'

def _compatible113_profile(registry,native):
 need(native==COMPATIBLE_NATIVE and registry.FUNCTIONAL_FAMILIES.get(COMPATIBLE_SDK)=={'native':native,'parent':COMPATIBLE_PARENT_SDK}and registry.family(COMPATIBLE_SDK)=={'native':native,'manifest':COMPATIBLE_SDK},'compatible113_fixed_family')
 return {'sdk':COMPATIBLE_SDK,'parentNative':COMPATIBLE_ROOT113_NATIVE,'parentSdk':COMPATIBLE_ROOT113_SDK,'count':128,'parentCount':113,'parentKind':'public113'}
def _compatible113_route(registry,op,owner,*,completed):
 raw,intent_ref=ref(registry,op/'source-write-intent.json',owner);intent=registry.doc(raw)
 declared=intent.get('parentRouteRef');need(type(declared)is dict and declared.get('path')==str(op/'parent-route.json'),'compatible113_route_reference')
 raw,actual=ref(registry,declared['path'],owner);need(actual==declared,'compatible113_route_changed');route=registry.doc(raw)
 need(route=={'schema':COMPATIBLE_ROOT113_PROFILE,'childNative':COMPATIBLE_NATIVE,'childSdk':COMPATIBLE_SDK,'parentNative':COMPATIBLE_ROOT113_NATIVE,'parentSdk':COMPATIBLE_ROOT113_SDK,'parentCount':113},'compatible113_exact_route')
 need(intent.get('receiptProfile')==COMPATIBLE_ROOT113_PROFILE and intent.get('native')==COMPATIBLE_NATIVE and intent.get('sdk')==COMPATIBLE_SDK,'compatible113_intent_profile')
 parent_raw=registry.regular(op/'parent-manifest.json',owner=owner)[0];next_raw=registry.regular(op/'next-manifest.json',owner=owner)[0];need(sha(parent_raw)==COMPATIBLE_ROOT113_NATIVE and sha(next_raw)==COMPATIBLE_NATIVE,'compatible113_parent_archives')
 if completed:
  result=registry.doc(registry.regular(op/'result.json',owner=owner)[0]);need(result.get('parentRouteRef')==actual and result.get('receiptProfile')==COMPATIBLE_ROOT113_PROFILE and result.get('beforeNativeManifestSha256')==COMPATIBLE_ROOT113_NATIVE and result.get('beforeSdkManifestSha256')==COMPATIBLE_ROOT113_SDK,'compatible113_committed_profile')
 return actual
def _compatible_parent_variant(registry,base,owner):
 op=Path(base).parent/'functional-source-history'/COMPATIBLE_SDK
 raw=registry.regular(op/'parent-manifest.json',owner=owner)[0];pin=sha(raw)
 need(pin in(COMPATIBLE_PARENT_NATIVE,COMPATIBLE_ROOT113_NATIVE),'compatible_exact_recorded_parent')
 if pin==COMPATIBLE_ROOT113_NATIVE:return 'public113'
 need(not os.path.lexists(op/'parent-route.json'),'compatible_mixed_parent_profile');return 'private117'


def _compatible113_backup_policy(registry,upstream,op,native,owner):
 parent_raw=registry.regular(op/'parent-manifest.json',owner=owner)[0];new_raw=registry.regular(op/'next-manifest.json',owner=owner)[0];profile=_compatible113_profile(registry,native);need(sha(parent_raw)==profile['parentNative']and sha(new_raw)==native,'qa_archived_manifest_pins');parent=registry.doc(parent_raw);new=registry.doc(new_raw);need(len(parent['files'])==113 and len(new['files'])==profile['count'],'qa_archived_manifest_counts')
 oldrows={r['path']:r for r in parent['files']};newrows={r['path']:r for r in new['files']};backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'qa_manifest_backup_bom');validate_backup_records(backups);writers=set()
 for relative,record in backups.items():
  row=newrows[relative]
  if record.get('present')is False:
   need(relative not in oldrows and None in row['before_sha256']and record['writeRequired']is True,'qa_manifest_absence_scope');writers.add(relative);continue
  original=record['originalSourceRef'];proof=original['full9'];need(original['path']==str(upstream/relative)and type(proof)is list and len(proof)==9 and all(type(v)is int for v in proof)and proof[6]==original['bytes']and proof[2]&0o777==original['mode'],'qa_manifest_original_ref')
  raw,archived=ref(registry,record['path'],owner);need(record['path']==str(op/('before-'+sha(relative.encode())))and all(archived[k]==record[k]for k in('path','sha256','bytes','full9')),'qa_source_backup_changed')
  if relative in oldrows:
   before=oldrows[relative];need((original['sha256'],original['bytes'],original['mode'])==(before['sha256'],before['bytes'],int(before['mode'],8))and record['writeRequired']is True,'qa_changed_parent_must_write');writers.add(relative)
  else:
   need(original['sha256']in row['before_sha256']and original['mode']==int(row['mode'],8),'qa_new_source_preimage');write=(original['sha256'],original['bytes'],original['mode'])!=(row['sha256'],row['bytes'],int(row['mode'],8));need(record['writeRequired']is write,'qa_new_source_write_scope')
   if write:writers.add(relative)
   else:
    _,observed=ref(registry,upstream/relative,owner);need(observed==original,'qa_nonwriter_full9_changed')
 return backups,writers

def _compatible113_completed_receipts(registry,upstream,op,rows,native,owner):
 backups,writers=_compatible113_backup_policy(registry,upstream,op,native,owner);expected={str(op/_qa_receipt_name(relative,kind)):(relative,kind)for relative in writers for kind in('prepared','after')}
 need(type(rows)is list and len(rows)==len(expected)and all(type(r)is dict and type(r.get('path'))is str for r in rows)and {r['path']for r in rows}==set(expected),'qa_write_receipt_bom')
 for declared in rows:
  raw,actual=ref(registry,declared['path'],owner);relative,kind=expected[declared['path']];need(actual==declared and actual['mode']==0o600,'qa_write_receipt_changed');record=registry.doc(raw);field='preparedRef'if kind=='prepared'else'afterRef';target=upstream/relative
  need(type(record)is dict and set(record)=={'relative','target','native',field}and record['relative']==relative and record['target']==str(target)and record['native']==native,'qa_write_receipt_scope');_,observed=ref(registry,target,owner);proof=record[field]
  if kind=='after':need(observed==proof,'qa_completed_source_identity_changed')
  else:
   temporary=Path(proof['path']);need(temporary.parent==target.parent and temporary.name.startswith('.'+target.name+'.')and not os.path.lexists(temporary)and _qa_prepared_matches(proof,observed),'qa_completed_prepared_identity_changed')

def _compatible113_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0):
 """The original checked apply.py module supplies load/inspect/_apply_locked.

 SDK73 bytes are never changed. assert_preserved checks the caller's frozen
 running/stopped bindings, UUIDs, input/config and SDK intent before/after.
 Descriptor ABSENCE is mandatory for this code-only phase.
 """
 upstream,base=Path(upstream),Path(base);sdk=sha(new_sdk_raw);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_sdk_family');family=registry.family(sdk);native=family['native'];need(sha(new_native_raw)==native,'native_pair')
 profile=_compatible113_profile(registry,native);need(sdk==profile['sdk'],'sdk_profile')
 parent=registry.doc(parent_raw);new=registry.doc(new_native_raw);need(sha(parent_raw)==profile['parentNative']and len(parent['files'])==113 and len(new['files'])==profile['count'],'counts')
 expected_parent=profile['parentSdk'];op=base.parent/'functional-source-history'/sdk
 need(not os.path.lexists(op),'transition_consumed');need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 assert_quiescent();assert_preserved();
 if not os.path.lexists(op.parent):registry.directory(op.parent.parent,owner=owner);op.parent.mkdir(mode=0o700);registry.sync(op.parent.parent)
 registry.directory(op.parent,owner=owner);op.mkdir(mode=0o700);registry.sync(op.parent)
 save(registry,op,'owner.json',{'owner':proc_identity(os.getpid()),'schema':SCHEMA,'sdk':sdk,'native':native})
 with source_owner.locked(upstream)as source_state:
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   s=os.fstat(fd);need(stat.S_ISREG(s.st_mode)and s.st_uid==owner and s.st_nlink==1 and not s.st_mode&0o022,'installer_lock');fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
   assert_quiescent();assert_preserved();need(selected(registry,base,owner=owner)==expected_parent,'parent_sdk_pointer')
   original=old_observer();need(original.get('ok')is True and original.get('readOnly')is True and original.get('state')=='committed'and original.get('manifestSha256')==expected_parent
    and original.get('nativeFilesVerified')==113 and original.get('sdkChanges')==0 and original.get('registrationChanges')==0,'original_observer_not_ready')
   old_observation=save(registry,op,'original-observation.json',original)
   oldg,_=registry.regular(base/registry.POINTER,owner=owner);need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(parent_raw)},'parent_graphics_pointer')
   olds,_=registry.regular(base/registry.SDK_POINTER,owner=owner);script,scriptmode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and scriptmode==0o755,'sdk_bytes')
   # Validate the COMPLETE writer BOM using the original inspect plan.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   initial_plan=source_owner.inspect(upstream,new)
   parent_paths={r['path']for r in parent['files']}
   for item in initial_plan:
    if item['record']['path']not in parent_paths:
     need(item['before_sha256']in item['record']['before_sha256']and(item['before']is None or item['before_mode']==int(item['record']['mode'],8)),'unmanaged_source_preimage')
   changed={x['record']['path']for x in initial_plan if x['change']}
   need(set(payload)==changed|{'@manager/qa_graphics.py'},'exact_changed_payload_bom')
   for item in initial_plan:
    if item['change']:need(sha(payload[item['record']['path']])==item['record']['sha256']and len(payload[item['record']['path']])==item['record']['bytes'],'source_payload')
   need(sha(payload['@manager/qa_graphics.py'])==new['rootfs_graphics_addon']['sha256'],'qa_payload_pin')
   # Small source/metadata preimages, never a fake userdata backup.
   protected=[];backups={}
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_sources')
   backups=backup_sources(registry,op,upstream,parent,new,changed,owner=owner)
   for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py','qa_graphics.py'):
    _,oldref=ref(registry,base/name,owner);protected.append(oldref);save(registry,op,'old-'+name.replace('/','_'),registry.regular(base/name,owner=owner)[0])
   # Source/SDK pointer files legitimately change; their immutable backups and
   # original SDK bytes, rather than mutable live pointers, anchor lineage.
   metadata_before_ref=save(registry,op,'metadata-before-refs.json',protected)
   history=[ref(registry,op/('old-'+name.replace('/','_')),owner)[1]for name in(registry.POINTER,registry.SDK_POINTER,'script_host.py','qa_graphics.py')]
   history.append(metadata_before_ref)
   parent_route_ref=save(registry,op,'parent-route.json',{'schema':COMPATIBLE_ROOT113_PROFILE,'childNative':native,'childSdk':sdk,'parentNative':COMPATIBLE_ROOT113_NATIVE,'parentSdk':COMPATIBLE_ROOT113_SDK,'parentCount':113})
   save(registry,op,'next-manifest.json',new_native_raw);save(registry,op,'next-sdk-manifest.json',new_sdk_raw);save(registry,op,'parent-manifest.json',parent_raw);save(registry,op,'source-backups.json',backups);save(registry,op,'source-write-intent.json',{'native':native,'sdk':sdk,'automaticRetry':False,'descriptorActivation':False,'backupSchema':2,'metadataBeforeRef':metadata_before_ref,'receiptProfile':COMPATIBLE_ROOT113_PROFILE,'parentRouteRef':parent_route_ref})
   qa=payload.get('@manager/qa_graphics.py');need(qa is not None,'qa_payload')
   priorqa,oldqamode=registry.regular(base/'qa_graphics.py',owner=owner);need(sha(priorqa)==parent['rootfs_graphics_addon']['sha256']and oldqamode==int(parent['rootfs_graphics_addon']['mode'],8),'public128_parent_qa_changed');save(registry,op,'qa.before',priorqa);save(registry,op,'qa.mode.json',{'mode':oldqamode})
   # The complete original install history remains immutable and observed.
   for kind in('sdk-compat-install','sdk-native-registration'):
    history_root=base.parent/kind/expected_parent
    if not os.path.lexists(history_root):continue
    registry.directory(history_root,owner=owner)
    files=[p for p in history_root.rglob('*')if p.is_file()or p.is_symlink()];need(len(files)<=128,'history_bound')
    for path in files:history.append(ref(registry,path,owner)[1])
   need(len(history)>3,'original_install_history_missing')
   save(registry,op,'sdk-history-refs.json',history)
   # The original observer used its normal SH while our SH prevented SDK
   # metadata writers. Upgrade this same FD and recheck all captured facts.
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
   for oldref in protected+history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'sdk_metadata_raced')
   assert_quiescent();assert_preserved();need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'descriptor_appeared')
   # Use the original locked primitive; never recursively acquire its flock.
   checked=source_owner.load_bundle(Path(bundle),native);need(checked==new,'source_bundle')
   before=source_owner.inspect(upstream,new);need(before==initial_plan,'source_plan_raced');save(registry,op,'original-source-precheck.json',{'ok':True,'check':True,'files':len(before),'changes':sum(x['change']for x in before),'manifest_sha256':native})
   verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   owned_writer,owned_source_receipts=_public128_owned_writer(registry,op,upstream,native,source_owner,backups,before,owner)
   plan=source_owner._apply_locked(upstream,Path(bundle),native,new,source_state,source_writer=owned_writer)
   applied={'ok':True,'check':False,'files':len(plan),'changes':sum(x['change']for x in plan),'manifest_sha256':native};save(registry,op,'original-source-apply.json',applied)
   verify_sources(registry,upstream,new_native_raw,owner=owner)
   # Manager QA source is updated by the same existing source owner, SDK73 is not.
   if(priorqa,oldqamode)!=(qa,0o644):source_owner.atomic(base/'qa_graphics.py',qa,0o644)
   owned_metadata_receipts=[_public128_metadata_receipt(registry,op,base,'qa_graphics.py',owner)]
   helpers={name:registry.regular(base/name,owner=owner)[0]for name in registry.NAMES};registry.register(base,new_native_raw,helpers,owner=owner)
   owned_metadata_receipts.append(_public128_metadata_receipt(registry,op,base,registry.POINTER,owner))
   registry.register_functional(base,new_sdk_raw,script,owner=owner,previous_manifest_sha256=expected_parent)
   owned_metadata_receipts.append(_public128_metadata_receipt(registry,op,base,registry.SDK_POINTER,owner))
   assert_quiescent();assert_preserved();need(registry.regular(base/'script_host.py',owner=owner)==(script,scriptmode),'sdk_changed')
   result={'schema':SCHEMA,'ok':True,'phase':'committed','beforeNativeManifestSha256':sha(parent_raw),'beforeSdkManifestSha256':expected_parent,'afterNativeManifestSha256':native,'afterSdkManifestSha256':sdk,
    'ownedSourceWriteRefs':owned_source_receipts,'ownedMetadataWriteRefs':owned_metadata_receipts,'originalObservationRef':old_observation,'protectedOldHistoryRefs':history,'descriptorAbsent':True,'runtimeOrSdkControlsPerformed':False,'controlPlaneReloadRequired':True,'sourceUndoRequiresInactiveReviewedRestoration':True}
   result.update(receiptProfile=COMPATIBLE_ROOT113_PROFILE,parentRouteRef=parent_route_ref);save(registry,op,'result.json',result);return result
  finally:os.close(fd)

def _compatible113_observe(base,upstream,registry,old_observer,*,owner=0):
 """New exact families have their own truthful lineage; old families retain
 the original observer. No callback substitutes the new-family verifier.
 """
 sdk=selected(registry,base,owner=owner)
 if sdk not in registry.FUNCTIONAL_FAMILIES:return old_observer()
 _compatible113_route(registry,Path(base).parent/'functional-source-history'/sdk,owner,completed=True)
 native=registry.family(sdk)['native'];package=Path(base).parent/'graphics-addon-overlays'/native
 native_raw,_=registry.regular(package/'native-manifest.json',owner=owner);need(sha(native_raw)==native,'manifest_pin');verified=verify_sources(registry,upstream,native_raw,owner=owner)
 registry._sdk_package(Path(base),owner=owner)
 graphics,_=registry.regular(Path(base)/registry.POINTER,owner=owner);need(registry.doc(graphics)=={'schema':registry.SCHEMA,'nativeManifestSha256':native},'graphics_registration')
 for name,row in registry.rows(registry.doc(native_raw)).items():
  raw,mode=registry.regular(Path(base)/name,owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'manager_helper_changed')
 record_path=Path(base).parent/'functional-source-history'/sdk/'result.json';raw,_=registry.regular(record_path,owner=owner);r=registry.doc(raw)
 need(r['schema']==SCHEMA and r['ok']is True and r['phase']=='committed'and r['afterNativeManifestSha256']==native and r['afterSdkManifestSha256']==sdk
      and r['beforeSdkManifestSha256']==_compatible113_profile(registry,native)['parentSdk'],'transition_record')
 for oldref in r['protectedOldHistoryRefs']:
  _,actual=ref(registry,oldref['path'],owner);need(actual==oldref,'old_history_changed')
 old_raw,_=registry.regular(Path(r['originalObservationRef']['path']),owner=owner);need(sha(old_raw)==r['originalObservationRef']['sha256']and len(old_raw)==r['originalObservationRef']['bytes'],'original_observation_changed')
 old=registry.doc(old_raw);need(old.get('ok')is True and old.get('readOnly')is True and old.get('state')=='committed'
  and old.get('manifestSha256')==r['beforeSdkManifestSha256']and old.get('nativeFilesVerified')==113
  and old.get('sdkChanges')==0 and old.get('registrationChanges')==0,'original_observation_scope')
 _compatible113_completed_receipts(registry,Path(upstream),record_path.parent,r['ownedSourceWriteRefs'],native,owner)
 _public128_completed_metadata(registry,Path(base),record_path.parent,r['ownedMetadataWriteRefs'],owner)
 # Real original source apply must have completed its own retained journal.
 journal_path=Path(upstream)/'.xenoid/native-source-bundles'/native/'journal.json';journal_raw,_=registry.regular(journal_path,owner=owner);journal=registry.doc(journal_raw)
 need(journal.get('manifest_sha256')==native and journal.get('complete')is True and set(journal.get('completed',[]))=={x['path']for x in registry.doc(native_raw)['files']}and len(journal.get('completed',[]))==len(registry.doc(native_raw)['files']),'original_source_journal')
 return {**verified,'readOnly':True,'state':'committed','manifestSha256':sdk,'sdkSha256':registry.SDK_AFTER,'sdkChanges':0,'registrationChanges':0,'managerFilesVerified':2,'receiptProfile':COMPATIBLE_ROOT113_PROFILE,'recordedParentNative':COMPATIBLE_ROOT113_NATIVE,'recordedParentSdk':COMPATIBLE_ROOT113_SDK,'transitionRecordRef':basic(ref(registry,record_path,owner)[1])}

def _compatible113_recover(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 """One explicit source-only recovery, including interrupted promotions.

 Every live target must be exactly its backed BEFORE or declared AFTER. Unknown
 bytes, modes, pointers or an active former owner refuse before any restoration.
 Failed attempts and original apply journals remain historical, never deleted.
 """
 upstream,base=Path(upstream),Path(base);need(sdk in registry.FUNCTIONAL_FAMILIES,'known_family')
 need(not os.path.lexists(Path('/opt/xenoid-fleet/input-addon/prestart.json')),'active_descriptor_refused')
 op=base.parent/'functional-source-history'/sdk;uop=op/'recovery';need(not os.path.lexists(uop),'recovery_consumed')
 actor=registry.doc(registry.regular(op/'owner.json',owner=owner)[0]);need(actor['sdk']==sdk and actor['native']==registry.family(sdk)['native'],'owner_scope');closed_owner(actor['owner'])
 intent=registry.doc(registry.regular(op/'source-write-intent.json',owner=owner)[0]);expected_intent={'native':actor['native'],'sdk':sdk,'automaticRetry':False,'descriptorActivation':False}
 expected_intent.update(receiptProfile=COMPATIBLE_ROOT113_PROFILE,parentRouteRef=_compatible113_route(registry,op,owner,completed=False));modern=intent=={**expected_intent,'backupSchema':2,'metadataBeforeRef':intent.get('metadataBeforeRef')};need(modern,'intent_scope')
 previous=registry.regular(op/'parent-manifest.json',owner=owner)[0];following=registry.regular(op/'next-manifest.json',owner=owner)[0]
 need(sha(following)==actor['native'],'next_manifest_pin');parent=registry.doc(previous);new=registry.doc(following);rows={r['path']:r for r in new['files']};oldrows={r['path']:r for r in parent['files']}
 profile=_compatible113_profile(registry,actor['native']);need(sdk==profile['sdk']and sha(previous)==profile['parentNative']and len(parent['files'])==113 and len(new['files'])==profile['count'],'recovery_family_scope')
 backups=registry.doc(registry.regular(op/'source-backups.json',owner=owner)[0]);need(set(backups)==backup_paths(parent,new),'backup_bom')
 validate_backup_records(backups)
 _compatible113_backup_policy(registry,upstream,op,actor['native'],owner)
 before_qa=registry.regular(op/'qa.before',owner=owner)[0];qa_mode=registry.doc(registry.regular(op/'qa.mode.json',owner=owner)[0])['mode'];oldg=registry.regular(op/('old-'+registry.POINTER),owner=owner)[0];olds=registry.regular(op/('old-'+registry.SDK_POINTER),owner=owner)[0]
 need(sha(before_qa)==parent['rootfs_graphics_addon']['sha256']and qa_mode==int(parent['rootfs_graphics_addon']['mode'],8),'qa_backup_scope')
 expected_parent=profile['parentSdk'];need(registry.doc(oldg)=={'schema':registry.SCHEMA,'nativeManifestSha256':sha(previous)}and registry.doc(olds)=={'schema':registry.SDK_SCHEMA,'manifestSha256':expected_parent},'old_pointer_scope')
 restore={}
 for path,b in backups.items():
  if b.get('present')is False:restore[path]=(None,None)
  else:
   raw,actual=ref(registry,b['path'],owner);need(all(actual[k]==b[k]for k in('path','sha256','bytes','full9')),'backup_changed')
   if path in oldrows:need(sha(raw)==oldrows[path]['sha256']and len(raw)==oldrows[path]['bytes']and b['originalMode']==int(oldrows[path]['mode'],8),'original_source_backup_scope')
   else:need(sha(raw)in rows[path]['before_sha256']and b['originalMode']==int(rows[path]['mode'],8),'unmanaged_backup_scope')
   restore[path]=(raw,b['originalMode'])
 assert_quiescent();assert_preserved()
 with source_owner.locked(upstream):
  fd=os.open(base/'.installer-lock',os.O_RDWR|os.O_NOFOLLOW)
  try:
   fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);closed_owner(actor['owner']);assert_quiescent();assert_preserved()
   history=_qa_list_document(registry,registry.regular(op/'sdk-history-refs.json',owner=owner)[0])
   need(type(history)is list and len(history)>3,'old_history_scope')
   for oldref in history:
    _,observed=ref(registry,oldref['path'],owner);need(observed==oldref,'old_history_changed')
   metadata_raw,metadata_ref=ref(registry,intent['metadataBeforeRef']['path'],owner);need(metadata_ref==intent['metadataBeforeRef'],'public128_metadata_before_changed');metadata_before=_public128_before_metadata(registry,op,base,metadata_raw,owner)
   script,mode=registry.regular(base/'script_host.py',owner=owner);need(sha(script)==registry.SDK_AFTER and mode==0o755,'sdk_changed')
   for name,old,after in((registry.POINTER,oldg,{'schema':registry.SCHEMA,'nativeManifestSha256':actor['native']}),(registry.SDK_POINTER,olds,{'schema':registry.SDK_SCHEMA,'manifestSha256':sdk})):
    raw,mode=registry.regular(base/name,owner=owner);need(mode==0o600 and(registry.doc(raw)==registry.doc(old)or registry.doc(raw)==after),'unknown_pointer')
    _public128_metadata_owned(registry,op,base,name,old,after,metadata_before,owner)
   if modern:verify_nonwriter_preimages(registry,upstream,backups,owner=owner)
   live={}
   for path,row in rows.items():
    p=upstream/path;current=registry.regular(p,owner=owner)if os.path.lexists(p)else(None,None)
    if path in restore:
     after=(row['sha256'],row['bytes'],int(row['mode'],8));before=restore[path];state=(sha(current[0]),len(current[0]),current[1])if current[0]is not None else(None,0,None)
     prior=(sha(before[0]),len(before[0]),before[1])if before[0]is not None else(None,0,None);need(state in(prior,after),'unknown_source_state')
     if backups[path]['writeRequired']:_qa_writer_owned(registry,op,upstream,actor['native'],path,backups[path],current,before,owner)
    else:need(current[0]is not None and sha(current[0])==oldrows[path]['sha256']and current[1]==int(oldrows[path]['mode'],8),'unchanged_source_drift')
    live[path]=current
   qa,mode=registry.regular(base/'qa_graphics.py',owner=owner);need((qa==before_qa and mode==qa_mode)or(sha(qa)==new['rootfs_graphics_addon']['sha256']and mode==int(new['rootfs_graphics_addon']['mode'],8)),'unknown_qa_state')
   _public128_qa_owned(registry,op,base,qa,mode,before_qa,qa_mode,new,metadata_before,owner)
   # Preserve the complete interrupted state durably before restoration.
   uop.mkdir(mode=0o700);registry.sync(op)
   for path in restore:
    raw,current_mode=live[path]
    if raw is not None:save(registry,uop,'interrupted-'+sha(path.encode()),raw)
   save(registry,uop,'interrupted-qa.py',qa)
   for name in(registry.POINTER,registry.SDK_POINTER):save(registry,uop,'interrupted-'+name,registry.regular(base/name,owner=owner)[0])
   save(registry,uop,'recovery-intent.json',{'restoreParent':sha(previous),'runtimeOrSdkControls':False,'automaticRetry':False})
   assert_quiescent();assert_preserved()
   restore_sources(registry,source_owner,upstream,restore,live)
   if(qa,mode)!=(before_qa,qa_mode):source_owner.atomic(base/'qa_graphics.py',before_qa,qa_mode)
   for name,old in((registry.POINTER,oldg),(registry.SDK_POINTER,olds)):
    if registry.regular(base/name,owner=owner)!=(old,0o600):registry.publish(base/name,old,0o600)
   for row in parent['files']:
    raw,mode=registry.regular(upstream/row['path'],owner=owner);need(sha(raw)==row['sha256']and len(raw)==row['bytes']and mode==int(row['mode'],8),'parent_restore_readback')
   for path,(raw,_)in restore.items():
    if raw is None:need(not os.path.lexists(upstream/path),'new_source_not_removed')
   registry._sdk_package(base,owner=owner);assert_quiescent();assert_preserved()
   result={'schema':SCHEMA,'ok':True,'phase':'prior-source-restored-sdk-held','runtimeOrSdkControlsPerformed':False,'sdkResumePermitted':False,'partialHistoryRetained':True,'newComponentQualificationClaimed':False};result.update(receiptProfile=COMPATIBLE_ROOT113_PROFILE,restoredParentNative=COMPATIBLE_ROOT113_NATIVE,restoredParentSdk=COMPATIBLE_ROOT113_SDK);save(registry,uop,'result.json',result);return result
  finally:os.close(fd)
_COMPATIBLE113_OLD_PROMOTE=promote
_COMPATIBLE113_OLD_OBSERVE=observe_registered
_COMPATIBLE113_OLD_RECOVER=recover_partial
_COMPATIBLE113_OLD_UNDO=undo_code_only
def promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,*,assert_quiescent,assert_preserved,owner=0,parent_evidence=None):
 if sha(new_native_raw)==COMPATIBLE_NATIVE and sha(parent_raw)==COMPATIBLE_ROOT113_NATIVE:
  need(parent_evidence is None,'compatible113_no_functional_parent_relabel')
  return _compatible113_promote(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _COMPATIBLE113_OLD_PROMOTE(upstream,base,new_native_raw,new_sdk_raw,payload,parent_raw,registry,source_owner,bundle,old_observer,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner,parent_evidence=parent_evidence)
def observe_registered(base,upstream,registry,old_observer,*,owner=0):
 chosen=selected(registry,base,owner=owner)
 if chosen==COMPATIBLE_SDK and _compatible_parent_variant(registry,base,owner)=='public113':return _compatible113_observe(base,upstream,registry,old_observer,owner=owner)
 value=_COMPATIBLE113_OLD_OBSERVE(base,upstream,registry,old_observer,owner=owner)
 if chosen==COMPATIBLE_SDK:return {**value,'receiptProfile':'dev.xenoid.private117-compatible128-source/v1','recordedParentNative':COMPATIBLE_PARENT_NATIVE,'recordedParentSdk':COMPATIBLE_PARENT_SDK}
 return value
def recover_partial(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 if sdk==COMPATIBLE_SDK and _compatible_parent_variant(registry,base,owner)=='public113':return _compatible113_recover(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _COMPATIBLE113_OLD_RECOVER(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
def undo_code_only(upstream,base,sdk,registry,source_owner,*,assert_quiescent,assert_preserved,owner=0):
 if sdk==COMPATIBLE_SDK and _compatible_parent_variant(registry,base,owner)=='public113':
  op=Path(base).parent/'functional-source-history'/sdk;result=registry.doc(registry.regular(op/'result.json',owner=owner)[0]);need(result.get('ok')is True and result.get('phase')=='committed','completed_transition_required')
  return _compatible113_recover(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
 return _COMPATIBLE113_OLD_UNDO(upstream,base,sdk,registry,source_owner,assert_quiescent=assert_quiescent,assert_preserved=assert_preserved,owner=owner)
