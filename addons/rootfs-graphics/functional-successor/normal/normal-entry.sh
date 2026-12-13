#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} == --help ]]; then
 cat <<'HELP'
Install the qualified host patch before official creation.
  --install-only             Preserve the existing instances without creating more.
  --accept-android-licenses  Pass license acceptance to the original bootstrap.
  --check                    Verify the exact packages without host changes.
  --recover-owned            Recover only the pending owned operation.
  --rollback-successor       Restore the predecessor from the owned source backup.
HELP
 exit 0
fi
for arg in "$@"; do
 case "$arg" in
  --install-only|--accept-android-licenses|--check|--recover-owned|--rollback-successor) ;;
  *) echo 'Unknown installer option.' >&2; exit 1 ;;
 esac
done
[[ $EUID == 0 ]] || { echo 'Run the installer with sudo -H.' >&2; exit 1; }
descriptor_sha='e143c31c4ada7e70c4077f51ee1d49f1fc146dc241b81a8a5ea49882ec37ba8f'
stage=$(mktemp -d /tmp/xenoid-source-installer.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
base='https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/'
fetch() {
 local release=$1 file=$2 digest=$3 target="$stage/$2"
 if [[ -n ${XENOID_SUCCESSOR_ASSETS:-} ]]; then
  cp -- "$XENOID_SUCCESSOR_ASSETS/$file" "$target"
 else
  curl --proto '=https' --tlsv1.2 -fsSL --retry 3 "$base$release/$file" -o "$target"
 fi
 printf '%s  %s\n' "$digest" "$target" | sha256sum --check --status
}
fetch rootfs-graphics-addon-v4 functional-successor-release.json "$descriptor_sha"
descriptor="$stage/functional-successor-release.json"
python3 -I -B - "$descriptor" "$stage/downloads.tsv" "$@" <<'PYMETA'
import json,re,sys
m=json.load(open(sys.argv[1]))
if m['schema']!='dev.xenoid.normal-host-successor/v1' or m['tag']!='rootfs-graphics-addon-v4':
 raise ValueError('unknown installer release')
if '--check' not in sys.argv[3:] and not (m['runtimeQualified'] is True and m['defaultActivation'] is True and m['qualification']):
 raise ValueError('release is awaiting runtime qualification')
rows=[(m['tag'],m['tools'])]+[('rootfs-graphics-addon-v3',v) for v in m['archives'].values()]
if len(rows)!=6 or len({r['file'] for _,r in rows})!=6:
 raise ValueError('release archive count')
with open(sys.argv[2],'x') as out:
 for tag,row in rows:
  if not (re.fullmatch(r'[a-zA-Z0-9_-]+[a-zA-Z0-9._-]*\.tar\.gz',row['file']) and
          re.fullmatch('[0-9a-f]{64}',row['sha256']) and 0<row['bytes']<=128*1024**2):
   raise ValueError('release archive metadata')
  out.write('%s\t%s\t%s\t%d\n'%(tag,row['file'],row['sha256'],row['bytes']))
PYMETA
while IFS=$'\t' read -r tag name digest bytes; do
 fetch "$tag" "$name" "$digest"
 [[ $(stat -c %s "$stage/$name") == "$bytes" ]]
done < "$stage/downloads.tsv"
python3 -I -B - "$descriptor" "$stage" <<'PYCODE'
import hashlib,json,os,pathlib,sys,tarfile
m=json.load(open(sys.argv[1]))
root=pathlib.Path(sys.argv[2])
output=root/'tools'
output.mkdir(mode=0o700)
with tarfile.open(root/m['tools']['file'],'r:gz') as archive:
 files=archive.getmembers()
 if len(files)!=len(m['toolFiles']) or {f.name for f in files}!=set(m['toolFiles']):
  raise ValueError('installer file set')
 for f in files:
  row=m['toolFiles'][f.name]
  rel=pathlib.PurePosixPath(f.name)
  if not (f.isfile() and f.size==row['bytes'] and f.size<=2*1024**2 and not rel.is_absolute()
          and '..' not in rel.parts and f.mode==int(row['mode'],8) and f.mode in (0o644,0o755)):
   raise ValueError('installer file metadata')
  data=archive.extractfile(f).read(f.size+1)
  if len(data)!=f.size or hashlib.sha256(data).hexdigest()!=row['sha256']:
   raise ValueError('installer file digest')
  path=output/rel
  path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
  with path.open('xb') as stream:
   stream.write(data)
   os.fchmod(stream.fileno(),f.mode)
PYCODE
python3 -I -B "$stage/tools/install.py" --release "$descriptor" --release-sha256 "$descriptor_sha" --asset-root "$stage" "$@"
