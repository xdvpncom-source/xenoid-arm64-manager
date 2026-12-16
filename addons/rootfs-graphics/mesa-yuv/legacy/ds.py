"""Stopped-instance legacy v2-to-DS migration, restricted to published CPU Vulkan.

Provide one immutable Checkpoint to preflight and all entry points. Retain the
pinned predecessor journals, v2 receipt and DS operation in the verified backup.
The caller is responsible for a cold, independently verified system backup.


The caller supplies the pinned Xenoid graphics_patch module, holds the instance,
SDK and QA maintenance locks, and keeps the instance stopped until verification.
Run in a private Linux mount namespace. Keep both imports and all previous
rollback directories. Use one fresh, private operation path per installation.
If interrupted, repeat install with the same original receipt digest, or call
restore on that operation. Restore itself is repeatable. A returned installation
requires a new operation for any later upgrade. Never boot an incomplete stage.

Only the library is exchanged inside the root filesystem. Metadata generations
are exchanged at their parent directories to preserve the original file inodes
and timestamps required by prior rollback tools. No boot or data commands run.
"""

from typing import NamedTuple
from types import ModuleType
from contextvars import ContextVar
from contextlib import contextmanager, ExitStack
import copy
import ctypes
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile


OLD_ID = "931d437ff622ccc7bf3a44bc2d1f4c7023202f4dd2c426583e2e5d4b07b2608d"
NEW_ID = "e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf"
LIB = "vendor/lib64/hw/vulkan.lvp.so"
OLD_SHA = "ea7915f5acc2feb7e9f3d2f01b0b13ece93fdb40cf234b2f4d14c34d7e83afe5"
NEW_SHA = "dba72650e7a9b0f6e5b1ae5a1f1f0d8a2094b9a1d56624d3d325297e0456a596"
NEW_SIZE = 11860528
SCHEMA = "dev.xenoid.vulkan-cold-migration/v2"
OWNER = Path("/var/lib/xenoid-fleet/input-addon-state")
BASE_ID = "a9d7f42ae65e747e87ce3d9f52482891e9c2c8d69f37340b808db8c687f24dfa"
ACTIVE = "input-addon-initial-operation-v1"
OLD_INPUT = "99972c169288cdf3f05e198b24d6606616b4cce765bec8e11b34331f6fdebd8b"
class Checkpoint(NamedTuple):
    root: Path
    state: Path
    image: Path
    owner: Path
    ds: Path
    v2: Path
    v2_hash: str
    handoff: Path
    handoff_hash: str
    receipt: str


_BOUND = ContextVar("legacy_ds_predecessors")
LEGACY_LINK = "dev.xenoid.cpu-graphics-input-handoff/v1"
LINK = "ownership-v2.json"
JOURNAL = "transaction.json"
PHASES = ("prepared", "writing", "staging", "publishing", "active", "restoring", "restored")


def need(condition, reason):
    if not condition:
        raise ValueError("cpu_vulkan_" + reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def candidate(g, old_manifest):
    """Derive exactly the published 27-file manifest from its pinned parent."""
    doc = copy.deepcopy(old_manifest)
    need(doc.pop("id") == OLD_ID == digest(g.canonical(doc)), "old_manifest")
    need(len(doc["files"]) == 27 and [f["path"] for f in doc["files"]] == sorted(g.TARGETS),
         "scope")
    lib, = [f for f in doc["files"] if f["path"] == LIB]
    need(lib["sha256"] == OLD_SHA and lib["mode"] == "0644", "old_library")
    lib.update(sha256=NEW_SHA, bytes=NEW_SIZE)
    g._validate_files(doc["files"])
    need(digest(g.canonical(doc)) == NEW_ID, "candidate_manifest")
    return dict(doc, id=NEW_ID)


def _node(path):
    item = path.lstat()
    return [item.st_dev, item.st_ino]


def _files(g, directory):
    g._directory(directory)
    for path in sorted(directory.rglob("*")):
        if stat.S_ISDIR(path.lstat().st_mode):
            g._directory(path)
        else:
            yield path, g._regular(path, 4 * 1024**2)


def _tree(g, directory):
    # Same file stamp format as the original input handoff. Renaming a parent
    # changes its own ctime but must not change any file below it.
    rows = []
    for path, s in _files(g, directory):
        stamp = [s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid, s.st_nlink,
                 s.st_size, s.st_mtime_ns, s.st_ctime_ns]
        rows.append([path.relative_to(directory).as_posix(), stamp, g._sha(path)])
    return digest(g.canonical(rows))


def _doc(g, path):
    return g._decode(g._read(path, 262144))


def _idle(g, state):
    g._directory(state)
    g._regular(state / "graphics-patch.lock")
    need(g._disabled(state) is None and not os.path.lexists(state / g.JOURNAL), "pending")
    need(not any(os.path.lexists(g._upgrade_marker(state, key)) for key in (OLD_ID, NEW_ID)),
         "rollback_marker")


def _cold(g, image, old):
    need(image.is_absolute() and image.resolve(strict=True) == image, "image_path")
    g._not_attached(image)
    need(g._identity(g._regular(image)) == old["appliedIdentity"]
         and g._uuid(image) == old["rootfsUuid"], "rootfs_changed")


def _verify(g, root, state, image, receipt, spec):
    _idle(g, state)
    g._not_attached(image)
    base, uuid = receipt["baseImageId"], receipt["rootfsUuid"]
    need(g._load(state / g.RECEIPT) == receipt, "receipt_changed")
    need(g._request(root, image, base, uuid, state_path=state) == spec, "selection_changed")
    g._receipt_matches(receipt, image, base, uuid, spec["id"])
    need(receipt["files"] == spec["files"], "rows")
    result = g._verified(image, receipt, spec["files"])
    need(result.get("ok") is True and result["paths"] == 27, "verify")


def _inputs(g, image):
    # The legacy owner binds both hashes and ext4 inode metadata for touch.
    rows = [{"path": g.INPUT_TARGET, "mode": "0755"},
            {"path": g.MULTITOUCH_TARGET, "mode": "0644"}]
    hashes = g._file_hashes(image, rows, check_modes=True)
    records = {}
    patterns = {"inode": r"Inode:\s*(\d+)", "mode": r"Mode:\s*([0-7]+)",
                "uid": r"User:\s*(\d+)", "gid": r"Group:\s*(\d+)",
                "links": r"Links:\s*(\d+)", "bytes": r"\bSize:\s*(\d+)"}
    for path, sha in hashes.items():
        raw = g._run(["debugfs", "-R", "stat /" + path, str(image)]).decode()
        values = {k: re.search(pattern, raw) for k, pattern in patterns.items()}
        need(sha and "Type: regular" in raw and all(values.values()), "input_metadata")
        records[path] = {k: int(v[1], 8 if k == "mode" else 10) for k, v in values.items()}
        records[path]["sha256"] = sha
    need(len(records) == 2, "input_missing")
    return records


def _load_previous():
    path = Path(__file__).absolute().with_name("previous.py")
    need(path.resolve(strict=True) == path and path.is_file(), "v2_location")
    raw = path.read_bytes()
    need(digest(raw) == "3b13e3510f53fe6b9356e7fe95f210c680a2ce6a1031885487061dfbc4ac7967", "v2_code")
    module = ModuleType("cpu_v2")
    exec(compile(raw, str(path), "exec"), module.__dict__)
    return module


v2 = _load_previous()


def _checkpoint(g, root, state, op):
    c = _BOUND.get()
    need(isinstance(c, Checkpoint) and (root, state, op) == (c.root, c.state, c.ds)
         and OWNER / state.parent.name == c.owner, "unbound_checkpoint")
    need(all(isinstance(h, str) and re.fullmatch("[a-f0-9]{64}", h)
             for h in (c.v2_hash, c.handoff_hash, c.receipt)), "pin_format")
    need(root.is_absolute() and root.resolve(strict=True) == root and
         state.name == "graphics-patch", "project_or_state")
    paths = (c.owner, state, c.ds, c.v2, c.handoff, c.image)
    need(all(isinstance(p, Path) for p in paths), "path_type")
    need(all(p.is_absolute() and p.resolve() == p for p in paths), "path_binding")
    need(all(a != b and a not in b.parents and b not in a.parents
             for n, a in enumerate(paths) for b in paths[n+1:]), "overlap")
    need(c.ds != root and c.ds not in root.parents and root not in c.ds.parents,
         "project_overlap")
    g._directory(c.ds.parent)
    for d, pin in ((c.v2, c.v2_hash), (c.handoff, c.handoff_hash)):
        g._directory(d)
        need(digest(g._read(d / JOURNAL, 262144)) == pin, "predecessor_changed")
    need(_doc(g, c.v2 / JOURNAL)["phase"] == "active"
         and _doc(g, c.handoff / JOURNAL)["phase"] == "active", "predecessor_inactive")


def _archive(g, path, tree, node):
    need(path.resolve(strict=True) == path and _node(path) == node
         and _tree(g, path) == tree, "archive_changed")


def _ref(g, archived, original):
    s = g._regular(archived)
    return dict(path=str(original), sha256=g._sha(archived), bytes=s.st_size,
                full9=[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,
                       s.st_size,s.st_mtime_ns,s.st_ctime_ns])


def _external(g, state, h, first):
    c = _BOUND.get()
    image, graphics, owner = (c.handoff / k for k in ("swap.img","swap-graphics","swap-owner"))
    _archive(g, graphics, h["oldGraphics"], h["nodes"]["graphics"][0])
    _archive(g, owner, h["oldOwner"], h["nodes"]["input"][0])
    need(image.resolve(strict=True) == image and _node(image) == h["nodes"]["image"][0]
         and _node(c.image) == h["nodes"]["image"][1], "prior_image")
    need(image != c.image and _node(c.image) != _node(image), "same_image")
    g._not_attached(image)
    need(g._sha(image) == h["oldImage"] == first["originalSha256"]
         and first["backupPath"] == first["stagePath"] == str(image), "prior_backup")
    old = g._load(c.handoff / "old.json")
    need(old["rootfsPath"] == str(c.image), "archive_rootfs")
    g._receipt_matches(old, c.image, first["baseImageId"], first["rootfsUuid"], BASE_ID)
    need(old["schema"] == g.STATE_SCHEMA and len(old["files"]) == 25
         and old["appliedIdentity"] == first["originalIdentity"]
         and g.manifest(c.root, state_path=graphics)["files"] == old["files"]
         and g._verified(image, old, old["files"])["ok"]
         and _inputs(g, image) == h["inputFiles"], "prior_image_validation")
    need(g._sha(graphics / g.RECEIPT) == g._sha(c.handoff / "old.json")
         == h["oldReceipt"] == first["previousReceiptSha256"]
         and first["previousPatchId"] == BASE_ID, "prior_receipt")
    active = owner / ACTIVE
    binding = owner / (ACTIVE + ".owner.json")
    original = c.owner / ACTIVE
    need(set(owner.iterdir()) == {active, binding}, "sidecar_scope")
    link = _doc(g, binding)
    need(link["schema"] == "dev.xenoid.input-addon-maintenance-owner-link/v1"
         and link["action"] == "ensure" and link["componentOperation"] == str(original)
         and link["binding"]["instanceId"] == state.parent.name
         and link["binding"]["imageId"] == old["baseImageId"], "sidecar_link")
    rec = _doc(g, active / "receipt.json")
    need(rec["schema"] == "dev.xenoid.input-addon-sidecar/v1"
         and rec["phase"] == "applied" and rec["ok"] is True
         and rec["operation"] == str(original) and rec["rootfsPath"] == str(c.image)
         and rec["baseImageId"] == old["baseImageId"] and rec["rootfsUuid"] == old["rootfsUuid"]
         and all(not os.path.lexists(active / p) for p in ("undo-intent.json","undone.json"))
         and rec["graphicsReceiptRef"] == _ref(g, graphics / g.RECEIPT, state / g.RECEIPT)
         and g._sha(active / "graphics-receipt.before") == h["oldReceipt"]
         and rec["oldServerBackupRef"] == _ref(g, active / "server.before", original / "server.before")
         and rec["oldServerBackupRef"]["sha256"] == OLD_INPUT
         and rec["oldServerMetadata"] == _doc(g, active / "server-metadata.before.json")
         and set(rec["newFiles"]) == set(h["inputFiles"])
         and all(all(rec["newFiles"][p][k] == v for k,v in row.items())
                 for p,row in h["inputFiles"].items()), "sidecar_binding")


def _legacy(g, state, tx, owner):
    c = _BOUND.get()
    _checkpoint(g, c.root, state, Path(tx["operation"]))
    need(tx["legacy"] is True and tx["oldReceipt"] == c.receipt and OLD_ID == v2.NEW_ID,
         "v2_only")
    need(set(owner.iterdir()) == {owner / LINK}, "owner_scope")
    link = _doc(g, owner / LINK)
    p, first, image = v2._journal(g, c.root, state, c.v2)
    need(image == c.image and first["schema"] == g.UPGRADE_SCHEMA and p["legacy"] is True
         and p["phase"] == "active" and p["inputFiles"] == tx["inputFiles"]
         and p["newOwner"] == tx["oldOwner"] and p["newGraphics"] == tx["oldGraphics"]
         and p["newNodes"] == tx["oldNodes"] and p["newReceipt"] == c.receipt
         and g._sha(c.v2 / "new.json") == c.receipt, "v2_chain")
    oldg, oldo = c.v2 / "swap-graphics", c.v2 / "swap-owner"
    _archive(g, oldg, p["oldGraphics"], p["oldNodes"]["graphics"])
    _archive(g, oldo, p["oldOwner"], p["oldNodes"]["owner"])
    v2._idle(g, oldg)
    need(g._sha(c.v2 / "old.json") == p["oldReceipt"] and
         first["rootfsPath"] == str(c.image), "chain_rootfs")
    need(g._sha(oldg / g.RECEIPT) == p["oldReceipt"] == g._sha(c.handoff / "new.json"),
         "first_receipt")
    parent = _doc(g, oldo / LINK)
    need(parent["transaction"] == str(c.handoff / JOURNAL)
         and link == v2._new_link(state,c.v2,p,parent), "v2_link")
    v2._legacy(g, state, p, oldo)
    h = _doc(g, c.handoff / JOURNAL)
    need(h["oldId"] == BASE_ID and parent["previousOwner"] == "external"
         and parent["priorOwnerArchive"] == str(c.handoff / "swap-owner")
         and parent["priorGraphicsArchive"] == str(c.handoff / "swap-graphics")
         and parent["priorRootfs"] == str(c.handoff / "swap.img")
         and parent["priorOwnerHash"] == h["oldOwner"] and parent["priorGraphicsHash"] == h["oldGraphics"]
         and parent["previousReceipt"] == h["oldReceipt"]
         and h["nodes"]["graphics"][1] == p["oldNodes"]["graphics"]
         and h["nodes"]["input"][1] == p["oldNodes"]["owner"], "handoff_chain")
    prev = g.manifest(c.root, state_path=oldg)
    expected = v2.candidate(g, prev)
    current = g._load(c.v2 / "new.json")
    need(prev["files"] == first["files"] and current == dict(first, patchId=OLD_ID,
         files=expected["files"], selectionManifestSha256=digest(g.canonical(expected)),
         stagedSha256=p["stagedSha256"]), "v2_receipt")
    need(set(tx["inputFiles"]) == {g.INPUT_TARGET,g.MULTITOUCH_TARGET}, "touch_scope")
    rows = {r["path"]:r for r in expected["files"]}
    for path, data in tx["inputFiles"].items():
        row = rows[path]
        need(data == dict(sha256=row["sha256"], bytes=row["bytes"], mode=int(row["mode"],8),
                          inode=data["inode"], uid=0,gid=0,links=1) and data["inode"] > 0, "touch")
    need(_inputs(g, image) == p["inputFiles"], "input_changed")
    _external(g, state, h, first)
    _checkpoint(g, c.root, state, Path(tx["operation"]))
    return link


def _new_link(state, op, tx, prior):
    return dict(schema=SCHEMA, owner="graphics", previousOwner="graphics",
                instanceId=state.parent.name, previousTransaction=prior["transaction"],
                priorOwnerArchive=str(op / "swap-owner"), priorOwnerHash=tx["oldOwner"],
                priorGraphicsArchive=str(op / "swap-graphics"), priorGraphicsHash=tx["oldGraphics"],
                transaction=str(op / JOURNAL), previousReceipt=tx["oldReceipt"],
                currentReceipt=tx["newReceipt"], patchId=NEW_ID, previousPatchId=OLD_ID,
                touchFiles=tx["inputFiles"], rollback="dedicated-only")


def _dirs(g, parent, relative):
    current = parent
    for part in relative.parts:
        current /= part
        g._directory(current, create=True)
        g._sync_directory(current.parent)


def _phase(g, op, tx, phase, **fields):
    updated = dict(tx, phase=phase, **fields)
    g._write(op / JOURNAL, updated)
    need(_doc(g, op / JOURNAL) == updated, "journal_write")
    tx.update(updated)


def _prepare(g, root, state, op, expected):
    old = g._load(state / g.RECEIPT)
    raw = g._read(state / g.RECEIPT, 65536)
    need(digest(raw) == expected and old["patchId"] == OLD_ID, "receipt")
    image = Path(old["rootfsPath"])
    need(image == _BOUND.get().image, "wrong_rootfs")
    _cold(g, image, old)
    prior = g.manifest(root, state_path=state)
    new = candidate(g, prior)
    _verify(g, root, state, image, old, prior)
    source = g._payload(root, prior)
    g._payload(root, new)
    if old["schema"] == g.STATE_SCHEMA:
        need(g._versioned_manifest(root, NEW_ID, digest(g.canonical(new))) == new, "new_version")
    owner = OWNER / state.parent.name
    legacy = os.path.lexists(owner)
    need(legacy, "legacy_only")
    tx = dict(schema=SCHEMA, oldId=OLD_ID, newId=NEW_ID, state=str(state), operation=str(op),
              root=str(root), oldReceipt=expected, inputFiles=_inputs(g, image),
              oldGraphics=_tree(g, state), legacy=legacy, nonce=secrets.token_hex(16),
              oldNodes={"graphics": _node(state)})
    if legacy:
        tx.update(oldOwner=_tree(g, owner))
        tx["oldNodes"]["owner"] = _node(owner)
        _legacy(g, state, tx, owner)
    need(all(row[0] == op.parent.stat().st_dev for row in tx["oldNodes"].values()), "filesystem")
    # Publish a recoverable operation only after fully validating the backup.
    with tempfile.TemporaryDirectory(dir=op.parent, prefix=".vulkan-") as directory:
        tmp = Path(directory)
        g._write_bytes(tmp / "old.json", raw)
        backup = tmp / "before" / LIB
        _dirs(g, tmp, backup.parent.relative_to(tmp))
        data = g._read(source / LIB, 128 * 1024**2)
        need(digest(data) == OLD_SHA, "backup_source")
        g._write_bytes(backup, data)
        need(g._sha(backup) == OLD_SHA and g._sha(tmp / "old.json") == expected, "backup")
        _phase(g, tmp, tx, "prepared")
        need(not os.path.lexists(op), "operation_exists")
        os.rename(tmp, op)
        g._sync_directory(op.parent)


def _journal(g, root, state, op, expected=None):
    g._directory(op)
    tx = _doc(g, op / JOURNAL)
    need(tx["schema"] == SCHEMA and tx["state"] == str(state) and tx["operation"] == str(op)
         and tx["root"] == str(root) and tx["oldId"] == OLD_ID and tx["newId"] == NEW_ID
         and tx["phase"] in PHASES and type(tx["legacy"]) is bool
         and re.fullmatch("[0-9a-f]{32}", tx["nonce"]), "journal_invalid")
    old = g._load(op / "old.json")
    need(g._sha(op / "old.json") == tx["oldReceipt"] and old["patchId"] == OLD_ID
         and (expected is None or tx["oldReceipt"] == expected), "backup_receipt")
    need(g._sha(op / "before" / LIB) == OLD_SHA, "backup_library")
    image = Path(old["rootfsPath"])
    need(image == _BOUND.get().image, "wrong_rootfs")
    need(tx["oldReceipt"] == _BOUND.get().receipt and tx["legacy"] is True,
         "operation_binding")
    if tx["phase"] in ("writing", "restoring"):
        _private()
        g._recover_mount(image, op)
    _cold(g, image, old)
    return tx, old, image


def _private():
    need(Path("/proc/self/ns/mnt").stat().st_ino != Path("/proc/1/ns/mnt").stat().st_ino,
         "private_mount_required")
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        need(not any(x.startswith("shared:") for x in fields[6:fields.index("-")]),
             "shared_mount")


@contextmanager
def _mounted(g, image, op):
    _private()
    g._not_attached(image)
    mount = op / "graphics-stage-mount"
    g._directory(mount, create=True)
    need(not any(mount.iterdir()), "mount_not_empty")
    try:
        g._run(["mount", "-t", "ext4", "-o", "loop,nosuid,nodev,noexec", str(image), str(mount)])
        try:
            yield mount
            g._run(["sync", "-f", str(mount)])
        finally:
            g._run(["umount", str(mount)], timeout=120)
    finally:
        if not os.path.ismount(mount):
            mount.rmdir()
    with image.open("rb") as stream:
        os.fsync(stream.fileno())
    g._not_attached(image)


def _attrs(path):
    return {k: os.getxattr(path, k, follow_symlinks=False)
            for k in os.listxattr(path, follow_symlinks=False)}


def _publish_file(g, mounted, tx, payload, desired, resume):
    target = mounted / LIB
    need(target.resolve(strict=True) == target, "library_path")
    old = g._regular(target, 128 * 1024**2)
    need(stat.S_IMODE(old.st_mode) == 0o644, "library_mode")
    current = g._sha(target)
    need(current in (OLD_SHA, NEW_SHA), "unexpected_library")
    temporary = target.parent / (".xenoid-vk-" + tx["nonce"])
    if os.path.lexists(temporary):
        need(resume, "temporary_collision")
        g._regular(temporary, 128 * 1024**2)
        temporary.unlink()
        g._sync_directory(target.parent)
    if current == desired:
        return
    data = g._read(payload / LIB, 128 * 1024**2)
    need(digest(data) == desired, "source_changed")
    attrs = _attrs(target)
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fchown(stream.fileno(), old.st_uid, old.st_gid)
        os.fchmod(stream.fileno(), 0o644)
        for key, value in attrs.items():
            os.setxattr(stream.fileno(), key, value)
        os.fsync(stream.fileno())
    need(g._sha(temporary) == desired and _attrs(temporary) == attrs, "library_stage")
    need(_node(target) == [old.st_dev, old.st_ino] and g._sha(target) == current, "target_changed")
    os.replace(temporary, target)
    g._sync_directory(target.parent)
    need(g._sha(target) == desired and _attrs(target) == attrs, "library_publish")


def _validate_image(g, image, tx, old, spec):
    _cold(g, image, old)
    expected = dict(old, patchId=spec["id"], files=spec["files"])
    need(g._verified(image, expected, spec["files"])["ok"], "cold_verify")
    need(_inputs(g, image) == tx["inputFiles"], "input_changed")


def _interrupted(g, image, tx, prior):
    """Only our library may be on either side of the atomic replacement."""
    expected = {f["path"]: f["sha256"] for f in prior["files"]}
    actual = g._file_hashes(image, prior["files"], check_modes=True)
    need(actual == expected or actual == {**expected, LIB: NEW_SHA}, "interrupted_image")
    need(_inputs(g, image) == tx["inputFiles"], "input_changed")


def _contents(g, directory):
    return {f.relative_to(directory): g._read(f, 4 * 1024**2) for f, _ in _files(g, directory)}


def _publish_dir(g, path, files):
    if not os.path.lexists(path):
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".metadata-") as directory:
            tmp = Path(directory)
            for name, data in files.items():
                _dirs(g, tmp, name.parent)
                g._write_bytes(tmp / name, data)
            need(_contents(g, tmp) == files, "metadata_stage")
            os.rename(tmp, path)
            g._sync_directory(path.parent)
    need(_contents(g, path) == files, "metadata_changed")


def _stage(g, root, state, op, tx, old, image, new):
    need(g._sha(image) == tx["stagedSha256"], "stage_changed")
    files = _contents(g, state)
    selection = g.canonical(new)
    if old["schema"] == g.UPGRADE_SCHEMA:
        path = g._selection_path(state, NEW_ID).relative_to(state)
        need(path not in files or files[path] == selection, "selection_collision")
        files[path] = selection
        field = "selectionManifestSha256"
    else:
        need(old["schema"] == g.STATE_SCHEMA and "versionedManifestSha256" in old, "schema")
        field = "versionedManifestSha256"
    rec = dict(old, patchId=NEW_ID, files=new["files"], stagedSha256=tx["stagedSha256"])
    rec[field] = digest(selection)
    raw = g.canonical(rec)
    tx["newReceipt"] = digest(raw)
    if not os.path.lexists(op / "new.json"):
        g._write_bytes(op / "new.json", raw)
    need(g._read(op / "new.json", 65536) == raw, "new_record")
    files[Path(g.RECEIPT)] = raw
    gs = op / "swap-graphics"
    _publish_dir(g, gs, files)
    _verify(g, root, gs, image, rec, new)
    tx.update(newGraphics=_tree(g, gs), newNodes={"graphics": _node(gs)})
    if tx["legacy"]:
        owner = OWNER / state.parent.name
        prior = _legacy(g, state, tx, owner)
        staged = op / "swap-owner"
        _publish_dir(g, staged, {Path(LINK): g.canonical(_new_link(state, op, tx, prior))})
        tx["newNodes"]["owner"] = _node(staged)
        tx["newOwner"] = _tree(g, staged)
    _phase(g, op, tx, "publishing")


def _exchange(g, live, saved):
    # Refuse filesystems without a single atomic directory exchange.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(live), -100, os.fsencode(saved), 2):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    g._sync_directory(live.parent)
    g._sync_directory(saved.parent)


def _directions(g, state, op, tx):
    """Validate both generations, independently of the last recorded phase."""
    owner = OWNER / state.parent.name
    need(os.path.lexists(owner) == tx["legacy"], "owner_changed")
    dirs = {"graphics": state}
    if tx["legacy"]:
        dirs["owner"] = owner
    steps, prior, following = [], {}, {}
    for key, live in dirs.items():
        saved = op / ("swap-" + key)
        old_id = tx["oldNodes"][key]
        if "newNodes" not in tx:
            need(_node(live) == old_id, "source_moved")
            prior[key] = live
        else:
            ids = [old_id, tx["newNodes"][key]]
            actual = [_node(live), _node(saved)]
            need(ids[0] != ids[1] and actual in (ids, ids[::-1]), "unexpected_generation")
            applied = actual != ids
            steps.append((live, saved, applied))
            prior[key], following[key] = (saved, live) if applied else (live, saved)
            need(_tree(g, following[key]) == tx["new" + key.title()], "new_generation_changed")
        need(_tree(g, prior[key]) == tx["old" + key.title()], "old_generation_changed")
    _idle(g, prior["graphics"])
    need(g._sha(prior["graphics"] / g.RECEIPT) == tx["oldReceipt"], "old_record_changed")
    if tx["legacy"]:
        link = _legacy(g, state, tx, prior["owner"])
        if following:
            need(_doc(g, following["owner"] / LINK) == _new_link(state, op, tx, link),
                 "new_owner_changed")
    if following:
        _idle(g, following["graphics"])
        need(g._sha(following["graphics"] / g.RECEIPT) == g._sha(op / "new.json")
             == tx["newReceipt"], "new_record_changed")
    return steps, prior["graphics"]


def _commit(g, state, op, tx, forward):
    steps, _ = _directions(g, state, op, tx)
    need(steps or not forward, "not_staged")
    for live, saved, applied in steps if forward else reversed(steps):
        if applied != forward:
            _exchange(g, live, saved)
    steps, _ = _directions(g, state, op, tx)
    need(all(applied == forward for _, _, applied in steps), "incomplete_exchange")


def _check_active(g, root, state, op, tx, image, new):
    steps, _ = _directions(g, state, op, tx)
    need(steps and all(s[2] for s in steps), "not_active")
    _verify(g, root, state, image, g._load(op / "new.json"), new)
    need(_inputs(g, image) == tx["inputFiles"], "input_changed")


def _result(tx, changed):
    return dict(ok=True, changed=changed, paths=27, legacy=tx["legacy"], phase=tx["phase"],
                originalInodePreserved=True)


@contextmanager
def _transaction(g, root, state, op, *, checkpoint, expected=None, create=False):
    """Bind immutable pins for one invocation, including all resume paths."""
    token = _BOUND.set(checkpoint)
    try:
        _checkpoint(g, root, state, op)
        if expected is not None:
            need(expected == checkpoint.receipt, "unapproved_receipt")
        if os.path.lexists(op):
            g._directory(op)
            need(_doc(g, op / JOURNAL)["legacy"] is True, "legacy_only")
        with _cold_transaction(g, root, state, op, expected=expected, create=create) as data:
            yield data
    finally:
        _BOUND.reset(token)


@contextmanager
def _cold_transaction(g, root, state, op, *, expected=None, create=False):
    for path in (root, state, op):
        need(path.is_absolute() and path.resolve() == path, "path")
    owner = OWNER / state.parent.name
    need(state.name == "graphics-patch" and all(
        op != item and op not in item.parents and item not in op.parents
        for item in (state, owner)), "operation_path")
    g._directory(op.parent)
    _idle(g, state)
    with ExitStack() as locks:
        locks.enter_context(g._lock(state, write=True))
        _idle(g, state)
        if create and not os.path.lexists(op):
            _prepare(g, root, state, op, expected)
        tx, old, image = _journal(g, root, state, op, expected)
        if "newNodes" in tx:
            _idle(g, op / "swap-graphics")
            locks.enter_context(g._lock(op / "swap-graphics", write=True))
        _, old_state = _directions(g, state, op, tx)
        prior = g.manifest(root, state_path=old_state)
        new = candidate(g, prior)
        need(old["files"] == prior["files"], "prior_files")
        yield tx, old, image, prior, new, locks


def preflight(g, checkpoint):
    """Read-only check of the complete legacy ownership chain while detached.

    Caller holds all external maintenance locks. No journal/directory is created.
    """
    need(isinstance(checkpoint, Checkpoint), "missing_checkpoint")
    c = checkpoint
    token = _BOUND.set(c)
    try:
        _checkpoint(g, c.root, c.state, c.ds)
        need(not os.path.lexists(c.ds), "operation_exists")
        need(os.path.lexists(c.owner), "legacy_only")
        need(g._sha(c.state / g.RECEIPT) == c.receipt, "receipt")
        _idle(g, c.state)
        with g._lock(c.state, write=False):
            old = g._load(c.state / g.RECEIPT)
            need(old["rootfsPath"] == str(c.image) and old["patchId"] == OLD_ID, "wrong_rootfs")
            _cold(g, c.image, old)
            spec = g.manifest(c.root, state_path=c.state)
            _verify(g, c.root, c.state, c.image, old, spec)
            candidate(g, spec)
            source = g._payload(c.root, spec)
            need(g._sha(source / LIB) == OLD_SHA, "backup_source")
            tx = dict(operation=str(c.ds), legacy=True, oldReceipt=c.receipt,
                      inputFiles=_inputs(g,c.image), oldGraphics=_tree(g,c.state),
                      oldOwner=_tree(g,c.owner),
                      oldNodes={"graphics":_node(c.state),"owner":_node(c.owner)})
            _legacy(g,c.state,tx,c.owner)
            need(all(v[0] == c.ds.parent.stat().st_dev for v in tx["oldNodes"].values()),
                 "filesystem")
        need(v2.verify_active(g, c.root, c.state, c.v2), "invalid_v2")
        _checkpoint(g, c.root, c.state, c.ds)
        return True
    finally:
        _BOUND.reset(token)


def install(g, root, state, op, expected_hash, *, checkpoint):
    """Install or resume the same generation. Never repurpose a completed rollback."""
    root, state, op = map(Path, (root, state, op))
    need(isinstance(expected_hash, str) and re.fullmatch("[a-f0-9]{64}", expected_hash),
         "expected_receipt")
    with _transaction(g, root, state, op, checkpoint=checkpoint, expected=expected_hash, create=True) as data:
        tx, old, image, prior, new, locks = data
        need(tx["phase"] not in ("restoring", "restored"), "operation_retired")
        if tx["phase"] == "active":
            _check_active(g, root, state, op, tx, image, new)
            return _result(tx, False)
        if tx["phase"] in ("prepared", "writing"):
            resume = tx["phase"] == "writing"
            if resume:
                _interrupted(g, image, tx, prior)
            else:
                _verify(g, root, state, image, old, prior)
                need(_inputs(g, image) == tx["inputFiles"], "input_changed")
            payload = g._payload(root, new)
            _private()
            _phase(g, op, tx, "writing")
            with _mounted(g, image, op) as mounted:
                _publish_file(g, mounted, tx, payload, NEW_SHA, resume)
            _validate_image(g, image, tx, old, new)
            _phase(g, op, tx, "staging", stagedSha256=g._sha(image))
        if tx["phase"] == "staging":
            _validate_image(g, image, tx, old, new)
            _stage(g, root, state, op, tx, old, image, new)
            locks.enter_context(g._lock(op / "swap-graphics", write=True))
        need(tx["phase"] == "publishing", "unexpected_phase")
        _validate_image(g, image, tx, old, new)
        _commit(g, state, op, tx, True)
        _check_active(g, root, state, op, tx, image, new)
        _phase(g, op, tx, "active")
        return _result(tx, True)


def verify_active(g, root, state, op, *, checkpoint):
    """Cold verification of the currently installed operation and its undo files."""
    root, state, op = map(Path, (root, state, op))
    with _transaction(g, root, state, op, checkpoint=checkpoint) as data:
        tx, _, image, _, new, _ = data
        need(tx["phase"] == "active", "inactive")
        _check_active(g, root, state, op, tx, image, new)
        return True


def restore(g, root, state, op, *, checkpoint):
    """Undo an active or interrupted install. Never require the candidate import."""
    root, state, op = map(Path, (root, state, op))
    with _transaction(g, root, state, op, checkpoint=checkpoint) as data:
        tx, old, image, prior, new, _ = data
        phase = tx["phase"]
        if phase in ("prepared", "restored"):
            _verify(g, root, state, image, old, prior)
            need(_inputs(g, image) == tx["inputFiles"], "input_changed")
            if phase == "prepared":
                _phase(g, op, tx, "restored")
            return _result(tx, False)
        if phase in ("writing", "restoring"):
            _interrupted(g, image, tx, prior)
        else:
            # The journal pins both metadata generations. Validate the running
            # version against its published digest even if its import is gone.
            if phase == "active":
                steps, _ = _directions(g, state, op, tx)
                need(steps and all(s[2] for s in steps), "not_active")
            _validate_image(g, image, tx, old, new)
        _private()
        _phase(g, op, tx, "restoring")
        with _mounted(g, image, op) as mounted:
            _publish_file(g, mounted, tx, op / "before", OLD_SHA, phase in ("writing", "restoring"))
        _validate_image(g, image, tx, old, prior)
        _commit(g, state, op, tx, False)
        _verify(g, root, state, image, old, prior)
        _phase(g, op, tx, "restored")
        return _result(tx, True)

