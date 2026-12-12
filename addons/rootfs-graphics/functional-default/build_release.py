"""Deterministic candidate normal128 distribution; no activation or publication."""
import hashlib
import argparse
import importlib.util
import json
from pathlib import Path
HERE=Path(__file__).resolve().parent;ADDON=HERE.parent
TAG='rootfs-graphics-addon-v3'
BASE_URL='https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/'+TAG+'/'
def sha(raw):return hashlib.sha256(raw).hexdigest()
def exact(path,digest,size=None):
 raw=Path(path).read_bytes()
 if sha(raw)!=digest or(size is not None and len(raw)!=size):raise ValueError('normal_release_original_source_changed')
 return raw
def candidate():
 path=ADDON/'functional-source/build_distribution.py';exact(path,'de39116c1cb2280571de825302524168f16b9b6f87a855f12e61a98f8e08b980',11287)
 spec=importlib.util.spec_from_file_location('_unchanged_text_archive_builder',path);B=importlib.util.module_from_spec(spec);spec.loader.exec_module(B)
 code={'install.py':((HERE/'install.py').read_bytes(),0o755),'preservation.py':((HERE/'preservation.py').read_bytes(),0o644),
       'fresh-default.py':((HERE/'fresh-default.py').read_bytes(),0o644),
       'fresh27-manifest.json':((HERE/'fresh27-manifest.json').read_bytes(),0o644),
       'legacy-install-addon.py':(exact(ADDON/'install-addon.py','f7ba1691f3cba5a708fb048b376d2ae039ca152b1152ab3d88a648a852423d9b',60509),0o644),
       'qa-tools/graphics_abi.py':(exact(ADDON/'qa-tools/graphics_abi.py','c367cfefea95de88c4a78566b90cd96d1b8badc4de8a47508fadb0381768446f',5645),0o644),
       'base-install-v54.sh':(exact(HERE/'base-install-v54.sh','c2c2360479a159072c060be1d80746d80a58d8fbfadc5a1571f337d30ce50a7d'),0o644)}
 code_raw=B.archive(code)
 archives={
 'bootstrapSource':{'file':'xenoid-rootfs-graphics-source.tar.gz','sha256':'b9a922a33a9eb50c261180d7062f6b972984016af9c4b3518741d3e419e3127e','bytes':2349982},
 'bootstrapSdk':{'file':'xenoid-manager-sdk-compat.tar.gz','sha256':'aa2fa60759ebeac77c99c59e1ba8572bbeee4b9a35e2f47df9cf252323fa88bf','bytes':129708},
 'canonical25Payload':{'file':'xenoid-rootfs-graphics-payload.tar.gz','sha256':'9c1049795bc32dc1293bce4d4f5e1c8bc85b56c8b7c270879d375ee0d5ac4311','bytes':27799917},
 'functional128':{'file':'xenoid-functional-source-0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965.tar.gz','sha256':'c93edea810239eddb525b4e3b4f0a73bd3592a5bef61d2ae4b2c000c3748fef1','bytes':2372251}}
 for row in archives.values():row['url']=BASE_URL+row['file']
 fresh=json.loads((HERE/'fresh27-archive.json').read_bytes())
 if set(fresh)!={'file','sha256','bytes','url'} or fresh['file']!='xenoid-fresh27-payload.tar.gz' or fresh['url']!=BASE_URL+fresh['file']:raise ValueError('exact_fresh27_archive_metadata')
 archives['fresh27Payload']=fresh
 m={'schema':'dev.xenoid.normal-functional-default-release/v1','tag':TAG,'baseRelease':'v0.1.54',
 'target':{'native':'0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965','sdk':'ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019','worker':'73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356','sourceFiles':128,'graphicsManifestSha256':'d22029150723e45cd336d3d7e909605ce38f329c14e7b139ad9991f0359913c8'},
 'archives':archives,'codeArchive':{'file':'xenoid-functional-default-tools.tar.gz','sha256':sha(code_raw),'bytes':len(code_raw),'url':BASE_URL+'xenoid-functional-default-tools.tar.gz'},
 'codeFiles':{n:{'sha256':sha(raw),'bytes':len(raw),'mode':'%04o'%mode}for n,(raw,mode)in code.items()},
 'runtimeQualified':False,'defaultActivation':False,'qualification':None,
 'controllerFinalSha256':'aef7c38cea98727e52234c137270b21c5acdf94fd23516d81907df9c42d5f8d6',
 'historical113BootstrapAndControllerOwnersUnchanged':True,'baseImageChanged':False,
 'existingInstanceGraphicsOrInputChanged':False,
 'freshGraphicsDefault':{'patchId':'4349e17d77942f3f2205105002f3c161a38dde663396f962f26b0e78593022f0','manifestSha256':'63234058e7ac2fe83a2cddd364e44e7f4521171601664855b3d3324a66680ec4','files':27,'futureUnrecordedInstancesOnly':True,'existingReceiptJournalAndDisableSelectionWins':True}}
 return m,(json.dumps(m,sort_keys=True,indent=2)+'\n').encode(),code_raw
def entry_source(manifest_sha):
 raw=(HERE/'install-entry.sh.in').read_bytes()
 if raw.count(b'@MANIFEST_SHA@')!=1:raise ValueError('one_manifest_pin_site')
 return raw.replace(b'@MANIFEST_SHA@',manifest_sha.encode())
def central_builder():
 p=ADDON/'functional-controller-default/build_release.py';spec=importlib.util.spec_from_file_location('_normal_central_selected_entry_builder',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
def selected_release(raw):
 m,default,code=candidate()
 if raw is None:return m,default,code
 v=json.loads(raw);keys={'runtimeQualified','defaultActivation','qualification'}
 if {k:x for k,x in v.items()if k not in keys}!={k:x for k,x in m.items()if k not in keys}:raise ValueError('selected_host_release_changes_frozen_inputs')
 if v['runtimeQualified']is not True or v['defaultActivation']is not True or not v['qualification']:raise ValueError('selected_host_release_not_qualified')
 return v,raw,code
def main_gate(entry_sha,controller_entry_sha=None):
 C=central_builder();E=C.chain()
 if controller_entry_sha is None:
  controller=C.entry_source(C.sha(C.candidate()[1]));controller_entry_sha=sha(controller)
 return E.gate((HERE/'main-gate.sh.in').read_bytes(),entry_sha,controller_entry_sha)
def write_candidate(directory,*,selected_host_release=None,controller_entry=None):
 directory=Path(directory)
 if not directory.is_absolute()or directory.exists():raise ValueError('new_absolute_candidate_output_required')
 m,raw,code=selected_release(selected_host_release);entry=entry_source(sha(raw));C=central_builder();E=C.chain()
 if selected_host_release is not None and controller_entry is None:raise ValueError('activated_rebuild_requires_explicit_selected_controller_entry')
 if controller_entry is None:controller_entry=C.entry_source(C.sha(C.candidate()[1]))
 if controller_entry!=C.entry_source(E.manifest_pin(controller_entry)):raise ValueError('selected_controller_entry_not_exact_template')
 outputs={'functional-default-release.json':raw,'xenoid-functional-default-tools.tar.gz':code,
          **E.compose((HERE/'base-install-v54.sh').read_bytes(),(HERE/'main-gate.sh.in').read_bytes(),entry,controller_entry)}
 directory.mkdir(mode=0o700)
 for name,value in outputs.items():
  with(directory/name).open('xb')as stream:stream.write(value)
 with(directory/'SHA256SUMS').open('x')as stream:
  stream.write(''.join(sha(value)+'  '+name+'\n'for name,value in sorted(outputs.items())))
 return {'directory':str(directory),'newCandidateFiles':sorted(outputs),'runtimeQualified':m['runtimeQualified'],'defaultActivation':m['defaultActivation'],
         'frozenInputArchivesAreSeparateAndUnchanged':True,'qualificationExecutedByBuilder':False,'selectedPeerEntryPreserved':True}
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path);args=p.parse_args()
 if args.output:print(json.dumps(write_candidate(args.output),sort_keys=True))
 else:
  m,raw,code=candidate();entry=entry_source(sha(raw));print(json.dumps({'candidateMetadataSha256':sha(raw),'codeArchiveSha256':sha(code),'entrySha256':sha(entry),'runtimeQualified':False,'defaultActivation':False},sort_keys=True))
