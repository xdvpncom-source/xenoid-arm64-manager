#!/usr/bin/env python3
"""Apply one explicitly pinned public native source bundle; no runtime actions."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import stat
import subprocess
import tempfile

SCHEMA='dev.xenoid.fleet.native-source-bundle/v1'
BASE='c07e56b4aef8cd7e4d56eed11c84781369d29997'
GENERATED='native/xenoid-proxy-sandbox/xenoid-proxy-sandbox'


def require(ok,code):
    if not ok:raise RuntimeError('native_bundle_'+code)


def sha(data):return hashlib.sha256(data).hexdigest()


def regular(path):
    meta=path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_uid==os.geteuid()
            and not meta.st_mode&0o022,'untrusted_file:'+str(path))
    with path.open('rb')as stream:
        opened=os.fstat(stream.fileno());data=stream.read();after=os.fstat(stream.fileno())
    require((meta.st_dev,meta.st_ino)==(opened.st_dev,opened.st_ino)
            and (opened.st_size,opened.st_mtime_ns,opened.st_ctime_ns)==
            (after.st_size,after.st_mtime_ns,after.st_ctime_ns),'file_changed')
    return data,stat.S_IMODE(meta.st_mode)


def safe_parent(root,relative):
    path=Path(relative)
    require(not path.is_absolute() and path.parts and all(p not in ('.','..') for p in path.parts),
            'invalid_relative_path')
    current=root
    for part in path.parts[:-1]:
        current=current/part
        if current.exists() or current.is_symlink():
            meta=current.lstat()
            require(stat.S_ISDIR(meta.st_mode) and not current.is_symlink()
                    and meta.st_uid==os.geteuid() and not meta.st_mode&0o022,'unsafe_parent')
    return root/path


def load_bundle(bundle,pin):
    raw,_=regular(bundle/'manifest.json');require(sha(raw)==pin,'manifest_pin_changed')
    manifest=json.loads(raw)
    require(manifest.get('schema')==SCHEMA and manifest.get('upstream_revision')==BASE,'manifest_schema')
    rows=manifest.get('files');require(isinstance(rows,list) and rows,'empty_allowlist')
    seen=set()
    for row in rows:
        require(set(row)=={'path','sha256','bytes','mode','before_sha256'},'file_record_schema')
        path=row['path'];require(path not in seen,'duplicate_path');seen.add(path)
        source=safe_parent(bundle/'source',path);data,mode=regular(source)
        require(row['sha256']==sha(data) and row['bytes']==len(data)
                and row['mode']in ('0644','0755') and mode==int(row['mode'],8),'source_payload_changed:'+path)
        require(isinstance(row['before_sha256'],list) and row['before_sha256']
                and all(v is None or isinstance(v,str) and len(v)==64 and set(v)<=set('0123456789abcdef')
                        for v in row['before_sha256']),'before_pins_invalid')
        require(not data.startswith(b'\x7fELF') and b'\0'not in data,'binary_in_source_bundle')
    actual={p.relative_to(bundle/'source').as_posix()for p in (bundle/'source').rglob('*')if p.is_file()or p.is_symlink()}
    require(actual==seen,'undeclared_source_payload')
    return manifest


def inspect(upstream,manifest):
    result=subprocess.run(['git','-C',str(upstream),'rev-parse','HEAD'],capture_output=True,text=True,check=True)
    require(result.stdout.strip()==BASE,'wrong_upstream_revision')
    changed=subprocess.check_output(['git','-C',str(upstream),'diff','--name-only','-z','HEAD','--']).decode().split('\0')
    declared={row['path']for row in manifest['files']}
    require(set(changed)-{''}-declared-{GENERATED}==set(),'undeclared_tracked_edit')
    if GENERATED in changed:
        data,_=regular(safe_parent(upstream,GENERATED))
        require(data[:6]==b'\x7fELF\x02\x01'and int.from_bytes(data[18:20],'little')==183,
                'untrusted_generated_proxy_binary')
    plan=[]
    for row in manifest['files']:
        path=safe_parent(upstream,row['path'])
        before=None;mode=None
        if path.exists()or path.is_symlink():
            before,mode=regular(path);digest=sha(before)
        else:digest=None
        require(digest==row['sha256']or digest in row['before_sha256'],
                'unrecognized_source:'+row['path'])
        plan.append({'record':row,'before':before,'before_sha256':digest,'before_mode':mode,
                     'change':digest!=row['sha256']or mode!=int(row['mode'],8)})
    return plan


def atomic(path,data,mode,*,prepared=None):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.'+path.name+'.',dir=path.parent)
    try:
        with os.fdopen(fd,'wb')as stream:
            stream.write(data);stream.flush();os.fchmod(stream.fileno(),mode);os.fsync(stream.fileno())
        if prepared is not None:prepared(Path(name))
        os.replace(name,path)
        directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
    finally:
        if os.path.exists(name):os.unlink(name)


@contextmanager
def locked(upstream):
    root=upstream/'.xenoid';root.mkdir(mode=0o700,exist_ok=True)
    meta=root.lstat();require(stat.S_ISDIR(meta.st_mode)and meta.st_uid==os.geteuid()
                             and not meta.st_mode&0o077,'private_state_required')
    path=root/'native-source-bundle.lock'
    fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        meta=os.fstat(fd);require(stat.S_ISREG(meta.st_mode)and meta.st_uid==os.geteuid()
                                 and not meta.st_mode&0o077,'unsafe_lock')
        fcntl.flock(fd,fcntl.LOCK_EX);yield root
    finally:os.close(fd)


def _apply_locked(upstream,bundle,pin,manifest,state,*,source_writer=atomic):
    plan=inspect(upstream,manifest)
    journal_dir=state/'native-source-bundles'/pin;journal_dir.mkdir(parents=True,mode=0o700,exist_ok=True)
    journal=journal_dir/'journal.json'
    if journal.exists():
        value=json.loads(regular(journal)[0]);require(value.get('manifest_sha256')==pin,'journal_pin_changed')
    else:
        value={'schema':'xenoid.native-source-install/v1','manifest_sha256':pin,'completed':[]}
        for item in plan:
            if item['before']is not None:
                name=sha(item['record']['path'].encode())+'.before'
                atomic(journal_dir/name,item['before'],0o600)
        atomic(journal,json.dumps(value,sort_keys=True).encode(),0o600)
    for item in plan:
        row=item['record'];path=safe_parent(upstream,row['path'])
        now=regular(path)[0]if path.exists()or path.is_symlink()else None
        require((sha(now)if now is not None else None)==item['before_sha256'],'source_raced:'+row['path'])
        if item['change']:
            source_writer(path,regular(bundle/'source'/row['path'])[0],int(row['mode'],8))
        data,mode=regular(path);require(sha(data)==row['sha256']and mode==int(row['mode'],8),'write_readback')
        if row['path']not in value['completed']:
            value['completed'].append(row['path']);atomic(journal,json.dumps(value,sort_keys=True).encode(),0o600)
    value['complete']=True;atomic(journal,json.dumps(value,sort_keys=True).encode(),0o600)
    return plan


def apply(upstream,bundle,pin,*,check=False):
    upstream=Path(upstream).absolute();bundle=Path(bundle).absolute()
    require(upstream.is_dir()and not upstream.is_symlink(),'unsafe_upstream')
    manifest=load_bundle(bundle,pin)
    if check:
        plan=inspect(upstream,manifest)
        return {'ok':True,'check':True,'files':len(plan),'changes':sum(p['change']for p in plan),'manifest_sha256':pin}
    with locked(upstream)as state:
        plan=_apply_locked(upstream,bundle,pin,manifest,state)
    return {'ok':True,'check':False,'files':len(plan),'changes':sum(p['change']for p in plan),'manifest_sha256':pin}


TRANSACTION_SCHEMA='dev.xenoid.native-source-owned-runtime-image-transition/v1'
TRANSITION_PATHS=('data/graphics/rootfs-patch.json', 'src/xenoid/convergence.py', 'src/xenoid/runtime_image.py')
RUNTIME_IMAGE_PATH='src/xenoid/runtime_image.py'
RUNTIME_IMAGE_OLD='047874ffafdeca20e93f651b2082d00395d7cab87d517cdba10e75064a01b020'
RUNTIME_IMAGE_NEW='d325bb1ea0014efcf2a5f07054d9877d28ac381a301f89cf06e380bf1f65d9de'
RUNTIME_IMAGE_CURRENT='efcd348b56302280f9b774ab87b4ec25ee0e75f3467cea30b22d4af2a77b0e7e'
RUNTIME_IMAGE_BYTES=113939
CONVERGENCE_SHA='c2475f0a2379d9511b23195d4e69cca8a5281e2e43546b6036521f0753c40a13'
SOURCE_LIMIT=2*1024*1024
RECEIPT_LIMIT=1024*1024


def canonical(value):
    return (json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode()


def _owned(path,limit=SOURCE_LIMIT):
    """Bounded no-follow read; receipt identity is stronger than a content pin."""
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        before=os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_uid==os.geteuid()
                and before.st_nlink==1 and not before.st_mode&0o022
                and before.st_size<=limit,'transition_owned_file:'+str(path))
        with os.fdopen(fd,'rb',closefd=False)as stream:data=stream.read(limit+1)
        after=os.fstat(fd);current=path.lstat()
        fields=('st_dev','st_ino','st_uid','st_gid','st_mode','st_nlink','st_size','st_mtime_ns','st_ctime_ns')
        require(len(data)<=limit and all(getattr(before,k)==getattr(after,k)==getattr(current,k)
                                        for k in fields),'transition_file_changed')
        proof={k[3:]:getattr(after,k)for k in fields}
        proof.update(sha256=sha(data),mode=stat.S_IMODE(after.st_mode))
        return data,proof
    finally:os.close(fd)


def _directory(path,*,private=True):
    meta=path.lstat()
    require(stat.S_ISDIR(meta.st_mode) and meta.st_uid==os.geteuid()
            and not meta.st_mode&(0o077 if private else 0o022),'transition_private_directory')


def _binding(pin,transaction_id,receipt_sha256=None):
    require(isinstance(pin,str) and re.fullmatch('[a-f0-9]{64}',pin),'transition_pin')
    require(isinstance(transaction_id,str) and re.fullmatch('[a-zA-Z0-9_-]{1,96}',transaction_id),
            'transition_id')
    require(receipt_sha256 is None or isinstance(receipt_sha256,str) and
            re.fullmatch('[a-f0-9]{64}',receipt_sha256),'transition_receipt_pin')


def _archive(state,pin,transaction_id,*,create=False):
    _binding(pin,transaction_id)
    current=state
    for part in ('native-source-bundles',pin,'owned-transitions',transaction_id):
        current=current/part
        if create and not os.path.lexists(current):
            current.mkdir(mode=0o700)
            fd=os.open(current.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
        _directory(current,private=part!='native-source-bundles')
    return current


def _pair(previous_raw,new_raw):
    require(sha(previous_raw)=='0842e9b5b2158f76238e954310078c13910e018658a996a5802909dd6ac25d9c','three_leaf_exact_retained_old_manifest')
    previous=json.loads(previous_raw);new=json.loads(new_raw)
    require(previous.get('schema')==new.get('schema')==SCHEMA
            and previous.get('upstream_revision')==new.get('upstream_revision')==BASE,
            'transition_manifest_schema')
    require({k:v for k,v in previous.items()if k!='files'}==
            {k:v for k,v in new.items()if k!='files'},'transition_manifest_metadata')
    before=previous.get('files');after=new.get('files')
    require(isinstance(before,list) and isinstance(after,list) and len(before)==len(after)==101,
            'transition_source_count')
    changed=[];seen=set()
    for old,row in zip(before,after):
        require(set(old)==set(row)=={'path','sha256','bytes','mode','before_sha256'},'transition_row_schema')
        path=row['path'];require(path==old['path'] and path not in seen,'transition_paths')
        seen.add(path);safe_parent(Path('/unused'),path)
        require(row['mode']==old['mode'] and row['mode']in ('0644','0755'),'transition_mode')
        if old!=row:
            expected_before=list(dict.fromkeys([*old['before_sha256'],old['sha256']]))
            if path==RUNTIME_IMAGE_PATH:
                require(old['sha256']==RUNTIME_IMAGE_OLD and row['sha256']==RUNTIME_IMAGE_NEW
                        and row['bytes']==RUNTIME_IMAGE_BYTES,'three_leaf_fixed_runtime_image_composition')
                expected_before=list(dict.fromkeys([*expected_before,RUNTIME_IMAGE_CURRENT]))
            if path=='src/xenoid/convergence.py':
                require(row['sha256']==CONVERGENCE_SHA,'three_leaf_fixed_convergence')
            require(path in TRANSITION_PATHS and row['sha256']!=old['sha256']
                    and row['before_sha256']==expected_before,'transition_three_rows_only')
            changed.append(path)
    require(set(changed)==set(TRANSITION_PATHS),'transition_exact_three_changes')
    return previous,new


def _proof_matches(current,proof,*,prepared=False):
    # rename changes ctime; a durable BEFORE-rename inode intent is the only
    # recovery exception. A committed after proof compares ctime too.
    return isinstance(proof,dict) and set(current)==set(proof) and all(
        current[k]==proof[k]for k in current if not(prepared and k=='ctime_ns'))


def _snapshot(upstream,manifest):
    result={}
    for row in manifest['files']:
        _,proof=_owned(safe_parent(upstream,row['path']))
        require(proof['sha256']==row['sha256'] and proof['size']==row['bytes']
                and proof['mode']==int(row['mode'],8),'transition_source_preimage:'+row['path'])
        result[row['path']]=proof
    return result


def _save(archive,value):atomic(archive/'receipt.json',canonical(value),0o600)


def _load(upstream,state,pin,transaction_id,receipt_sha256=None):
    archive=_archive(state,pin,transaction_id)
    raw,receipt_proof=_owned(archive/'receipt.json',RECEIPT_LIMIT)
    require(receipt_proof['mode']==0o600,'transition_receipt_mode')
    if receipt_sha256 is not None:require(sha(raw)==receipt_sha256,'transition_receipt_pin')
    value=json.loads(raw)
    require(value.get('schema')==TRANSACTION_SCHEMA and value.get('upstream')==str(upstream)
            and value.get('transactionId')==transaction_id and value.get('newManifestSha256')==pin,
            'transition_receipt_binding')
    old_raw,old_proof=_owned(archive/'previous-manifest.json',RECEIPT_LIMIT)
    new_raw,new_proof=_owned(archive/'next-manifest.json',RECEIPT_LIMIT)
    require(old_proof['mode']==new_proof['mode']==0o600 and sha(old_raw)==value['previousManifestSha256']
            and sha(new_raw)==pin,'transition_manifest_backup')
    previous,new=_pair(old_raw,new_raw)
    require(set(value['sourceBefore'])=={r['path']for r in previous['files']}
            and set(value['writes'])==set(TRANSITION_PATHS),'transition_receipt_paths')
    for row in previous['files']:
        proof=value['sourceBefore'][row['path']]
        require(proof['sha256']==row['sha256'] and proof['mode']==int(row['mode'],8)
                and proof['size']==row['bytes'],'transition_receipt_before')
    for path in TRANSITION_PATHS:
        backup,proof=_owned(archive/(sha(path.encode())+'.before'))
        require(proof['mode']==0o600 and sha(backup)==value['sourceBefore'][path]['sha256'],
                'transition_backup_changed')
    return archive,value,previous,new,sha(raw)


def _classification(upstream,value):
    classes={}
    for path,original in value['sourceBefore'].items():
        _,current=_owned(safe_parent(upstream,path))
        if path not in TRANSITION_PATHS:
            require(_proof_matches(current,original),'transition_unchanged_source_conflict:'+path)
            continue
        write=value['writes'][path]
        # A recorded post-rename identity supersedes its earlier intent. Never
        # let an old prepared proof hide later ctime drift of a committed leaf.
        if write.get('restored'):
            choices=[('restored',write['restored'],False)]
        else:
            choices=[]
            if write.get('rollbackPrepared'):
                choices.append(('rollback-prepared',write['rollbackPrepared'],True))
            if write.get('after'):
                choices.append(('after',write['after'],False))
            elif write.get('prepared'):
                choices.extend((('prepared',write['prepared'],True),('before',original,False)))
            else:choices.append(('before',original,False))
        matches=[name for name,proof,prepared in choices if _proof_matches(current,proof,prepared=prepared)]
        require(bool(matches),'transition_owned_cas_conflict:'+path)
        classes[path]=matches[0]
    return classes


def _result(archive,value,classes):
    raw,_=_owned(archive/'receipt.json',RECEIPT_LIMIT)
    return {'ok':True,'schema':TRANSACTION_SCHEMA,'phase':value['phase'],
            'previousManifestSha256':value['previousManifestSha256'],
            'manifest_sha256':value['newManifestSha256'],'transactionId':value['transactionId'],
            'receiptPath':str(archive/'receipt.json'),'receiptSha256':sha(raw),
            'sourceStates':classes,'runtimeCommandsExecuted':False,
            'retainedManifestPublished':False,'graphicsPointerChanged':False}


def reversible_apply(upstream,bundle,pin,*,previous_manifest,previous_manifest_sha256,
                     transaction_id,check=False,_fault=None):
    """Opt-in fixed three-leaf transition. On uncertainty, inspect then explicitly rollback.

    The same original owner lock covers backup, original apply and qualification.
    No automatic replay, image build, retained-H publication or pointer rewrite.
    """
    upstream=Path(upstream).absolute();bundle=Path(bundle).absolute()
    require(upstream.is_dir()and not upstream.is_symlink(),'unsafe_upstream')
    _binding(pin,transaction_id)
    manifest=load_bundle(bundle,pin);new_raw=regular(bundle/'manifest.json')[0]
    require(sha(new_raw)==pin,'transition_manifest_raced')
    require(isinstance(previous_manifest,bytes) and sha(previous_manifest)==previous_manifest_sha256,
            'transition_previous_manifest_pin')
    previous,_=_pair(previous_manifest,new_raw)
    if check:
        inspect(upstream,manifest);_snapshot(upstream,previous)
        return {'ok':True,'check':True,'files':101,'changes':3,'manifest_sha256':pin,
                'previousManifestSha256':previous_manifest_sha256,'transactionId':transaction_id,
                'runtimeCommandsExecuted':False,'sourceWrites':0}
    def fault(point):
        if _fault is not None:_fault(point)
    with locked(upstream)as state:
        require((state/'native-source-bundle.lock').lstat().st_nlink==1,'transition_lock_links')
        # If this is the first owner action, persist the .xenoid directory entry
        # before any backup can become authority for a later source rename.
        directory=os.open(upstream,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(directory)
        finally:os.close(directory)
        inspect(upstream,manifest)
        source_before=_snapshot(upstream,previous)
        archive=_archive(state,pin,transaction_id,create=True)
        require(not any(archive.iterdir()),'transition_exists_inspect_do_not_replay')
        atomic(archive/'previous-manifest.json',previous_manifest,0o600)
        atomic(archive/'next-manifest.json',new_raw,0o600)
        for path in TRANSITION_PATHS:
            data,proof=_owned(safe_parent(upstream,path))
            require(_proof_matches(proof,source_before[path]),'transition_prebackup_race')
            atomic(archive/(sha(path.encode())+'.before'),data,0o600)
        value={'schema':TRANSACTION_SCHEMA,'upstream':str(upstream),'transactionId':transaction_id,
               'previousManifestSha256':previous_manifest_sha256,'newManifestSha256':pin,
               'phase':'prepared','sourceBefore':source_before,
               'writes':{path:{}for path in TRANSITION_PATHS}}
        _save(archive,value);fault('prepared')
        def publish(path,data,mode):
            relative=path.relative_to(upstream).as_posix()
            require(relative in TRANSITION_PATHS,'transition_unexpected_write')
            _classification(upstream,value)
            _,now=_owned(path)
            require(_proof_matches(now,source_before[relative]),'transition_source_raced')
            row=next(r for r in manifest['files']if r['path']==relative)
            require(sha(data)==row['sha256']and mode==int(row['mode'],8),'transition_candidate_changed')
            def prepared(temp):
                _,proof=_owned(temp);value['writes'][relative]['prepared']=proof
                value['phase']='applying';_save(archive,value);fault('apply-prepared:'+relative)
                _classification(upstream,value)
                _,current=_owned(path)
                require(_proof_matches(current,source_before[relative]),'transition_source_raced')
            atomic(path,data,mode,prepared=prepared);fault('apply-published:'+relative)
            _,proof=_owned(path);value['writes'][relative]['after']=proof;_save(archive,value)
            fault('apply-recorded:'+relative)
        _apply_locked(upstream,bundle,pin,manifest,state,source_writer=publish)
        classes=_classification(upstream,value)
        require(all(v=='after'for v in classes.values()),'transition_not_complete')
        _snapshot(upstream,manifest)
        value['phase']='committed';_save(archive,value);fault('committed')
        return _result(archive,value,classes)


def inspect_committed(upstream,pin,*,transaction_id,receipt_sha256=None):
    """Read source state under the owner lock; never replay an uncertain apply."""
    upstream=Path(upstream).absolute()
    require(upstream.is_dir()and not upstream.is_symlink(),'unsafe_upstream')
    _binding(pin,transaction_id,receipt_sha256)
    with locked(upstream)as state:
        archive,value,_,_,_=_load(upstream,state,pin,transaction_id,receipt_sha256)
        return _result(archive,value,_classification(upstream,value))


def rollback_committed(upstream,pin,*,transaction_id,receipt_sha256,_fault=None):
    """Restore only owned installed/prepared inodes from the three durable backups."""
    upstream=Path(upstream).absolute()
    require(upstream.is_dir()and not upstream.is_symlink(),'unsafe_upstream')
    _binding(pin,transaction_id,receipt_sha256)
    require(receipt_sha256 is not None,'transition_receipt_required')
    def fault(point):
        if _fault is not None:_fault(point)
    with locked(upstream)as state:
        archive,value,previous,_,_=_load(upstream,state,pin,transaction_id,receipt_sha256)
        classes=_classification(upstream,value) # Validate THREE targets and all98 before the first restore.
        if value['phase']=='rolled-back':
            require(all(v in ('before','restored')for v in classes.values()),
                    'transition_rollback_drift')
            return _result(archive,value,classes)
        value['phase']='rolling-back';_save(archive,value)
        for relative in TRANSITION_PATHS:
            classes=_classification(upstream,value)
            if classes[relative]=='rollback-prepared':
                # Close the crash window with an actual post-rename identity;
                # completed rollback must not retain the ctime exception.
                _,proof=_owned(safe_parent(upstream,relative))
                value['writes'][relative]['restored']=proof;_save(archive,value)
                continue
            if classes[relative]in ('before','restored'):continue
            path=safe_parent(upstream,relative)
            data,_=_owned(archive/(sha(relative.encode())+'.before'))
            mode=value['sourceBefore'][relative]['mode']
            _,expected=_owned(path)
            def prepared(temp):
                _,proof=_owned(temp);value['writes'][relative]['rollbackPrepared']=proof
                _save(archive,value);fault('rollback-prepared:'+relative)
                _classification(upstream,value)
                _,current=_owned(path)
                require(_proof_matches(current,expected),'transition_rollback_source_raced')
            atomic(path,data,mode,prepared=prepared);fault('rollback-published:'+relative)
            _,proof=_owned(path);value['writes'][relative]['restored']=proof
            _save(archive,value);fault('rollback-recorded:'+relative)
        _snapshot(upstream,previous)
        value['phase']='rolled-back';_save(archive,value)
        return _result(archive,value,_classification(upstream,value))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--upstream',type=Path,required=True)
    p.add_argument('--bundle',type=Path);p.add_argument('--manifest-sha256',required=True)
    p.add_argument('--check',action='store_true')
    p.add_argument('--previous-manifest',type=Path);p.add_argument('--previous-manifest-sha256')
    p.add_argument('--transaction-id');p.add_argument('--receipt-sha256')
    actions=p.add_mutually_exclusive_group()
    actions.add_argument('--inspect-owned',action='store_true');actions.add_argument('--rollback-owned',action='store_true')
    a=p.parse_args()
    if a.inspect_owned or a.rollback_owned:
        require(a.transaction_id and not a.check and a.bundle is None and a.previous_manifest is None
                and a.previous_manifest_sha256 is None,'transition_cli_binding')
        if a.rollback_owned:
            require(a.receipt_sha256 is not None,'transition_receipt_required')
            result=rollback_committed(a.upstream,a.manifest_sha256,transaction_id=a.transaction_id,
                                      receipt_sha256=a.receipt_sha256)
        else:result=inspect_committed(a.upstream,a.manifest_sha256,transaction_id=a.transaction_id,
                                      receipt_sha256=a.receipt_sha256)
    else:
        require(a.bundle is not None and a.receipt_sha256 is None,'transition_cli_binding')
        supplied=(a.previous_manifest,a.previous_manifest_sha256,a.transaction_id)
        require(all(v is not None for v in supplied)or all(v is None for v in supplied),
                'transition_cli_all_or_none')
        if a.previous_manifest is not None:
            raw,_=_owned(a.previous_manifest,RECEIPT_LIMIT)
            result=reversible_apply(a.upstream,a.bundle,a.manifest_sha256,previous_manifest=raw,
                previous_manifest_sha256=a.previous_manifest_sha256,transaction_id=a.transaction_id,check=a.check)
        else:result=apply(a.upstream,a.bundle,a.manifest_sha256,check=a.check)
    print(json.dumps(result,sort_keys=True))


if __name__=='__main__':main()
