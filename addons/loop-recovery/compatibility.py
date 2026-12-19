"""Reviewed controller variants shared by recovery runtime and installation."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys


BASE_API = "b73cff2ab3ac6b8020a33f4e3035cba7f674bc2fd21b726c6848be321ae354db"
START_API = "93546bba1c6eb513d543de0955f25640a27560df3937343b1417988990c9cac1"
NATIVE_OWNER_API = "3ed606deb9ba95f01a1d3f470c21715fa5acafa2d61dbb322545bce010da111a"
CURRENT_WORKFLOW = "fba683a41ba79ff42ddf7750ef2e120e91719ff97d12a4e1908e1561f0986e91"
PREVIOUS_ADAPTIVE_WORKFLOW = "eec2926c9dfce102d16e82968e44b3247101fda6b1b1315ff0b4c4f7ddb20cb5"
ADAPTIVE_WORKFLOW = "b74af34aabae15ce56a9223788972b2db7258db28d0fbdae058a52e5de731c2a"
WORKFLOWS = frozenset((
    "e061ca0dd00806f88f87afa86363c2469d1f871003b98eac03eb697ffd7b3a0e",
    "77009c66d29d0c250b95a0804ec2c2063e3bad479cab8fd5050e18d26452d2aa",
    CURRENT_WORKFLOW,
    PREVIOUS_ADAPTIVE_WORKFLOW,
    ADAPTIVE_WORKFLOW,
))
READER = "e88c59ad3555aaadb28c061e2eb8d486c3ba3a4d5a108a3a4842eb5dba07354e"
START_MODULE = "a5feb661b794d0610b1d9b38730e71e22f1a1cccea621ab1a7fed773ec2a516e"
# The full controller pin covers its import names and call sites. Every extra
# immutable module it imports must also match its reviewed generated content.
TRUSTED_PANEL_APIS = {
    BASE_API: {},
    START_API: {"panel_start_readiness_" + START_MODULE + ".py": START_MODULE},
    NATIVE_OWNER_API: {"panel_start_readiness_" + START_MODULE + ".py": START_MODULE},
}


def need(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def _read(path, *, owner):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        need(stat.S_ISREG(before.st_mode) and before.st_uid == owner
             and before.st_nlink == 1 and not before.st_mode & 0o022
             and 0 < before.st_size <= 8 * 1024**2, "untrusted_source")
        raw = stream.read(before.st_size + 1)
        after = os.fstat(stream.fileno())
    fields = lambda value: (value.st_dev, value.st_ino, value.st_size,
                            value.st_mtime_ns, value.st_ctime_ns)
    need(fields(before) == fields(after) and len(raw) == before.st_size,
         "source_changed")
    return raw


def validate_panel(panel, *, owner=0):
    """Read existing files only. Unknown API or dependency content blocks repair."""
    panel = Path(panel).resolve(strict=True)
    info = panel.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == owner
         and not info.st_mode & 0o022, "untrusted_panel")
    sha = lambda raw: hashlib.sha256(raw).hexdigest()
    controller = sha(_read(panel / "device_scripts.py", owner=owner))
    need(controller in TRUSTED_PANEL_APIS, "panel_changed")
    expected = {"qa_ui_reader.py": READER, **TRUSTED_PANEL_APIS[controller]}
    actual = {}
    for name, pin in expected.items():
        actual[name] = sha(_read(panel / name, owner=owner))
        need(actual[name] == pin,
             "reader_changed" if name == "qa_ui_reader.py" else "dependency_changed")
    return {"controller": controller, "dependencies": actual}


if __name__ == "__main__":
    need(len(sys.argv) == 2, "expected_panel_directory")
    print(json.dumps(validate_panel(Path(sys.argv[1])), sort_keys=True))
