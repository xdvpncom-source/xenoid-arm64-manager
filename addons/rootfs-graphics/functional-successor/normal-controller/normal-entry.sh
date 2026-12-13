#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} == --help ]]; then
 cat <<'HELP'
Install the successor controller reader on a recognized public panel.
  --check           Inspect the controller and verify packages without controls.
  --rollback        Reverse only this installer's source changes.
  --recover-owned   Undo acknowledged stages of a closed partial operation.
  --controller-root PATH, --archive PATH
  --public-tail-archive PATH, --public-sdk-archive PATH
An independent running target can be verified read-only. Its own installer retains rollback.
HELP
 exit 0
fi
args=("$@")
while (( $# )); do
 case "$1" in
  --check|--rollback|--recover-owned) shift ;;
  --controller-root|--archive|--public-tail-archive|--public-sdk-archive)
   [[ $# -ge 2 && $2 == /* ]] || { echo 'Expected an absolute path.' >&2; exit 1; }
   shift 2 ;;
  *) echo 'Unknown controller option.' >&2; exit 1 ;;
 esac
done
[[ $EUID == 0 ]] || { echo 'Run the controller installer with sudo -H.' >&2; exit 1; }
manifest_sha='aa22ebc1196208073e9feb6bbc21709241bc936e7a8c8e18998b6d2f86ca391f'
stage=$(mktemp -d /tmp/xenoid-controller-install.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
base='https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v4/'
fetch() {
 local name=$1 digest=$2 target="$stage/$1"
 if [[ -n ${XENOID_SUCCESSOR_ASSETS:-} ]]; then
  cp -- "$XENOID_SUCCESSOR_ASSETS/$name" "$target"
 else
  curl --proto '=https' --tlsv1.2 -fsSL --retry 3 "$base$name" -o "$target"
 fi
 printf '%s  %s\n' "$digest" "$target" | sha256sum --check --status
}
fetch functional-successor-controller-release.json "$manifest_sha"
descriptor="$stage/functional-successor-controller-release.json"
python3 -I -B - "$descriptor" "$stage/downloads.tsv" "$base" "${args[@]}" <<'PYMETA'
import json,re,sys
m=json.load(open(sys.argv[1]))
if m['schema']!='dev.xenoid.normal-public-controller-release/v2' or m['tag']!='rootfs-graphics-addon-v4':
 raise ValueError('unknown controller release')
if '--check' not in sys.argv[4:] and not (m['runtimeQualified'] is True and m['defaultActivation'] is True
                                          and m['qualification'] and m['actualLoadedControllerProof']):
 raise ValueError('controller release is awaiting runtime qualification')
rows=[m['codeArchive'],m['controllerArchive']]
if len({r['file'] for r in rows})!=2:
 raise ValueError('duplicate assets')
with open(sys.argv[2],'x') as out:
 for r in rows:
  if not (re.fullmatch('[a-zA-Z0-9._-]+',r['file']) and re.fullmatch('[a-f0-9]{64}',r['sha256'])
          and 0<r['bytes']<=8*1024**2 and r['url']==sys.argv[3]+r['file']):
   raise ValueError('unknown asset')
  out.write(r['file']+'\t'+r['sha256']+'\t'+str(r['bytes'])+'\n')
PYMETA
while IFS=$'\t' read -r name digest bytes; do
 fetch "$name" "$digest"
 [[ $(stat -c %s "$stage/$name") == "$bytes" ]]
done < "$stage/downloads.tsv"
python3 -I -B - "$descriptor" "$stage" <<'PYCODE'
import hashlib,json,os,pathlib,tarfile,sys
m=json.load(open(sys.argv[1]))
root=pathlib.Path(sys.argv[2])
target=root/'code'
target.mkdir(mode=0o700)
with tarfile.open(root/m['codeArchive']['file'],'r:gz') as archive:
 members=archive.getmembers()
 if len(members)!=2 or {r.name for r in members}!=set(m['codeFiles']) or set(m['codeFiles'])!={'install.py','observe.py'}:
  raise ValueError('unexpected controller tools')
 for r in members:
  row=m['codeFiles'][r.name]
  if not (r.isfile() and r.size==row['bytes'] and r.mode==int(row['mode'],8) and r.size<=262144):
   raise ValueError('bad tool metadata')
  raw=archive.extractfile(r).read(r.size+1)
  if len(raw)!=r.size or hashlib.sha256(raw).hexdigest()!=row['sha256']:
   raise ValueError('tool content changed')
  fd=os.open(target/r.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,r.mode)
  with os.fdopen(fd,'wb') as out:
   out.write(raw)
PYCODE
python3 -I -B "$stage/code/install.py" --manifest "$descriptor" --manifest-sha256 "$manifest_sha" --asset-root "$stage" "${args[@]}"
