Frozen functional source snapshots
==================================

This directory prepares code-only source distributions for the existing typed
source installer. It does not install a payload, start or recreate a device,
change an SDK worker, activate a descriptor, migrate graphics, or qualify a
release. The original base release and public113/SDK7e99/canonical25 defaults
remain unchanged. Existing 25 and 27 receipts retain their own selection.

Three versioned snapshots support the exact existing source chains:

| Source family | Native manifest | SDK manifest | Managed files |
|---|---|---|---|
| Functional115 | `a1fe8362…` | `b14f8cbe…` | 115 |
| Functional117 | `3ba56589…` | `5d362d36…` | 117 |
| Compatible128 | `0b9d8483…` | `ee78d99c…` | 128 |

The exact full manifests are stored under `native/` and `sdk/`. Only 24 distinct
changed source blobs (about 1 MiB) are stored under `payload/`; unchanged source
is read from the frozen legacy bundle. The builder validates every SHA, size
and declared mode, then produces the original full `nativebundle/manifest.json`
and `nativebundle/source/` layout. It does not introduce a runtime source resolver
or change the original a99 owner. The Native HEAD may include later developer
test fixes; those edits never silently enter a versioned snapshot.

The public CLI retains its exact legacy-registry path. Functional families are
available only through the existing explicit typed API and its caller-owned
quiescence, preservation, source-owner and installer guards. Each source step
needs a new Native process, actual closed-parent history and owned recovery
references. These archives provide code, never those live authorities.

Check deterministic archive content and transitive consumer pins locally:

```sh
python3 -B addons/rootfs-graphics/functional-source/build_distribution.py
python3 -B -m unittest discover -s tests -p test_functional_source_distribution.py
```

`--output NEW_DIRECTORY` writes create-only local archives and their SHA/size
preview. It refuses to overwrite a directory and does not issue device, service,
network or Git commands. The separate optional27 manifest is metadata only;
its binaries and release/default binding are not supplied or activated here.

The separate controller archive contains the unchanged public maintenance and
SDK stages plus an explicit third source layer. The first two stages still end
at public `a386a3f5…`; the third changes only the embedded registry from the exact
public registry prefix to the compatible registry. Its new public controller
hash is `aef7c38c…`, distinct from any privately derived canary loader. All other
controller AST nodes and incoming helper requirements remain unchanged.

The third stage reuses the pinned original SDK installer's transaction, job and
service checks, and adds a private physical owner journal. It saves the original
source before mutation and retains immutable source events. Rollback requires
the exact owned AFTER metadata; equal bytes in another inode are refused. A
partial owner requires an explicit recovery after its process generation has
closed. Unknown states are held; there is no automatic source replay.

Apply only after the original two stages and the required live review gates:

```sh
python3 controller-update/install-controller-addon.py --check
python3 controller-update/install-controller-addon.py --apply --restart-controller
python3 controller-update/functional/install-controller-functional-overlay.py --check
python3 controller-update/functional/install-controller-functional-overlay.py --apply --restart-controller
```

Keep the original two owner archives and the third owner archive. Roll back the
third layer with its `--rollback` before using the original SDK/maintenance
rollback tools. Use `--recover` only for an interrupted third owner. These
commands control the original controller service only; they do not activate a
source family or modify SDK pointers, Android data, images, identities or touch.

The old controller migration evidence is byte exact and retains its historical
scope. The new controller distribution explicitly records
`runtimeMigrationQualified: false` and an absent loaded-controller proof.
Source archive coherence does not establish a deployed or qualified controller.

Release, descriptor and runtime qualification fields remain `null`. Publication
and rollout require the genuine two public Full52/Doctor closures, independent
native/browser QA, fresh host/device state and the original owned backup and
rollback checks. CPU/software rendering remains disclosed; labels do not imply
physical Pixel6a hardware or GPU acceleration.
