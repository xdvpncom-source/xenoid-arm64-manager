#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} == --help ]]; then
 cat <<'HELP'
Install source128 and the verified future-device graphics/input patches before official device creation.
  --install-only             Prepare the host without creating a device.
  --accept-android-licenses  Accept the original base toolchain licenses.
  --check                    Validate the release packages without host changes.
  --recover-owned            Recover the original owned operation; create no devices.
HELP
 exit 0
fi
[[ $EUID == 0 ]] || { echo 'Run the normal installer with sudo -H.' >&2; exit 1; }
release_base='https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-addon-v3/'
manifest_sha='4df0a89a1ede41e58874d0cf08ced29b55f5b201d7175c8dc1e562e89cba1250'
stage=$(mktemp -d /tmp/xenoid-functional-install.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
curl --proto '=https' --tlsv1.2 -fsSL --retry 3 "${release_base}functional-default-release.json" -o "$stage/release.json"
printf '%s  %s\n' "$manifest_sha" "$stage/release.json" | sha256sum --check --status
python3 - "$stage/release.json" "$stage/downloads.tsv" "$@" <<'PYMETA'
import json,re,sys
m=json.load(open(sys.argv[1]));check='--check' in sys.argv[3:]
assert m['schema']=='dev.xenoid.normal-functional-default-release/v1' and m['tag']=='rootfs-graphics-addon-v3'
assert check or (m['runtimeQualified'] is True and m['defaultActivation'] is True and m['qualification'] is not None), 'Candidate normal128 default is not activated'
rows=[m['codeArchive'],*m['archives'].values()]
assert len(rows)==len({r['file'] for r in rows})==6
with open(sys.argv[2],'x') as out:
 for r in rows:
  assert re.fullmatch('[a-zA-Z0-9._-]+',r['file']) and re.fullmatch('[a-f0-9]{64}',r['sha256']) and 0<r['bytes']<=128*1024**2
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
with tarfile.open(root/m['codeArchive']['file'],'r:gz') as tar:
 members=tar.getmembers();assert {r.name for r in members}==set(m['codeFiles']) and len(members)==len(m['codeFiles'])
 for r in members:
  p=pathlib.PurePosixPath(r.name);assert r.isfile() and not p.is_absolute() and '..' not in p.parts
  row=m['codeFiles'][r.name];assert r.size==row['bytes'] and r.mode==int(row['mode'],8) and r.size<=2*1024**2
  raw=tar.extractfile(r).read(r.size+1);assert len(raw)==r.size and hashlib.sha256(raw).hexdigest()==row['sha256']
  path=target.joinpath(*p.parts);path.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
  fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,int(row['mode'],8))
  with os.fdopen(fd,'wb') as out:out.write(raw)
PYCODE
python3 -B "$stage/code/install.py" --manifest "$stage/release.json" --manifest-sha256 "$manifest_sha" --asset-root "$stage" "$@"
