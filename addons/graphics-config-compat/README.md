# Configuration serializer compatibility

The main `qa/qa_graphics.py` supports both the current native `config_dict`
serializer and older native releases that serialize their frozen configuration
with `dataclasses.asdict`. The fallback is used only for the existing resume
configuration comparison. Ownership, plan, runtime and acceptance checks remain
required.

`live-config-serializer.patch` records the same import-only change for the
deployed fleet variant, preserving its additional runtime compatibility code.
Apply it only to an exact recognized file:

- Before SHA-256: `79c3323514487e692f124abb5eb7ec028e0b37358f3b0fc152a7d83b9122b30e`
- After SHA-256: `a01136d51a5d3856302123291e047230b947efa188f19165ae928ab7bcf1ae98`

The file is `/opt/xenoid-fleet/panel-scripts/qa_graphics.py`. Check the input hash,
retain a private backup, validate the patch without writing, then publish the
verified output atomically while preserving owner and permissions. An unknown
input must be reviewed instead of overwritten. A retained native operation must
still complete through its original executor; this change does not authorize
deleting a journal or bypassing its checks.

Historical rootfs addon archives retain their release-specific manifests and
are not rewritten by this compatibility patch.
