# UI preference backup diagnostics

The v1 backup path follows the instance. Its contents also identify the
container present at capture time. Replacing a container can leave an intact
pair with the same instance and resource tag but a different container ID.
A checksum alone cannot establish provenance. In particular the UI checksum
covers the snapshot only. The optional region checksum covers both the
country and its binding.

## Inspect a host

On Linux with Python 3.9+ and IANA zone data, supply a trusted local inventory
as a JSON object keyed by decimal slot number. Each entry must contain the
current `instance_id`, `resource_tag` and `container_id`. Verify inventory
against the host independently. Never derive it from a backup being tested.
The program expects the owner of the private state directory to run it.

```sh
python3 -IB audit.py < inventory.json
```

The report only contains slot numbers, classification and archive status.
The process returns 0 if all entries are current and a nonzero status on
mismatches or input errors. A successful archive leaves the mismatch visible.

| Status | Meaning |
| --- | --- |
| `current` | All supplied records match the inventory and their v1 checksums |
| `previous_container` | Only the container field differs. The name describes a possible history, not proof of succession |
| `different_device` | Instance or resource tag differs |
| `pair_conflict` | The UI and region records disagree on their binding |
| `invalid_document` | Unsupported or malformed input, including duplicate keys |
| `checksum_failed` | A stored checksum differs from the computed value |
| `unavailable_or_changed` | A file was missing, unsafe, changing, or could not be read or archived |

The default is read-only. Adding `--preserve` archives only records classified
as `previous_container`. It copies the original bytes into a single
content-addressed envelope in
`/var/lib/xenoid-fleet/ui-preferences-history-v1/` (directory 0700, file
0400). The envelope uses base64 and **contains private data**. Protect it
like the source. It is local to the same disk and provides no off-host
disaster recovery. Repeat runs verify a matching existing archive without
replacing it. Keep the original operational files intact.

## Script list in the v54 panel

`panel_view.py` generates a display-only replacement for the stock
`static/device-scripts.js` asset. It checks the input, snippet and result
against fixed SHA-256 digests. Generate in a separate staging directory,
keeping the original asset for rollback. Never redirect output to the input.

```sh
python3 -IB panel_view.py < device-scripts.stock.js > device-scripts.staged.js
node --check device-scripts.staged.js
```

The script list shows a Persian explanation for the generic backup warning
or display geometry warning. It preserves any existing server detail. Only
waiting rows with a matching device, script, version, run and iteration can
receive a hint. It consults the latest matching event in the loaded log,
up to 500 records on the first unfiltered page. A filter or a busy log can
exclude a device's event. Unknown or absent warnings produce no hint.

The panel has no access to the private archives. Its generic warning cannot
distinguish a previous container from actual corruption. The local inspector
provides that distinction. Neither component changes validation, releases
pending work, writes Android settings or starts a script. Both are separate
from the pinned v54 worker payload.
