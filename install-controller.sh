#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} == --help ]]; then
 cat <<'HELP'
Normal central controller install/update: original two public owners, then public functional registry owner.
  --check           Validate the candidate and inspect without controls.
  --rollback        Reverse this normal entry's owned source stages.
  --recover-owned   Explicitly undo a closed, known partial transaction.
  --controller-root PATH, --archive PATH
The existing live private565 loader requires the separate owned format bridge.
HELP
 exit 0
fi
[[ $EUID == 0 ]] || { echo 'Run the controller installer with sudo -H.' >&2; exit 1; }
release_base='https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v3/'
manifest_sha='58ab832be8480841cfc3ba5e31bbbf2068336641ad3449869c44a18d8cd41822'
stage=$(mktemp -d /tmp/xenoid-controller-install.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
curl --proto '=https' --tlsv1.2 -fsSL --retry 3 "${release_base}functional-controller-release.json" -o "$stage/release.json"
printf '%s  %s\n' "$manifest_sha" "$stage/release.json" | sha256sum --check --status
python3 - "$stage/release.json" "$stage/downloads.tsv" "$@" <<'PYMETA'
import json,re,sys
m=json.load(open(sys.argv[1]));check='--check'in sys.argv[3:]
assert m['schema']=='dev.xenoid.normal-public-controller-release/v1'and m['tag']=='rootfs-graphics-addon-v3'
assert check or(m['runtimeQualified']is True and m['defaultActivation']is True and m['qualification']is not None),'Candidate normal controller entry is not activated'
rows=[m['codeArchive'],m['controllerArchive']];assert len({r['file']for r in rows})==2
with open(sys.argv[2],'x')as out:
 for r in rows:
  assert re.fullmatch('[a-zA-Z0-9._-]+',r['file'])and re.fullmatch('[a-f0-9]{64}',r['sha256'])and 0<r['bytes']<=8*1024**2
  assert r['url']=='https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v3/'+r['file']
  out.write(r['file']+'\t'+r['sha256']+'\t'+str(r['bytes'])+'\n')
PYMETA
while IFS=$'\t' read -r name digest bytes; do
 curl --proto '=https' --tlsv1.2 -fsSL --retry 3 "$release_base$name" -o "$stage/$name"
 [[ $(stat -c %s "$stage/$name") == "$bytes" ]]
 printf '%s  %s\n' "$digest" "$stage/$name" | sha256sum --check --status
done < "$stage/downloads.tsv"
python3 - "$stage/release.json" "$stage" <<'PYCODE'
import hashlib,json,os,pathlib,tarfile,sys
m=json.load(open(sys.argv[1]));root=pathlib.Path(sys.argv[2]);target=root/'code';target.mkdir(mode=0o700)
with tarfile.open(root/m['codeArchive']['file'],'r:gz')as tar:
 members=tar.getmembers();assert len(members)==len(m['codeFiles'])and{r.name for r in members}==set(m['codeFiles'])
 for r in members:
  p=pathlib.PurePosixPath(r.name);row=m['codeFiles'][r.name];assert r.isfile()and not p.is_absolute()and'..'not in p.parts and r.size==row['bytes']and r.mode==int(row['mode'],8)and r.size<=262144
  raw=tar.extractfile(r).read(r.size+1);assert len(raw)==r.size and hashlib.sha256(raw).hexdigest()==row['sha256']
  fd=os.open(target/r.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,r.mode)
  with os.fdopen(fd,'wb')as out:out.write(raw)
PYCODE
python3 -B "$stage/code/install.py" --manifest "$stage/release.json" --manifest-sha256 "$manifest_sha" --asset-root "$stage" "$@"
