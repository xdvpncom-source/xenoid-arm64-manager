"""Finite host-local preservation using original plain read-only getters.

No Native/SDK constructors, identity hooks, input replacement or guest mutation.
Stopped owned entries remain Docker metadata only. Running images are identified
by owner/inode/mode/link/size and ext4 UUID, never a whole-userdata equality claim.
"""
import base64,hashlib,json,os,re,signal,stat,time,uuid,selectors,subprocess
from pathlib import Path
ROOT=Path("/opt/xenoid-fleet/upstream");STATE=Path("/root/.xenoid");MAX_STDOUT=1024**2;MAX_STDERR=16384
def read_command(argv, *, timeout=10, maximum=MAX_STDOUT):
    """Bound both pipes while the local Docker client runs.

    Killing a timed-out client is not proof that its container-side command
    exited. Such a result is explicitly unknown and is never retried.
    """
    started = time.monotonic()
    process = None
    selector = selectors.DefaultSelector()
    output = {"stdout": bytearray(), "stderr": bytearray()}
    error = None
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, close_fds=True)
        for name in output:
            stream = getattr(process, name)
            selector.register(stream, selectors.EVENT_READ, name)
        while selector.get_map():
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                error = "command_timeout"
                break
            ready = selector.select(remaining)
            if not ready:
                error = "command_timeout"
                break
            for key, _ in ready:
                name = key.data
                limit = maximum if name == "stdout" else MAX_STDERR
                # BufferedReader.read1 never waits to fill the whole buffer.
                chunk = key.fileobj.read1(min(65536, limit + 1 - len(output[name])))
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                output[name].extend(chunk)
                if len(output[name]) > limit:
                    error = name + "_limit"
                    break
            if error:
                break
        if error is None:
            remaining = timeout - (time.monotonic() - started)
            if remaining <= 0:
                error = "command_timeout"
            else:
                try:
                    process.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    error = "command_timeout"
    except OSError:
        error = "command_launch_failed"
    finally:
        selector.close()
        if process is not None:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
            for name in output:
                stream = getattr(process, name)
                if stream is not None:
                    stream.close()
    return {"exitCode": None if process is None else process.returncode,
            "stdout": bytes(output["stdout"]), "stderr": bytes(output["stderr"]),
            "error": error, "completionKnown": error is None,
            "elapsedSeconds": time.monotonic() - started}
def need(v,c):
 if not v:raise ValueError(c)

def sha(b):return hashlib.sha256(b).hexdigest()

def stamp(s):return[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]

def read(p,limit=4*1024*1024):
 p=Path(p);s=p.lstat();need(p.resolve(strict=True)==p and stat.S_ISREG(s.st_mode)and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&0o022 and s.st_size<=limit,'file_trust')
 with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),'rb')as f:b=f.read(limit+1);a=os.fstat(f.fileno())
 need(stamp(s)==stamp(a)==stamp(p.lstat())and len(b)==s.st_size,'file_changed')
 return b,{'path':str(p),'sha256':sha(b),'bytes':len(b),'full9':stamp(s)}

def reference(p,limit=4*1024*1024):return read(p,limit)[1]

def command(args,seconds=12,maximum=65536):
 left=END-time.monotonic();need(left>0,'host_deadline')
 r=read_command(args,timeout=min(left,seconds),maximum=maximum)
 need(r['error']is None and r['completionKnown']and r['exitCode']==0 and not r['stderr'],'readonly_command_incomplete')
 return r['stdout']

def value(d,*keys):
 values=[d[k]for k in keys if d.get(k)is not None];need(not values or all(v==values[0]for v in values),'conflicting_binding_aliases');return values[0]if values else None

def join_bindings(devices,registry,containers):
 """Never infer a Panel/SDK ID from the numeric suffix of a Native name."""
 joined=[];unresolved=[]
 for d in devices:
  slot=d.get('id');need(type(slot)is int and 1<=slot<=128,'manager_device_id')
  iid=value(d,'instance_id','instanceId');cid=value(d,'container_id','expected_container_id','containerId');tag=value(d,'resource_tag','resourceTag')
  try:
   if iid is None and isinstance(cid,str):
    matches=[c for c in containers if c['id']==cid];need(len(matches)==1,'manager_cid_unresolved');iid=matches[0]['instance']
   need(isinstance(iid,str)and re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',iid),'manager_instance_uuid_missing')
   lease=registry['leases'][iid];name=value(lease,'instance_name','instanceName');resource=value(lease,'resource_tag','resourceTag');volume=value(lease,'volume_name','volumeName')
   need(lease.get('state')=='committed','lease_not_committed')
   expected_name=value(d,'instance_name','instanceName');need(expected_name is None or expected_name==name,'manager_native_name_conflict')
   matches=[c for c in containers if c['instance']==iid and c['owner']=='xenoid'and c['resource']==resource]
   need(len(matches)==1,'registered_owned_cid_not_unique');c=matches[0]
   need((cid is None or cid==c['id'])and(tag is None or tag==resource),'manager_native_binding_conflict')
   mounts=[m for m in c['mounts']if m.get('Destination')=='/data'];need(len(mounts)==1 and mounts[0].get('Name')==volume,'registered_volume_mismatch')
   joined.append({'slot':slot,'instanceId':iid,'instanceName':name,'resourceTag':resource,'volumeName':volume,'containerId':c['id'],'imageId':c['image'],'volumePath':mounts[0]['Source']})
  except Exception as e:unresolved.append({'managerDeviceId':slot,'errorType':type(e).__name__,'errorCode':str(e)if isinstance(e,ValueError)else None})
 need(len({b['slot']for b in joined})==len(joined)and len({b['containerId']for b in joined})==len(joined),'registered_binding_duplicate')
 return joined,unresolved

def inspect_owned():
 ids=command(['docker','ps','-aq','--no-trunc','--filter','label=dev.xenoid.owner=xenoid'],maximum=32768).decode().split();need(len(ids)<=32 and all(re.fullmatch('[a-f0-9]{64}',s)for s in ids),'owned_cid_set')
 if not ids:return []
 fmt='{"id":{{json .Id}},"image":{{json .Image}},"owner":{{json (index .Config.Labels "dev.xenoid.owner")}},"instance":{{json (index .Config.Labels "dev.xenoid.instance_id")}},"resource":{{json (index .Config.Labels "dev.xenoid.resource_tag")}},"name":{{json .Name}},"running":{{json .State.Running}},"pid":{{json .State.Pid}},"startedAt":{{json .State.StartedAt}},"mounts":{{json .Mounts}}}'
 values=[json.loads(line)for line in command(['docker','inspect','--format',fmt,*ids],maximum=256*1024).splitlines()]
 for c in values:c['mounts']=[{k:m.get(k)for k in('Type','Name','Source','Destination')}for m in c['mounts']if m.get('Destination')=='/data']
 need({c['id']for c in values}==set(ids),'owned_inspect_set');return sorted(values,key=lambda c:c['id'])

def image(path):
 p=Path(path);s=p.lstat();need(p.resolve(strict=True)==p and stat.S_ISREG(s.st_mode)and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&0o022,'image_trust')
 fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW)
 try:
  before=os.fstat(fd);raw=os.pread(fd,120,1024);during=os.fstat(fd)
 finally:os.close(fd)
 after=p.lstat();need(stamp(s)[:7]==stamp(before)[:7]==stamp(during)[:7]==stamp(after)[:7]and len(raw)==120 and raw[56:58]==b'\x53\xef','image_identity_or_ext4_header')
 v=os.statvfs(p)
 return {'path':str(p),'full9':stamp(after),'full9BeforeHeader':stamp(s),'headerIdentityStable':True,'timestampsStableDuringHeader':stamp(s)==stamp(after),'filesystemUuid':str(uuid.UUID(bytes=raw[104:120])),'allocatedBytes':after.st_blocks*512,'freeBytes':v.f_bavail*v.f_frsize,'totalBytes':v.f_blocks*v.f_frsize,'availableInodes':v.f_favail}

def input_snapshot(cid):
 value=json.loads(command(['docker','exec','--user','0:0',cid,'/system/bin/xenoid-input','status'],maximum=65536));need(all(value.get(k)is True for k in('ok','driverLayer','directTouch','persistentDevice')),'official_input_not_ready')
 raw=command(['docker','exec','--user','0:0',cid,'sh','-c','test -S /dev/socket/.inputd && sha256sum /system/bin/xenoid-input /data/local/tmp/xenoid-input /data/local/tmp/xenoid-profile/effective.json'],maximum=65536)
 return {'status':{k:v for k,v in value.items()if k!='eventNode'},'sourceAndProfileSha256':sha(raw)}
import contextlib
import fcntl
import sys


def sdk_enablement():
    global END
    END = time.monotonic() + 60
    raw = command(['systemctl', 'list-unit-files', '--all', '--no-pager', '--output=json',
                   'xenoid-panel-script@*.service'], maximum=131072)
    rows = json.loads(raw)
    need(type(rows) is list and len(rows) <= 129, 'sdk_enablement_scope')
    return sorted(rows, key=lambda row: row['unit_file'])


def closed_units(names):
    global END
    END = time.monotonic() + 60
    need(len(names) <= 132 and len(set(names)) == len(names), 'bounded_reader_units')
    if not names: return True
    fields = {'Id', 'ActiveState', 'MainPID', 'ControlPID', 'Job'}
    raw = command(['systemctl', 'show', *names, '--property=' + ','.join(sorted(fields))],
                  seconds=20, maximum=262144)
    values = {}
    for block in raw.decode().strip().split('\n\n'):
        value = dict(line.split('=', 1) for line in block.splitlines())
        need(set(value) == fields and value['Id'] in names and value['Id'] not in values,
             'reader_unit_fields')
        need(value['ActiveState'] in {'inactive', 'failed'} and value['MainPID'] == value['ControlPID'] == '0'
             and value['Job'] in {'', '0'}, 'reader_pid_or_job_not_closed')
        values[value['Id']] = value
    need(set(values) == set(names), 'all_reader_units_observed')
    return True


def scope():
    owned = inspect_owned()
    path = STATE / 'registry.json'
    if not os.path.lexists(path):
        need(not owned, 'owned_runtime_without_registry')
        return owned, None, {}, []
    raw, registry_ref = read(path, 1024**2)
    registry = json.loads(raw)
    need(type(registry.get('leases')) is dict, 'lease_registry')
    bindings = []
    for container in owned:
        if not container['running']:
            need(container['pid'] == 0, 'stopped_owned_pid')
            continue
        iid = container['instance']; lease = registry['leases'].get(iid)
        need(type(lease) is dict and lease.get('state') == 'committed', 'running_owned_lease')
        # Temporary join index is not a Panel/SDK ID and is never used as one.
        joined, unresolved = join_bindings([{'id': 1, 'instance_id': iid,
                            'container_id': container['id'], 'resource_tag': container['resource']}], registry, owned)
        need(not unresolved and len(joined) == 1, 'exact_owned_lease_join')
        binding = joined[0]; binding.pop('slot')
        need(container['name'].lstrip('/') == 'xenoid-android-' + binding['resourceTag'], 'official_owned_name')
        bindings.append(binding)
    return owned, registry_ref, registry, sorted(bindings, key=lambda row: row['instanceId'])


def snapshot(upstream):
    global END
    need(Path(upstream) == ROOT, 'fixed_native_upstream')
    END = time.monotonic() + 300
    need(not any(n == 'xenoid' or n.startswith('xenoid.') for n in sys.modules), 'no_native_namespace')
    owned, registry_ref, registry, bindings = scope()
    rows = []
    for binding in bindings:
        folder = STATE / 'instances' / binding['instanceId']
        allocation, allocation_ref = read(folder / 'allocation.json', 65536)
        need(json.loads(allocation) == registry['leases'][binding['instanceId']], 'allocation_registry_join')
        refs = [allocation_ref]
        for path in (folder / 'device-identity.json', folder / 'storage.json',
                     ROOT / '.xenoid/instances' / binding['instanceName'] / 'config.json'):
            refs.append(reference(path, 1024**2))
        pending = [str(folder / name) for name in ('convergence-v1.json', 'device-regenerate.json',
                   'device-regenerate-v2.json', 'device-regenerate-v3.json') if os.path.lexists(folder / name)]
        need(not pending, 'native_operation_pending')
        images = {}
        for name, leaf in (('rootfs', 'xenoid-rootfs.img'), ('data', 'xenoid-data.img')):
            observed = image(Path(binding['volumePath']) / leaf)
            images[name] = {'path': observed['path'], 'first7': observed['full9'][:7],
                            'filesystemUuid': observed['filesystemUuid']}
        rows.append({'binding': binding, 'refs': refs, 'images': images,
                     'officialInput': input_snapshot(binding['containerId'])})
    need(inspect_owned() == owned and (registry_ref is None or reference(STATE / 'registry.json', 1024**2) == registry_ref),
         'owned_or_registry_changed')
    return {'schema': 'functional-default-host-preservation/v1', 'ownedContainerMetadata': owned,
            'registryRef': registry_ref, 'runningOwned': rows,
            'stoppedOwnedMetadataOnly': [c for c in owned if not c['running']],
            'sdkEnablement': sdk_enablement(), 'wholeUserdataRead': False,
            'nativeOrSdkConstructorsOrGuestMutatorsCalled': False}


def compare(before, after):
    need(before == after, 'base_data_ids_touch_or_sdk_enablement_changed')
    return True


@contextlib.contextmanager
def hold(upstream):
    """Keep existing Native per-instance locks; create no replacement locks."""
    global END
    need(Path(upstream) == ROOT, 'fixed_native_upstream')
    END = time.monotonic() + 300
    _, _, _, bindings = scope()
    with contextlib.ExitStack() as stack:
        for binding in bindings:
            path = STATE / 'instances' / binding['instanceId'] / 'operation.lock'
            info = path.lstat()
            need(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode) and info.st_uid == 0
                 and info.st_nlink == 1 and not info.st_mode & 0o077, 'official_operation_lock')
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW); stack.callback(os.close, fd)
            need(stamp(os.fstat(fd)) == stamp(info), 'operation_lock_changed')
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
