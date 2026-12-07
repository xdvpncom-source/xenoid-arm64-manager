# Patched scrcpy host QA dependency

This source route builds scrcpy 3.3.4 with the local timeout publication patch.
It is a host QA dependency, separate from the Android image and Xenoid input.
The patch moves existing deadline/callback/userdata initialization before thread
creation. The original Apache 2.0 LICENSE and the local NOTICE are included.
This does not establish the cause of any particular crash.

The files in this directory are the byte-exact reviewed builder, validator and
seven patch assets. The immutable input template pins source commit
fb6381f5b9bb96f3fa823d899f4c32de2ec84ab3 and official server3.3.4; verify
the downloaded source.tar.gz (465718 bytes, SHA598ba485f764308a48ccaac3b62f9dbb108faa1b0c293194235d3e1d3c3cd4d2)
and scrcpy-server (90980 bytes, SHA8588238c9a5a00aa542906b6ec7e6d5541d9ffb9b5d0f6e1bc0e365e2303079e)
against validate.py before starting the builder. Both URLs are in the template.

Supply a fresh local operationId matching [a-z][a-z0-9-]{11,95} in a new
build-spec.json copied from build-spec.template.json. The template's UNBOUND
value intentionally refuses. Use new empty private /work and /out directories;
never reuse an unknown partial build or an existing prefix. Mount this complete
source/assets directory read-only at /assets (including build-spec.json and the
two verified downloads), the new work directory at /work and the new prefix at
/out. In the pinned linux/arm64 builder image
docker.io/library/ubuntu@sha256:cd04f18ea6639206fcecf4c148bde909cd08098e1d0569117c2af59242059558,
set only the build child XENOID_SCRCPY_BUILD_OP_ID to that same operationId and
invoke sh /assets/bundle.sh. The existing builder requires root inside that
container, at least 2GiB available memory and 4GiB available disk on the host;
retain CPU2, memory/swap1536MiB and pids512. Do not mount Docker socket, host
system directories, /dev/kvm or GPU devices. Parent owns lifecycle/deadline and
cleanup; the original bounded owner uses a 1800-second container deadline.

The original builder installs its build packages only inside this container,
applies exactly app/src/util/timeout.c, then uses release/strip/nodownload Meson,
compile_app=true, compile_server=false, usb=false, v4l2=false and ninja -j2.
It packages the exact ELF dependency closure and records installed package
versions, source, patch, licenses, loader resolution and version/help results.
Package repositories may advance, so a new build needs its own real manifest
and actual qualification; source reproducibility is not a promise of identical
future ELF bytes. Do not reuse a historical manifest for a different build.

The launcher unsets LD_LIBRARY_PATH/LD_PRELOAD and uses its own private loader,
private libraries, fixed /usr/bin/adb and own official server. It never replaces
the global scrcpy alias. Version/help alone is not recording/camera/Full proof.
Before a camera test, rehash the actual complete selected bundle and retain its
manifest. This bundle has no icon: use a separately authenticated official
app/data/icon.png (6530 bytes, SHA8e8ca237898faa16014cdd118396af53405b423f3db0508c50cc3edce08eb313)
from that exact source archive, and bind its stable regular-file identity.

Camera selection: pass --scrcpy-bin /absolute/prefix/bin/scrcpy to the camera
script. For Full, set child-only XENOID_SCRCPY_BIN and the actual manifest SHA in
XENOID_SCRCPY_BUNDLE_MANIFEST_SHA256; set child SCRCPY_ICON_PATH to the verified
icon. Keep the existing SDL dummy/software/private0700 XDG setup. Keep PATH,
HOME, env.sh, Android image IDs and Xenoid input unchanged. The GateRunner
selector applies only to camera-runtime, uses the same command for input hashing
and execution, and hashes actual launcher/manifest/client/loader/icon identity.
It preserves the original 52-gate catalogue, camera flags/time limit, case
verdicts and Doctor. Runtime admission must still authenticate the complete
bundle before/after; the generic selector's partial file checks do not replace
the complete original bundle validator.

This package is SOURCE ONLY. Actual current source CAS, a fresh explicit-client
functional check, all preservation guards and real Full/Doctor results remain
required. No client, build, install or runtime plan was executed by generating it.
