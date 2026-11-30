Worker graphics addon with the pinned SDK compatibility fix

The v0.1.54 base installer and Android image stay the same. This entrypoint
installs the existing native9da / manifest0842 package and payload, then the
optional Manager SDK73 compatibility package before restoring any readers.
The SDK fix preserves ordinary-UID graphics probes through Broker's raw Docker
transport. Per-device graphics rollback-disabled markers remain untouched.

Supply a pinned publication-files.json containing the existing source/payload
rows plus xenoid-manager-sdk-compat.tar.gz. The SDK tar contains exactly five
flat files: install-sdk-compat.py, overlay_registry_v3.py, manifest.json,
script_host.py, and script_host.patch. Every asset has a fixed SHA and size in
the entrypoint. No network download or Android lifecycle command occurs here.

Example (append --check for a read-only package/native applicability check):
  python3 -B install-addon.py \
    --release-metadata publication-files.json \
    --release-metadata-sha256 <published-metadata-SHA256> \
    --source-archive xenoid-rootfs-graphics-source.tar.gz \
    --payload-archive xenoid-rootfs-graphics-payload.tar.gz \
    --sdk-archive xenoid-manager-sdk-compat.tar.gz

Use the separately pinned controller addon so normal controller reconnects
preserve registered native and SDK overlays. The controller's base SDK file
remains e6e; this worker selects SDK73 through its explicit registration.

Active user workers drain at their normal boundary. An unfinished transaction
refuses the install. Native source installation and registration run under the
existing deployment lock; that lock is released before the SDK installer takes
its own lock. Workers/timers restore only after both phases verify. SDK failure
keeps the original restore intent and paused readers; retry the exact same
three-archive command. It resumes safely without changing device data or the
saved per-device graphics choice. SDK source rollback is separately available
from the SDK package's owner installer and retains the immutable e6e backup.
