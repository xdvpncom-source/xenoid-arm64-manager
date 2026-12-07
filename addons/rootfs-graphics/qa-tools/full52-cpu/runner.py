"""Explicit CPU QA Full52 profile; original GateRunner and Doctor stay intact.

The sole GateSpec difference is dual-instance-runtime.timeout_seconds 1200->1800.
This helper preserves the original gates.main body except its supported specs
constructor argument. Native report/artifact bytes, progress, signal handling
and exit code remain original. Intent alone is never qualification. A caller
must admit the result sidecar against its real native stdout before claiming
this CPU-profile Full result; no unchanged-default1200 pass is claimed.
"""
import __future__,argparse,ast,contextlib,dataclasses,hashlib,importlib,io,json,math,os,stat,sys,time
from pathlib import Path

POLICY_SHA256='5384183e1580c6f4f9e06e5049b7ef378038e527f5ee597c5ffd274b9b23c863'
PROPOSAL_SHA256='35a14a9c1038fa079a5ca743b70e680772b7cccdd44afcc7a8102b0cf893e04b'
REVIEW_SHA256='654990e7607ea80c937c68ec751e7d36599d045a82777f68fbc23eaa0254e692'
ORIGINAL_GATES_SHA256='f070efc8dbe00a18735e676c6f26c53499b4411af94652a95287a84c01b25cac'
PROFILE='full52-cpu-dual1800-v1'
ORIGINAL_ARGS=('full','--fresh','--deadline-seconds','5400')
MAX_REPORT=32*1024**2

def need(ok,reason):
    if not ok: raise ValueError('full52_cpu_qa_'+reason)

def sha(raw): return hashlib.sha256(raw).hexdigest()

def canonical(value):
    # This exact ABI is also used for all61 catalog hash guards.
    return (json.dumps(value,indent=2,sort_keys=True,ensure_ascii=True,allow_nan=False)+'\n').encode()

def operation_canonical(value):
    return (json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False)+'\n').encode()

def identity(s):
    return (s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)

def read_owned(path,maximum):
    path=Path(path)
    need(path.is_absolute() and path.resolve(strict=True)==path,'physical_owned_file')
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        a=os.fstat(f.fileno())
        need(stat.S_ISREG(a.st_mode) and a.st_uid==os.geteuid() and a.st_nlink==1 and not a.st_mode&0o022
             and 0<a.st_size<=maximum,'ordinary_owned_bounded_file')
        raw=f.read(maximum+1);b=os.fstat(f.fileno())
    need(identity(a)==identity(b)==identity(path.lstat()) and len(raw)==a.st_size,'stable_complete_file')
    return raw

def policy_document(raw):
    need(type(raw)is bytes and sha(raw)==POLICY_SHA256,'exact_public_normative_policy')
    p=json.loads(raw)
    need(p['schema']=='dev.xenoid.qa-full52-cpu-budget-policy/v1' and p['policyId']==PROFILE
         and p['originalGatesSourceSha256']==ORIGINAL_GATES_SHA256,'exact_profile_source')
    need(p['selectedGateCount']==52 and p['originalCatalogSpecCount']==61 and p['freshRequired']is True
         and p['allowCachedStatic']is False and (p['fullSeconds'],p['doctorSeconds'])==(5400,900)
         and (p['defaultDualSeconds'],p['cpuDualSeconds'])==(1200,1800)
         and p['originalDefault1200PassClaimed']is False,'unchanged_full_and_explicit_cpu_budget')
    return p

def cpu_specs(gates,policy):
    """Pure source/catalog guard; no GateRunner instance or gate is run here."""
    specs=dict(gates.catalog())
    original={name:dataclasses.asdict(spec) for name,spec in specs.items()}
    need(len(specs)==61 and sha(canonical(original))==policy['originalCatalogCanonicalSha256'],'original61_catalog')
    need(list(dataclasses.fields(specs['dual-instance-runtime'])) and
         [f.name for f in dataclasses.fields(specs['dual-instance-runtime'])]==policy['allGateSpecFieldNames'],'all17_fields')
    other={name:row for name,row in original.items() if name!='dual-instance-runtime'}
    need(sha(canonical(other))==policy['unchangedOtherSpecsCanonicalSha256'],'all_other60_specs')
    before=specs['dual-instance-runtime']
    need(before.timeout_seconds==1200 and before.cacheable is False,'original_uncached_dual1200')
    changed=dict(specs)
    changed['dual-instance-runtime']=dataclasses.replace(before,timeout_seconds=1800)
    actual={name:dataclasses.asdict(spec) for name,spec in changed.items()}
    need(sha(canonical(actual))==policy['cpuCatalogCanonicalSha256'],'exact_cpu_catalog')
    need({name for name in specs if original[name]!=actual[name]}=={'dual-instance-runtime'}
         and {k for k in original['dual-instance-runtime'] if original['dual-instance-runtime'][k]!=actual['dual-instance-runtime'][k]}
             =={'timeout_seconds'},'only_one_spec_field')
    need(all(changed[n]is specs[n] for n in specs if n!='dual-instance-runtime'),'original_other_spec_objects')
    selected=set()
    def visit(name):
        if name in selected: return
        selected.add(name)
        for dep in changed[name].dependencies: visit(dep)
    visit(policy['fullProfileTarget'])
    need(sorted(selected)==policy['selectedGateNames'] and len(selected)==52,'same_full52_closure')
    return changed

def main_source(gates_raw):
    source=gates_raw.decode()
    tree=ast.parse(source)
    node,=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main']
    original=ast.get_source_segment(source,node)
    before='runner = GateRunner(Path(__file__).resolve().parents[2])'
    after='runner = GateRunner(Path(__file__).resolve().parents[2], specs=_CPU_PROFILE_SPEC_MAPPING)'
    need(original.count(before)==1,'one_supported_runner_constructor')
    projected=original.replace(before,after,1)
    need(projected.replace(after,before,1)==original,'whole_main_one_keyword_inverse')
    return original,projected

def normalize_original_args(arguments):
    need(tuple(arguments)==ORIGINAL_ARGS,'original_full_fresh5400_arguments_required')
    return list(arguments)

def binding_from_creation(directory,expected,runner_sha):
    directory=Path(directory)
    need(directory.is_absolute() and directory.resolve(strict=True)==directory
         and stat.S_ISDIR(directory.lstat().st_mode) and directory.lstat().st_uid==os.geteuid()
         and stat.S_IMODE(directory.lstat().st_mode)==0o700,'owned_original_operation_directory')
    raw=read_owned(directory/'operation.json',2*1024**2)
    c=json.loads(raw)
    need(raw==operation_canonical(c) and c['schema']=='dev.xenoid.qa22-operation/v1','original_f330_creation')
    need(c['operationId']==expected['operationId'] and c['frozenProgramSha256']==expected['programSha256']
         and c['scopeSha256']==expected['scopeSha256']==sha(operation_canonical(c['scope'])),
         'actual_original_operation_binding')
    need(c['automaticReplayAllowed']is False and c['automaticCleanupAllowed']is False,'original_once_policy')
    profile={'policyId':PROFILE,'policySha256':POLICY_SHA256,'runnerSha256':runner_sha}
    need(c['scope'].get('qaCpuBudgetPolicy')==profile,'cpu_profile_bound_in_original_private_scope')
    return {**expected,'creationSha256':sha(raw)},profile

def public_scope(runner_sha,policy,passed):
    return {'qaProfile':PROFILE,'policySha256':POLICY_SHA256,'runnerSha256':runner_sha,
            'originalGatesSourceSha256':ORIGINAL_GATES_SHA256,
            'originalCatalogCanonicalSha256':policy['originalCatalogCanonicalSha256'],
            'cpuCatalogCanonicalSha256':policy['cpuCatalogCanonicalSha256'],
            'freshGateCount':52,'fullSeconds':5400,'dualSeconds':1800,'ownDoctorSeconds':900,
            'originalDefault1200PassClaimed':False,'originalFreshCpuFull52Passed':passed,
            'ownDoctorPassClaimedByThisHelper':False,'originalReportOrArtifactRewrittenByHelper':False}

def fsync_directory(directory):
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)

def put(directory,name,raw):
    path=Path(directory)/name
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),'wb')as f:
        f.write(raw);f.flush();os.fsync(f.fileno())
    fsync_directory(directory)
    return {'path':str(path),'sha256':sha(raw),'bytes':len(raw)}

class OutputTee:
    """Retain exactly what original main writes while forwarding it unchanged."""
    def __init__(self,original,stream):
        self.original,self.stream,self.count=original,stream,0
    def write(self,text):
        need(type(text)is str,'original_text_stdout')
        raw=text.encode()
        need(self.count+len(raw)<=MAX_REPORT,'bounded_original_report')
        n=self.original.write(text)
        need(n==len(text),'complete_original_stdout_forward')
        self.stream.write(raw);self.count+=len(raw)
        return n
    def flush(self):
        self.original.flush();self.stream.flush()

def run(*,project_root,policy_path,scope_directory,operation_directory,expected_operation,arguments):
    args=normalize_original_args(arguments)
    need(os.geteuid()==0,'existing_root_qa_context_required')
    root=Path(project_root)
    need(root.is_absolute() and root.resolve(strict=True)==root and stat.S_ISDIR(root.lstat().st_mode),'existing_physical_project')
    policy=policy_document(read_owned(policy_path,32768))
    own_raw=read_owned(Path(__file__).resolve(),512*1024);runner_sha=sha(own_raw)
    binding,profile=binding_from_creation(operation_directory,expected_operation,runner_sha)
    scope=Path(scope_directory)
    need(scope==Path(operation_directory)/'cpu-full-policy' and not os.path.lexists(scope),'one_fresh_private_cpu_scope')
    need(not any(n=='xenoid' or n.startswith('xenoid.') for n in sys.modules),'fresh_original_native_namespace')
    sys.path.insert(0,str(root/'src'))
    gates=importlib.import_module('xenoid.gates')
    gates_path=Path(gates.__file__).resolve(strict=True)
    need(gates_path==root/'src/xenoid/gates.py','original_gates_project_context')
    gates_raw=read_owned(gates_path,2*1024**2)
    need(sha(gates_raw)==ORIGINAL_GATES_SHA256,'unchanged_physical_original_gates')
    specs=cpu_specs(gates,policy)
    original,projected=main_source(gates_raw)
    namespace=dict(vars(gates));namespace['_CPU_PROFILE_SPEC_MAPPING']=specs
    exec(compile(projected,'<source-owned-cpu-qa-main-one-supported-specs-keyword>','exec',flags=__future__.annotations.compiler_flag,dont_inherit=True),namespace)
    # This is the same context resolution used by the original publisher.
    from xenoid.config import resolve_instance
    context,_,_=resolve_instance(os.environ.get('XENOID_INSTANCE'),project_root=root,env=os.environ,migrate_legacy=False)
    artifact=root/'.xenoid/cache/gates'/('full-live-evidence-'+sha(context.instance_id.encode())+'.json')
    scope.mkdir(mode=0o700)
    fsync_directory(scope.parent)
    intent={'schema':'dev.xenoid.qa-full52-cpu-policy-intent/v1','policyId':PROFILE,
            'policySha256':POLICY_SHA256,'runnerSha256':runner_sha,'originalGatesSourceSha256':ORIGINAL_GATES_SHA256,
            'originalMainSha256':sha(original.encode()),'operationBinding':binding,
            'originalCatalogCanonicalSha256':policy['originalCatalogCanonicalSha256'],
            'cpuCatalogCanonicalSha256':policy['cpuCatalogCanonicalSha256'],
            'unchangedOtherSpecsCanonicalSha256':policy['unchangedOtherSpecsCanonicalSha256'],
            'freshGateCount':52,'nativeArguments':args,'fullSeconds':5400,'dualSeconds':1800,'ownDoctorSeconds':900,
            'privatePolicyLineage':{'proposalSha256':PROPOSAL_SHA256,'rootReviewSha256':REVIEW_SHA256},
            'intentIsQualification':False,'originalDefault1200PassClaimed':False,
            'originalArtifactPath':str(artifact),'startedAt':time.time()}
    intent_ref=put(scope,'intent.json',canonical(intent))
    # No execution can precede this durable, exclusive intent.
    report_path=scope/'original-full-report.json'
    with os.fdopen(os.open(report_path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),'wb')as stream:
        tee=OutputTee(sys.stdout,stream)
        with contextlib.redirect_stdout(tee):
            code=namespace['main'](args)
        stream.flush();os.fsync(stream.fileno())
    need(type(code)is int and code in(0,1),'original_native_main_exitcode')
    report_raw=read_owned(report_path,MAX_REPORT);report=json.loads(report_raw)
    # Metadata failures do not rewrite the original report or its exit code.
    completed=False;artifact_ref=None;metadata_error=None
    try:
        need(report['schema']=='dev.xenoid.ci/v1' and report['profile']=='full' and report['fresh']is True
             and set(report['gates'])==set(policy['selectedGateNames']),'original_full_report_scope')
        need((code==0)==(report.get('ok')is True),'original_report_exitcode_consistency')
        if code==0:
            need(all(v['state']=='passed' and v['cacheHit']is False for v in report['gates'].values()),'all52_original_fresh_gates')
            raw_artifact=read_owned(artifact,65536);actual=json.loads(raw_artifact)
            need(actual['schema']=='dev.xenoid.full-live-evidence/v1' and actual['instance']==context.instance_name
                 and actual['identity']['instanceId']==context.instance_id
                 and actual['completedAt']>=math.floor(intent['startedAt']),'original_current_publisher_artifact')
            need(all(v=={'state':'passed','inputSha256':report['gates'][name]['inputSha256']} for name,v in actual['gates'].items()),
                 'original_published_gate_inputs_match_actual_report')
            artifact_ref=put(scope,'original-published-full-live-evidence.json',raw_artifact)
            completed=True
    except Exception as error:
        metadata_error={'type':type(error).__name__,'code':'cpu_sidecar_metadata_incomplete'}
    need(read_owned(gates_path,2*1024**2)==gates_raw,'original_gates_source_unchanged_after')
    result={'schema':'dev.xenoid.qa-full52-cpu-policy-result/v1','policyId':PROFILE,
            'policySha256':POLICY_SHA256,'runnerSha256':runner_sha,'operationBinding':binding,
            'intentReference':intent_ref,'originalNativeExitCode':code,
            'originalReportReference':{'path':str(report_path),'sha256':sha(report_raw),'bytes':len(report_raw)},
            'originalPublisherArtifactReference':artifact_ref,'sourceAndSidecarComplete':completed,
            'metadataError':metadata_error,'originalDefault1200PassClaimed':False,
            'nativeReportOrArtifactRewritten':False,'publicRunScope':public_scope(runner_sha,policy,completed)}
    put(scope,'result.json',canonical(result))
    return code

def admit_result(scope_directory,*,expected_operation,original_stdout_sha256,original_native_exitcode):
    """Source-owned sidecar admission; missing/failed metadata always refuses."""
    scope=Path(scope_directory)
    intent_raw=read_owned(scope/'intent.json',65536);intent=json.loads(intent_raw)
    result_raw=read_owned(scope/'result.json',65536);result=json.loads(result_raw)
    runner_sha=sha(read_owned(Path(__file__).resolve(),512*1024))
    need(intent['schema']=='dev.xenoid.qa-full52-cpu-policy-intent/v1'
         and result['schema']=='dev.xenoid.qa-full52-cpu-policy-result/v1','actual_sidecar_schemas')
    keys={'operationId','programSha256','scopeSha256'}
    need(type(expected_operation)is dict and set(expected_operation)in(keys,keys|{'creationSha256'}),'three_or_four_expected_binding_keys')
    binding,_=binding_from_creation(scope.parent,{k:expected_operation[k]for k in keys},runner_sha)
    if 'creationSha256'in expected_operation:
        need(expected_operation['creationSha256']==binding['creationSha256'],'actual_original_creation_hash')
    need(intent['policySha256']==result['policySha256']==POLICY_SHA256
         and intent['runnerSha256']==result['runnerSha256']==runner_sha
         and intent['operationBinding']==result['operationBinding']==binding,'same_source_owned_actual_scope')
    need(result['intentReference']['sha256']==sha(intent_raw)
         and result['sourceAndSidecarComplete']is True and result['originalNativeExitCode']==original_native_exitcode==0,
         'actual_success_sidecar_not_just_intent')
    raw=read_owned(result['originalReportReference']['path'],MAX_REPORT)
    need(sha(raw)==result['originalReportReference']['sha256']==original_stdout_sha256,'actual_original_native_stdout_join')
    report=json.loads(raw)
    need(report.get('ok')is True and report['fresh']is True and report['profile']=='full'
         and len(report['gates'])==52 and all(v['state']=='passed' and v['cacheHit']is False for v in report['gates'].values()),
         'original_real_fresh52_required')
    copied=read_owned(result['originalPublisherArtifactReference']['path'],65536)
    need(sha(copied)==result['originalPublisherArtifactReference']['sha256'],'exact_original_publisher_artifact_copy')
    need(result['publicRunScope']['originalDefault1200PassClaimed']is False
         and result['publicRunScope']['originalFreshCpuFull52Passed']is True,'explicit_cpu_only_claim')
    return {'intent':intent,'result':result,'report':report,'publicRunScope':result['publicRunScope'],
            'sidecarReference':{'path':str(scope/'result.json'),'sha256':sha(result_raw)}}

def main(argv=None):
    parser=argparse.ArgumentParser(description='Run the explicit source-owned CPU QA Full52 profile')
    parser.add_argument('--project-root',type=Path,required=True)
    parser.add_argument('--policy',type=Path,required=True)
    parser.add_argument('--operation-directory',type=Path,required=True)
    parser.add_argument('--scope-directory',type=Path,required=True)
    parser.add_argument('--expected-operation-id',required=True)
    parser.add_argument('--expected-program-sha256',required=True)
    parser.add_argument('--expected-scope-sha256',required=True)
    parser.add_argument('native_arguments',nargs=argparse.REMAINDER)
    a=parser.parse_args(argv);arguments=a.native_arguments
    if arguments[:1]==['--']: arguments=arguments[1:]
    return run(project_root=a.project_root,policy_path=a.policy,scope_directory=a.scope_directory,
               operation_directory=a.operation_directory,
               expected_operation={'operationId':a.expected_operation_id,'programSha256':a.expected_program_sha256,'scopeSha256':a.expected_scope_sha256},
               arguments=arguments)

if __name__=='__main__':
    raise SystemExit(main())
