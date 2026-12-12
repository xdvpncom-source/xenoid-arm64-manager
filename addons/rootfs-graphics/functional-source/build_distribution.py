#!/usr/bin/env python3
"""Build deterministic text-only source snapshots; never install or activate.

Every output retains the original full a99 bundle layout. Shared legacy source
is read in place; only distinct functional source bytes are stored here. The
default remains public113/SDK7e99 and canonical25. Native HEAD is not a snapshot.
Controller activation and runtime/release qualification remain separate holds.
"""
import argparse,ast,gzip,hashlib,io,json,os,re,stat,tarfile
from pathlib import Path
HERE=Path(__file__).resolve().parent;ADDON=HERE.parent
INDEX='dev.xenoid.functional-source-distribution/v1'
BASE_NATIVE='6afba9807dfc6803cbcc86ff211dc9277c3620f72ec6ae458d62d0355d00127f'
BASE_SDK='7e99e630fb159c9aa80547a0c102022ddd8c1e80dfdd084d7c30cb16be161bed'
CANONICAL25='d22029150723e45cd336d3d7e909605ce38f329c14e7b139ad9991f0359913c8'
OWNER='a99fa2abbef1fe72de2c8bceb542b7996662b3b078b0e668df56c548b65d6183'
CONTROLLER_INDEX='9e56d221250c3ce60063fbe37c3b9722f83ca84b36b2014a9b2f19517878adbe'
WORKER='73a1446e4eebd591de9d5103ffc62428a0715248322367e104cb69a97690a356'
FAMILIES={
 'private115':('a1fe83627a4ad0823ce3ebdc344b0d0784eb59824301216a070ebe3aa379a03f','b14f8cbe4aac62401698b4628efceb49ce853fac562d6eb176570966b0fc473f',115),
 'private117':('3ba56589cbf3eb27a7b5f2e64466696f691d06cd46f86c53d7b4c3cb2abfb211','5d362d369b13c701c8469dfe2b2f71a3ce8caff1dfafab02844cd496eb9de871',117),
 'compatible128':('0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965','ee78d99cbddb03430b533d36b0309243573e6f00defb7869b6525cd436321019',128)}
def need(v,c):
 if not v:raise ValueError('functional_source_distribution_'+c)
def sha(b):return hashlib.sha256(b).hexdigest()
def canonical(v):return(json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode()
def stamp(s):return(s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
def read(path,maximum=2*1024**2):
 p=Path(path);s=p.lstat();need(p.resolve(strict=True)==p and stat.S_ISREG(s.st_mode)and s.st_nlink==1 and not s.st_mode&0o022 and s.st_size<=maximum,'ordinary_bounded_source')
 with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),'rb')as f:
  need(stamp(s)==stamp(os.fstat(f.fileno())),'source_open_raced');raw=f.read(maximum+1);after=os.fstat(f.fileno())
 need(stamp(s)==stamp(after)==stamp(p.lstat())and len(raw)==s.st_size,'source_changed');return raw
def pinned(path,pin):
 raw=read(path);need(sha(raw)==pin,'source_pin');return raw
def relative(name):
 p=Path(name);need(type(name)is str and name and not p.is_absolute()and all(x not in('..','.')for x in p.parts),'relative_path');return p
def assignment(raw,name):
 nodes=[n for n in ast.parse(raw).body if isinstance(n,ast.Assign)and any(isinstance(v,ast.Name)and v.id==name for v in n.targets)];need(len(nodes)==1,'one_source_binding');return ast.literal_eval(nodes[0].value)
def entry_source(row):
 rel=relative(row['path']);need(row['mode']in('0644','0755')and re.fullmatch('[a-f0-9]{64}',row['sha256'])and type(row['bytes'])is int and 0<row['bytes']<=2*1024**2,'source_bom_row');baseline=ADDON/'nativebundle/source'/rel;raw=read(baseline)if baseline.is_file()else None
 if raw is not None and(sha(raw),len(raw),stat.S_IMODE(baseline.stat().st_mode))==(row['sha256'],row['bytes'],int(row['mode'],8)):return raw
 raw=pinned(HERE/'payload'/row['sha256'],row['sha256']);need(len(raw)==row['bytes']and not raw.startswith(b'\x7fELF')and b'\x00'not in raw,'text_source_payload');return raw
class SourceTarInfo(tarfile.TarInfo):
 def tobuf(self,format=tarfile.DEFAULT_FORMAT,encoding=tarfile.ENCODING,errors='surrogateescape'):
  # Python versions differ in regular-file device padding. Freeze the original
  # zero-padding encoding, including its checksum, rather than inheriting it.
  raw=super().tobuf(format,encoding,errors);need(format==tarfile.USTAR_FORMAT and len(raw)==512 and self.isfile(),'regular_ustar_header');raw=raw[:329]+bytes(16)+raw[345:];raw=raw[:148]+b'        '+raw[156:];return raw[:148]+('%06o\0 '%sum(raw)).encode()+raw[156:]

def archive(entries):
 out=io.BytesIO()
 with gzip.GzipFile(filename='',fileobj=out,mode='wb',mtime=0,compresslevel=9)as compressed:
  with tarfile.open(fileobj=compressed,mode='w',format=tarfile.USTAR_FORMAT)as tar:
   for name,(raw,mode)in sorted(entries.items()):
    relative(name);info=SourceTarInfo(name);info.size=len(raw);info.mode=mode;info.uid=info.gid=info.mtime=0;info.uname=info.gname='';tar.addfile(info,io.BytesIO(raw))
 return out.getvalue()
def family_entries(name):
 native,sdk,count=FAMILIES[name];nraw=pinned(HERE/'native'/native,native);sraw=pinned(HERE/'sdk'/sdk,sdk);m=json.loads(nraw);s=json.loads(sraw);need(len(m['files'])==count and len({r['path']for r in m['files']})==count and s['nativeManifestSha256']==native and s['afterSha256']==WORKER,'original_family_pair');entries={'nativebundle/apply.py':(pinned(ADDON/'nativebundle/apply.py',OWNER),0o755),'nativebundle/manifest.json':(nraw,0o644),'sdk-manifest.json':(sraw,0o644),'SOURCE-NOTICES.md':(read(ADDON/'SOURCE-NOTICES.md'),0o644)}
 for r in m['files']:entries['nativebundle/source/'+r['path']]=(entry_source(r),int(r['mode'],8))
 for key in('rootfs_graphics_addon','rootfs_graphics_host_memory_addon'):
  r=m[key];p=HERE/r['path']if(HERE/r['path']).is_file()else ADDON/r['path'];raw=pinned(p,r['sha256']);need(len(raw)==r['bytes'],'qa_row_bytes');entries[r['path']]=(raw,int(r['mode'],8))
 return entries
def default_source_entries():
 mraw=pinned(ADDON/'nativebundle/manifest.json',BASE_NATIVE);m=json.loads(mraw);info=json.loads(read(ADDON/'distribution.json'));installer=read(ADDON/'install-source.py');need(info['nativeManifestSha256']==BASE_NATIVE and info['installerSha256']==sha(installer),'default_source_binding');need(sha(read(ADDON/'nativebundle/source/data/graphics/rootfs-patch.json'))==CANONICAL25,'canonical25_default_changed');entries={'distribution.json':(read(ADDON/'distribution.json'),0o644),'install-source.py':(installer,0o755),'nativebundle/apply.py':(pinned(ADDON/'nativebundle/apply.py',OWNER),0o755),'nativebundle/manifest.json':(mraw,0o644)}
 for r in m['files']:
  p=ADDON/'nativebundle/source'/relative(r['path']);raw=pinned(p,r['sha256']);need(len(raw)==r['bytes']and stat.S_IMODE(p.stat().st_mode)==int(r['mode'],8),'legacy_source_mode');entries['nativebundle/source/'+r['path']]=(raw,int(r['mode'],8))
 for key in('rootfs_graphics_addon','rootfs_graphics_host_memory_addon','rootfs_graphics_rollback'):
  r=m[key];raw=pinned(ADDON/r['path'],r['sha256']);need(len(raw)==r['bytes'],'legacy_qa_rollback');entries[r['path']]=(raw,int(r['mode'],8))
 for leaf in('README.en.md','README.fa.md'):
  if(ADDON/leaf).is_file():entries[leaf]=(read(ADDON/leaf),0o644)
 return entries
def sdk_entries():
 outer=read(ADDON/'install-addon.py');declared=assignment(outer,'SDK_FILES');entries={}
 for name,pin in declared.items():
  raw=pinned(ADDON/'sdk-compat'/relative(name),pin[0]);need(len(raw)==pin[1],'sdk_file_size');entries[name]=(raw,0o755 if name in('script_host.py','install-sdk-compat.py')else 0o644)
 need(sha(entries['manifest.json'][0])==BASE_SDK and sha(entries['script_host.py'][0])==WORKER,'legacy_sdk_default');return entries
def controller_entries():
 raw=pinned(HERE/'controller-distribution.json',CONTROLLER_INDEX);m=json.loads(raw);need(m['schema']=='dev.xenoid.public-functional-controller-distribution/v1'and m['runtimeMigrationQualified']is False and m['actualLoadedControllerProof']is None and m['releaseBinding']is None and m['automaticInstall']is False and m['originalPublic113Sdk7e99DefaultPreserved']is True,'held_controller_distribution');entries={'functional-source/controller-distribution.json':(raw,0o644),'functional-source/README.md':(read(HERE/'README.md'),0o644)}
 for name,row in m['sourceFiles'].items():
  relative(name);raw=pinned(ADDON/name,row['sha256']);need(len(raw)==row['bytes']and row['mode']in('0644','0755'),'controller_source_row');entries[name]=(raw,int(row['mode'],8))
 # The old migration evidence remains a historical input at its old path.
 historical=read(ADDON/'controller-overlay-pins.json');need(json.loads(historical)['sourceSha256']['controller-program.py']==m['originalPublicFinalSha256'],'historical_controller_evidence_scope');entries['controller-overlay-pins.json']=(historical,0o644);return entries


def build_archives():
 index=json.loads(read(HERE/'distribution.json'));need(index['schema']==INDEX and index['defaultNative']==BASE_NATIVE and index['defaultSdk']==BASE_SDK and index['canonical25ManifestSha256']==CANONICAL25 and index['releaseBinding']is None and index['descriptorActivation']is None and index['runtimeQualification']is None and index['automaticInstallOrDefaultSelection']is False,'explicit_held_default_scope');outputs={'xenoid-rootfs-graphics-source.tar.gz':archive(default_source_entries()),'xenoid-manager-sdk-compat.tar.gz':archive(sdk_entries()),'xenoid-functional-controller-addon.tar.gz':archive(controller_entries())}
 for name,(native,sdk,count)in FAMILIES.items():outputs['xenoid-functional-source-'+native+'.tar.gz']=archive(family_entries(name))
 return outputs
def report(outputs=None):
 outputs=build_archives()if outputs is None else outputs;outer=read(ADDON/'install-addon.py');pins=assignment(outer,'FUNCTIONAL_CONSUMERS');need(all((sha(read(ADDON/p)),len(read(ADDON/p)))==tuple(pin)for p,pin in pins.items()),'six_consumer_transitive_pin');source=read(ADDON/'install-source.py');source_pins=assignment(source,'FUNCTIONAL_MODULE_PINS');need(all((sha(read(ADDON/('sdk-compat/'+p if p=='install-sdk-compat.py'else p))),len(read(ADDON/('sdk-compat/'+p if p=='install-sdk-compat.py'else p))))==tuple(pin)for p,pin in source_pins.items()),'source_api_transitive_pin');source_pin=sha(outputs['xenoid-rootfs-graphics-source.tar.gz']);return{'schema':'dev.xenoid.functional-source-archive-preview/v1','sourceOnly':True,'archives':{name:{'sha256':sha(raw),'bytes':len(raw)}for name,raw in sorted(outputs.items())},'functionalConsumerPins':{**pins,'install-addon.py':(sha(outer),len(outer))},'defaultSourceArchivePinMatchesInstaller':assignment(outer,'SOURCE_ARCHIVE_SHA256')==source_pin,'legacy113Sdk7e99Canonical25Preserved':True,'functionalSnapshots':[{'native':n,'sdk':s,'sourceFiles':count}for n,s,count in FAMILIES.values()],'controllerArchiveSourceCoherent':True,'controllerArchiveRequiresExplicitThirdStage':True,'controllerRuntimeMigrationQualified':False,'controllerActualLoadedRouteProof':None,'releaseBinding':None,'descriptorActivation':None,'runtimeQualification':None,'sourceFamily0b9OrSdkWorker73Changed':False,'defaultMigrationOrRuntimeControlsPerformed':False}
def write(output):
 output=Path(output);need(not output.exists(),'output_must_be_new');outputs=build_archives();preview=report(outputs);need(preview['defaultSourceArchivePinMatchesInstaller'],'default_archive_pin_not_bound');output.mkdir(parents=True,mode=0o700)
 for name,raw in outputs.items():
  with(output/name).open('xb')as f:f.write(raw)
 with(output/'source-archive-preview.json').open('xb')as f:f.write(canonical(preview))
 return preview
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path);args=p.parse_args();print(json.dumps(write(args.output)if args.output else report(),sort_keys=True,indent=2))
