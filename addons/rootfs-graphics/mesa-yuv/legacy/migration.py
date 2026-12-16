"""Cold DS to YUV migration of three pinned Mesa libraries on a legacy DS system.

Preserve the DS, v2 and initial handoff archives and supply independently
verified Checkpoint pins to every operation, including restore.

The caller supplies the pinned Xenoid graphics_patch module, holds the instance,
SDK and QA maintenance locks, and keeps the instance stopped until verification.
Run in a private Linux mount namespace. Keep both imports and all previous
rollback directories. Use one fresh, private operation path per installation.
If interrupted, repeat install with the same original receipt digest, or call
restore on that operation. Restore itself is repeatable. A returned installation
requires a new operation for any later upgrade. Never boot an incomplete stage.

Each library is replaced atomically. The journal tracks the ordered prefix
and permits one in-flight replacement. Undo runs in reverse. Metadata generations
are exchanged at their parent directories to preserve the original file inodes
and timestamps required by prior rollback tools. No boot or data commands run.
"""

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


OLD_ID = "e632a40436a8acba256e2e5e6c3fc35ababd59487cfe3894f5352f72a6434adf"
NEW_ID = "0c11ccec3a61b932e47f111cd2ec7f7e93010a82524f9d507e577169066f88a2"
# Insertion order is the on-disk write order. Preserve it for recovery.
# Each entry pins the old byte length and digest, then the new length and digest.
LIBRARIES = {
    "vendor/lib64/egl/libEGL_mesa.so": (
        327624, "7d70f3cba467ea562308bdfa97929e4fc6077c220940a4f3d91452ddf7e9beef",
        328184, "6390727db5a8272309c6d55f1df30231ae16d50aec1b0c6b77d0302bf806da97",
    ),
    "vendor/lib64/hw/vulkan.lvp.so": (
        11860528, "dba72650e7a9b0f6e5b1ae5a1f1f0d8a2094b9a1d56624d3d325297e0456a596",
        11861480, "391e519473e14f2778e147ab3e1a1da0360c83f5663e249b24e939268a9afb97",
    ),
    "vendor/lib64/libgallium_dri.so": (
        15469216, "0691564be7dc6eba340602873fd26b2f9e3f1c51d33adf69196342d05f090941",
        15469712, "d71b5c7d7ec4dac7eafd233fe8b08a76c45b7b4c38495513a7d77d907a96325b",
    ),
}
SCHEMA = "dev.xenoid.vulkan-cold-migration/v3"
OWNER = Path("/var/lib/xenoid-fleet/input-addon-state")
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
    """Derive the reviewed 27-file candidate from its pinned DS parent."""
    doc = copy.deepcopy(old_manifest)
    need(doc.pop("id") == OLD_ID == digest(g.canonical(doc)), "old_manifest")
    need(len(doc["files"]) == 27 and [f["path"] for f in doc["files"]] == sorted(g.TARGETS),
         "scope")
    rows = {r["path"]: r for r in doc["files"]}
    for path, (old_size, old_sha, size, sha) in LIBRARIES.items():
        lib = rows[path]
        need(lib["sha256"] == old_sha and lib["bytes"] == old_size and lib["mode"] == "0644",
             "old_library")
        lib.update(sha256=sha, bytes=size)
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


from contextvars import ContextVar
from types import ModuleType
from typing import NamedTuple


class Checkpoint(NamedTuple):
    root: Path
    state: Path
    image: Path
    owner: Path
    yuv: Path
    ds: Path
    ds_hash: str
    v2: Path
    v2_hash: str
    handoff: Path
    handoff_hash: str
    receipt: str
    v2_receipt: str


def _load_ds():
    path = Path(__file__).absolute().with_name("ds.py")
    need(path.resolve(strict=True) == path and path.is_file(), "ds_location")
    raw = path.read_bytes()
    need(digest(raw) == "3574cda988452524f041f59047133bbd4b88373a13edf22926a47bca244c4163", "ds_code")
    module = ModuleType("cpu_legacy_ds")
    module.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), module.__dict__)
    return module


ds = _load_ds()
_BOUND = ContextVar("legacy_yuv_predecessors")


def _pins(c):
    return dict(ds=str(c.ds), dsHash=c.ds_hash, v2=str(c.v2), v2Hash=c.v2_hash,
                handoff=str(c.handoff), handoffHash=c.handoff_hash, v2Receipt=c.v2_receipt)


def _checkpoint(g, root, state, op):
    c = _BOUND.get()
    need((root, state, op) == (c.root, c.state, c.yuv) and ds.NEW_ID == OLD_ID,
         "unbound_checkpoint")
    ds._checkpoint(g, root, state, c.ds)
    need(all(isinstance(h, str) and re.fullmatch("[a-f0-9]{64}", h)
             for h in (c.ds_hash, c.receipt)), "pin_format")
    need(isinstance(op, Path) and op.is_absolute() and op.resolve() == op, "operation_path")
    need(all(op != p and op not in p.parents and p not in op.parents
             for p in (root, state, c.owner, c.image, c.ds, c.v2, c.handoff)), "overlap")
    g._directory(op.parent)
    g._directory(c.ds)
    raw = g._read(c.ds / JOURNAL, 262144)
    need(digest(raw) == c.ds_hash, "ds_changed")
    p = g._decode(raw)
    need(p["phase"] == "active" and p["legacy"] is True and p["operation"] == str(c.ds)
         and p["oldReceipt"] == c.v2_receipt and p["newReceipt"] == c.receipt, "ds_binding")


@contextmanager
def _bound(g, root, state, op, c):
    need(isinstance(c, Checkpoint), "missing_checkpoint")
    prior = ds.Checkpoint(c.root, c.state, c.image, c.owner, c.ds, c.v2,
                          c.v2_hash, c.handoff, c.handoff_hash, c.v2_receipt)
    token = _BOUND.set(c)
    previous = ds._BOUND.set(prior)
    try:
        _checkpoint(g, root, state, op)
        yield prior
    finally:
        ds._BOUND.reset(previous)
        _BOUND.reset(token)


def _legacy(g, state, tx, owner):
    """Revalidate the DS generation even during a split metadata exchange."""
    c = _BOUND.get()
    _checkpoint(g, c.root, state, Path(tx["operation"]))
    need(tx["legacy"] is True and tx["oldReceipt"] == c.receipt and
         tx["predecessors"] == _pins(c), "predecessor_binding")
    p, before, image = ds._journal(g, c.root, state, c.ds, c.v2_receipt)
    need(p["phase"] == "active" and p["legacy"] is True and image == c.image and
         before["schema"] == g.UPGRADE_SCHEMA and p["inputFiles"] == tx["inputFiles"] and
         p["newGraphics"] == tx["oldGraphics"] and p["newOwner"] == tx["oldOwner"] and
         p["newNodes"] == tx["oldNodes"] and p["newReceipt"] == c.receipt and
         g._sha(c.ds / "new.json") == c.receipt, "ds_chain")
    old_graphics, old_owner = c.ds / "swap-graphics", c.ds / "swap-owner"
    ds._archive(g, old_graphics, p["oldGraphics"], p["oldNodes"]["graphics"])
    ds._archive(g, old_owner, p["oldOwner"], p["oldNodes"]["owner"])
    ds._idle(g, old_graphics)
    need(g._sha(old_graphics / g.RECEIPT) == c.v2_receipt, "ds_archive_receipt")
    spec = g.manifest(c.root, state_path=old_graphics)
    published = ds.candidate(g, spec)
    current = dict(before, patchId=OLD_ID, files=published["files"],
                   selectionManifestSha256=digest(g.canonical(published)),
                   stagedSha256=p["stagedSha256"])
    need(spec["files"] == before["files"] and g._load(c.ds / "new.json") == current,
         "ds_receipt")
    # DS's own verifier checks v2, the initial handoff, the original sidecar,
    # its image and both unchanged input files, including their inode metadata.
    prior = ds._legacy(g, state, p, old_owner)
    need(set(owner.iterdir()) == {owner / LINK}, "owner_scope")
    link = _doc(g, owner / LINK)
    need(link == ds._new_link(state, c.ds, p, prior), "ds_link")
    _checkpoint(g, c.root, state, c.yuv)
    return link


def preflight(g, checkpoint):
    """Inspect an active detached DS system under the caller's maintenance locks."""
    c = checkpoint
    need(isinstance(c, Checkpoint), "missing_checkpoint")
    with _bound(g, c.root, c.state, c.yuv, c) as prior:
        need(not os.path.lexists(c.yuv), "operation_exists")
        need(os.path.lexists(c.owner), "legacy_only")
        need(ds.verify_active(g, c.root, c.state, c.ds, checkpoint=prior), "ds_inactive")
        with g._lock(c.state, write=False):
            old = g._load(c.state / g.RECEIPT)
            need(g._sha(c.state / g.RECEIPT) == c.receipt and old["patchId"] == OLD_ID
                 and old["rootfsPath"] == str(c.image), "receipt")
            _cold(g, c.image, old)
            spec = g.manifest(c.root, state_path=c.state)
            _verify(g, c.root, c.state, c.image, old, spec)
            candidate(g, spec)
            source = g._payload(c.root, spec)
            for name, (_, sha, _, _) in LIBRARIES.items():
                need(g._sha(source / name) == sha, "backup_source")
            tx = dict(operation=str(c.yuv), legacy=True, oldReceipt=c.receipt,
                      predecessors=_pins(c), inputFiles=_inputs(g, c.image),
                      oldGraphics=_tree(g, c.state), oldOwner=_tree(g, c.owner),
                      oldNodes={"graphics": _node(c.state), "owner": _node(c.owner)})
            _legacy(g, c.state, tx, c.owner)
            need(all(v[0] == c.yuv.parent.stat().st_dev for v in tx["oldNodes"].values()),
                 "filesystem")
            return True


@contextmanager
def _transaction(g, root, state, op, *, checkpoint, expected=None, create=False):
    with _bound(g, root, state, op, checkpoint):
        need(expected is None or expected == checkpoint.receipt, "unapproved_receipt")
        need(os.path.lexists(checkpoint.owner), "legacy_only")
        if os.path.lexists(op):
            g._directory(op)
            tx = _doc(g, op / JOURNAL)
            need(tx["legacy"] is True and tx["predecessors"] == _pins(checkpoint),
                 "predecessor_binding")
        with _cold_transaction(g, root, state, op, expected=checkpoint.receipt, create=create) as data:
            yield data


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
              oldGraphics=_tree(g, state), legacy=legacy, nonce=secrets.token_hex(16), prefix=0,
              oldNodes={"graphics": _node(state)})
    if legacy:
        tx.update(oldOwner=_tree(g, owner), predecessors=_pins(_BOUND.get()))
        tx["oldNodes"]["owner"] = _node(owner)
        _legacy(g, state, tx, owner)
    need(all(row[0] == op.parent.stat().st_dev for row in tx["oldNodes"].values()), "filesystem")
    # Publish a recoverable operation only after fully validating the backup.
    with tempfile.TemporaryDirectory(dir=op.parent, prefix=".vulkan-") as directory:
        tmp = Path(directory)
        g._write_bytes(tmp / "old.json", raw)
        for path, (size, sha, _, _) in LIBRARIES.items():
            backup = tmp / "before" / path
            _dirs(g, tmp, backup.parent.relative_to(tmp))
            data = g._read(source / path, size)
            need(len(data) == size and digest(data) == sha, "backup_source")
            g._write_bytes(backup, data)
            need(g._sha(backup) == sha, "backup_library")
        need(g._sha(tmp / "old.json") == expected, "backup")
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
    need(tx["legacy"] is True and os.path.lexists(OWNER / state.parent.name)
         and tx["predecessors"] == _pins(_BOUND.get()), "legacy_only")
    prefix = tx.get("prefix")
    need(type(prefix) is int and 0 <= prefix <= len(LIBRARIES), "journal_prefix")
    if tx["phase"] in ("prepared", "restored"):
        need(prefix == 0, "journal_prefix")
    if tx["phase"] in ("staging", "publishing", "active"):
        need(prefix == len(LIBRARIES), "journal_prefix")
    for path, (size, sha, _, _) in LIBRARIES.items():
        backup = op / "before" / path
        need(g._regular(backup, size).st_size == size and g._sha(backup) == sha, "backup_library")
    image = Path(old["rootfsPath"])
    need(image == _BOUND.get().image, "wrong_rootfs")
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


def _publish_file(g, mounted, tx, payload, path, expected, desired, resume):
    target = mounted / path
    need(target.resolve(strict=True) == target, "library_path")
    old = g._regular(target, 128 * 1024**2)
    need(stat.S_IMODE(old.st_mode) == 0o644, "library_mode")
    current = g._sha(target)
    need(current == expected, "unexpected_library")
    temporary = target.parent / (".xenoid-vk-" + tx["nonce"])
    if os.path.lexists(temporary):
        need(resume, "temporary_collision")
        g._regular(temporary, 128 * 1024**2)
        temporary.unlink()
        g._sync_directory(target.parent)
    if current == desired:
        return
    data = g._read(payload / path, 128 * 1024**2)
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
    """Allow only the last confirmed prefix or its next atomic replacement."""
    expected = {f["path"]: f["sha256"] for f in prior["files"]}
    actual = g._file_hashes(image, prior["files"], check_modes=True)
    step = 1 if tx["phase"] == "writing" else -1
    for count in range(len(LIBRARIES) + 1):
        if count in (tx["prefix"], tx["prefix"] + step) and actual == expected:
            need(_inputs(g, image) == tx["inputFiles"], "input_changed")
            return count
        if count < len(LIBRARIES):
            path = tuple(LIBRARIES)[count]
            expected[path] = LIBRARIES[path][3]
    raise ValueError("cpu_vulkan_interrupted_image")


def _replace_set(g, image, op, tx, payload, count, forward):
    """Commit a durable prefix after each replacement while the instance stays cold."""
    resume = tx["phase"] in ("writing", "restoring")
    phase = "writing" if forward else "restoring"
    _private()
    _phase(g, op, tx, phase, prefix=count)
    with _mounted(g, image, op) as mounted:
        indices = range(len(LIBRARIES))
        for index in indices if forward else reversed(indices):
            path = tuple(LIBRARIES)[index]
            _, old_sha, _, new_sha = LIBRARIES[path]
            expected = new_sha if index < count else old_sha
            desired = new_sha if forward else old_sha
            _publish_file(g, mounted, tx, payload, path, expected, desired, resume)
            if expected != desired:
                count += 1 if forward else -1
                _phase(g, op, tx, phase, prefix=count)
    need(count == (len(LIBRARIES) if forward else 0), "incomplete_prefix")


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
            if tx["phase"] == "writing":
                count = _interrupted(g, image, tx, prior)
            else:
                _verify(g, root, state, image, old, prior)
                need(_inputs(g, image) == tx["inputFiles"], "input_changed")
                count = 0
            payload = g._payload(root, new)
            _replace_set(g, image, op, tx, payload, count, True)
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
            count = _interrupted(g, image, tx, prior)
        else:
            count = len(LIBRARIES)
            # Validate the detached candidate even if its import is gone.
            if phase == "active":
                steps, _ = _directions(g, state, op, tx)
                need(steps and all(s[2] for s in steps), "not_active")
            _validate_image(g, image, tx, old, new)
        _replace_set(g, image, op, tx, op / "before", count, False)
        _validate_image(g, image, tx, old, prior)
        _commit(g, state, op, tx, False)
        _verify(g, root, state, image, old, prior)
        _phase(g, op, tx, "restored")
        return _result(tx, True)

