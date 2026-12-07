#!/bin/sh
# Fixed bootstrap INSIDE the owned Docker builder only. Never source on host.
set -eu
[ -f /.dockerenv ] || { echo 'container marker absent' >&2; exit 90; }
[ "$(id -u)" = 0 ] || exit 91
case "${XENOID_SCRCPY_BUILD_OP_ID:-}" in ''|*[!a-z0-9-]*) exit 92;; esac
[ "${#XENOID_SCRCPY_BUILD_OP_ID}" -ge 12 ] || exit 93
[ "${#XENOID_SCRCPY_BUILD_OP_ID}" -le 96 ] || exit 94
if ! command -v python3 >/dev/null 2>&1; then
  DEBIAN_FRONTEND=noninteractive apt-get update
  DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3
fi
exec python3 -B /assets/bundle.py --spec /assets/build-spec.json --output /out --work /work
