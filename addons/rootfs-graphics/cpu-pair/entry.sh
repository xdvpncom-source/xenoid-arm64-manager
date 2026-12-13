#!/usr/bin/env bash
set -euo pipefail
if [[ ${1:-} == --help ]]; then
 cat <<'HELP'
Use the pinned v4 installation with the released CPU pair for new instances.
  --install-only            Install without creating any device.
  --include-stopped-inheritors  Include stopped instances that inherit the default.
  --check                   Validate the packages in temporary storage only.
  --accept-android-licenses Pass license acceptance to the original bootstrap.
  --rollback-cpu-default    Restore the previous default for future devices.
  --recover-cpu-default     Complete an interrupted owned pointer update.
  --recover-owned           Recover a v4 source update.
  --rollback-successor      Restore v4 source after CPU default restoration.
HELP
 exit 0
fi
for arg in "$@"; do
 case "$arg" in
  --install-only|--include-stopped-inheritors|--check|--accept-android-licenses|--recover-owned|--rollback-successor|--rollback-cpu-default|--recover-cpu-default) ;;
  *) echo 'Unknown installer option.' >&2; exit 1 ;;
 esac
done
[[ $EUID == 0 ]] || { echo 'Run with sudo -H on an Xenoid host.' >&2; exit 1; }
descriptor='a772e48b8a00820bc4ff344fe2fb934b14ea51c94bdf1c8b9372e18f7b44f7e1'
stage=$(mktemp -d /tmp/xenoid-cpu-entry.XXXXXXXX)
trap 'rm -rf -- "$stage"' EXIT
fetch() {
 local name=$1 hash=$2
 if [[ -n ${XENOID_SUCCESSOR_ASSETS:-} ]]; then
  cp -- "$XENOID_SUCCESSOR_ASSETS/$name" "$stage/$name"
 else
  curl -q --proto '=https' --proto-redir '=https' --tlsv1.2 -fsSL --retry 3 --max-filesize 1048576 \
   "https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/rootfs-graphics-cpu-pair-v1/$name" -o "$stage/$name"
 fi
 printf '%s  %s\n' "$hash" "$stage/$name" | sha256sum --check --status
}
fetch cpu-pair-release.json "$descriptor"
fetch xenoid-cpu-pair.py 'a4374ec5c7c4c6c00d4ec6f93c9e517b7ddca64535b07011d10bb50d21437727'
python3 -I -B "$stage/xenoid-cpu-pair.py" --release "$stage/cpu-pair-release.json" --release-sha256 "$descriptor" "$@"
