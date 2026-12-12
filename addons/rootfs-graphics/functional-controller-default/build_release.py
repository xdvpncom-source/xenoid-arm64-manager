"""Deterministic held normal-controller entry package; original payload unchanged."""
import argparse,hashlib,importlib.util,json
from pathlib import Path
HERE=Path(__file__).resolve().parent;ADDON=HERE.parent
TAG='rootfs-graphics-addon-v3';BASE='https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/'+TAG+'/'
def sha(raw):return hashlib.sha256(raw).hexdigest()
def candidate():
 p=ADDON/'functional-source/build_distribution.py';raw=p.read_bytes();assert(sha(raw),len(raw))==('de39116c1cb2280571de825302524168f16b9b6f87a855f12e61a98f8e08b980',11287)
 spec=importlib.util.spec_from_file_location('_unchanged_controller_archive_builder',p);B=importlib.util.module_from_spec(spec);spec.loader.exec_module(B)
 original=B.controller_entries();payload=B.archive(original);code={n:((HERE/n).read_bytes(),0o755 if n=='install.py'else 0o644)for n in('install.py','observe.py')};tools=B.archive(code)
 m={'schema':'dev.xenoid.normal-public-controller-release/v1','tag':TAG,'target':'aef7c38cea98727e52234c137270b21c5acdf94fd23516d81907df9c42d5f8d6','runtimeQualified':False,'defaultActivation':False,'qualification':None,'actualLoadedControllerProof':None,
 'codeArchive':{'file':'xenoid-functional-controller-normal-tools.tar.gz','sha256':sha(tools),'bytes':len(tools),'url':BASE+'xenoid-functional-controller-normal-tools.tar.gz'},
 'controllerArchive':{'file':'xenoid-functional-controller-addon.tar.gz','sha256':sha(payload),'bytes':len(payload),'url':BASE+'xenoid-functional-controller-addon.tar.gz'},
 'codeFiles':{n:{'sha256':sha(b),'bytes':len(b),'mode':'%04o'%mode}for n,(b,mode)in code.items()},
 'controllerFiles':{n:{'sha256':sha(b),'bytes':len(b),'mode':'%04o'%mode}for n,(b,mode)in original.items()},
 'originalOwnersAndArchivesUnchanged':True,'upstreamPanelBootstrapModified':False,'normalCentralEntry':'install.sh --controller','livePrivate565UsesSeparateOwnedFormatBridge':True}
 return m,(json.dumps(m,sort_keys=True,indent=2)+'\n').encode(),tools,payload
def entry_source(pin):
 raw=(HERE/'install-entry.sh.in').read_bytes();assert raw.count(b'@MANIFEST_SHA@')==1;return raw.replace(b'@MANIFEST_SHA@',pin.encode())
def chain():
 p=HERE/'entry_chain.py';spec=importlib.util.spec_from_file_location('_pure_explicit_normal_entry_chain',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
def host_builder():
 p=ADDON/'functional-default/build_release.py';spec=importlib.util.spec_from_file_location('_normal_host_selected_entry_builder',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
def selected_release(raw):
 m,default,tools,payload=candidate()
 if raw is None:return m,default,tools,payload
 v=json.loads(raw);keys={'runtimeQualified','defaultActivation','qualification','actualLoadedControllerProof'}
 if {k:x for k,x in v.items()if k not in keys}!={k:x for k,x in m.items()if k not in keys}:raise ValueError('selected_controller_release_changes_frozen_inputs')
 if v['runtimeQualified']is not True or v['defaultActivation']is not True or not v['qualification']or not v['actualLoadedControllerProof']:raise ValueError('selected_controller_release_not_qualified')
 return v,raw,tools,payload
def write(path,*,selected_controller_release=None,host_entry=None):
 path=Path(path);assert path.is_absolute()and not path.exists();m,raw,tools,payload=selected_release(selected_controller_release);entry=entry_source(sha(raw));H=host_builder();E=chain()
 if selected_controller_release is not None and host_entry is None:raise ValueError('activated_rebuild_requires_explicit_selected_host_entry')
 if host_entry is None:host_entry=H.entry_source(H.sha(H.candidate()[1]))
 if host_entry!=H.entry_source(E.manifest_pin(host_entry)):raise ValueError('selected_host_entry_not_exact_template')
 outputs={'functional-controller-release.json':raw,'xenoid-functional-controller-normal-tools.tar.gz':tools,'xenoid-functional-controller-addon.tar.gz':payload,
          **E.compose((H.HERE/'base-install-v54.sh').read_bytes(),(H.HERE/'main-gate.sh.in').read_bytes(),host_entry,entry)};path.mkdir(mode=0o700)
 for n,b in outputs.items():(path/n).write_bytes(b)
 (path/'SHA256SUMS').write_text(''.join(sha(b)+'  '+n+'\n'for n,b in sorted(outputs.items())))
 return {'runtimeQualified':m['runtimeQualified'],'defaultActivation':m['defaultActivation'],'directory':str(path),'files':{n:{'sha256':sha(b),'bytes':len(b)}for n,b in outputs.items()},'qualificationExecutedByBuilder':False,'selectedPeerEntryPreserved':True}
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path);a=p.parse_args();print(json.dumps(write(a.output)if a.output else{'manifestSha256':sha(candidate()[1]),'runtimeQualified':False,'defaultActivation':False},sort_keys=True))
