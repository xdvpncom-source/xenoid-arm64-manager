"""Read-only admission check for an already loaded controller and host.

The caller supplies observed controller source and ordinary helper inputs.
No INSTALL code, worker, ADB, service command or guest script is executed.
The result describes selection and source readiness, not SDK loop health.
"""
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat

CONTROLLERS = {"d1321b2c1302b7c5af817d95da32960525154a927593a3b1182fb6e88cdb6cc1",
               "7f00a7ab42f7c728f41f04b2e5c0269a4216343bc0542a63d812d6473ffaa062"}
READER = "a8c4957835dc5c70102e772343e160e8546d76a61e39b031ead08920c92febcb"
NAMES = ("qa_vpn_probe.py", "qa_lifecycle.py", "qa_input_ready.py", "qa_ui_reader.py",
         "qa_google_reset.py", "script_runtime.py", "shared_policy.py", "script_host.py",
         "qa_device_profile.py", "qa_profile_runtime.py", "qa_ui_preferences.py",
         "qa_resource_runtime.py", "qa_fresh6a.py", "qa_host_memory.py", "qa_control_routes.py",
         "identity_reservations.py", "qa_graphics.py", "default-bluejay-policy.json")
OVERLAYS = {"script_host.py", "qa_graphics.py", "qa_host_memory.py"}


def need(ok, reason):
    if not ok:
        raise RuntimeError("sdk_reader_check_" + reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def inputs(script_dir):
    """Use the same UTF-8 input files as the controller's _prepare method."""
    return {name: (Path(script_dir) / name).read_text(encoding="utf-8") for name in NAMES}


def input_digest(incoming):
    need(set(incoming) == set(NAMES) and all(type(value) is str for value in incoming.values()),
         "controller_input_set")
    return sha(json.dumps(incoming, sort_keys=True, separators=(",", ":")).encode())


def controller_binding(source, incoming):
    """Verify the reviewed loader literal and the complete 18-file input set."""
    controller = sha(source)
    need(controller in CONTROLLERS, "unreviewed_controller_source")
    tree = ast.parse(source)
    [install] = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                 and any(isinstance(v, ast.Name) and v.id == "INSTALL" for v in node.targets)]
    [prepare] = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                 and node.name == "_prepare"]
    [files] = [ast.literal_eval(node.generators[0].iter) for node in ast.walk(prepare)
               if isinstance(node, ast.DictComp)]
    need(tuple(files) == NAMES and "overlays = select_overlays(base, files)" in install,
         "unexpected_controller_route")
    start = "\nimport fcntl, json, os, stat, sys, tempfile\n"
    end = "\nfrom pathlib import Path\nbase = Path('/opt/xenoid-fleet/panel-scripts')"
    need(install.startswith(start) and install.count(end) == 1, "unexpected_install_layout")
    registry = install[len(start):install.index(end)].rstrip("\n") + "\n"
    need(sha(registry.encode()) == READER, "loaded_reader_changed")
    return {"controllerSha256": controller, "readerSha256": READER,
            "inputSha256": input_digest(incoming)}


def observe(owner, incoming, binding):
    """Run only the existing overlay selector under a read-only shared lock."""
    need(binding["controllerSha256"] in CONTROLLERS and
         binding["readerSha256"] == READER == owner.report["readerSha256"] and
         binding["inputSha256"] == input_digest(incoming), "binding_changed")
    fd = os.open(owner.base / ".installer-lock", os.O_RDONLY | os.O_NOFOLLOW)
    try:
        s = os.fstat(fd)
        need(stat.S_ISREG(s.st_mode) and s.st_uid == owner.uid and s.st_nlink == 1
             and not s.st_mode & 0o022, "installer_lock")
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        op, _ = owner._latest()
        need(op is not None, "successor_not_installed")
        seen = owner._observe(op)
        need(seen["manifestSha256"] == owner.sdk and seen["nativeManifestSha256"] == owner.native
             and seen["nativeFilesVerified"] == 128 and seen["sdkSha256"] == owner.b.WORKER,
             "registered_pair")
        selected = owner.r.select_overlays(owner.base, incoming, owner=owner.uid)
        need(set(selected) == OVERLAYS and sha(selected["script_host.py"][0]) == owner.b.WORKER,
             "overlay_set")
        changed = []
        for name in NAMES:
            expected = selected.get(name, (incoming[name].encode(), 0o644 if name.endswith(".json") else 0o755))
            if name.endswith(".py"):
                compile(expected[0], name, "exec", dont_inherit=True)
            else:
                json.loads(expected[0])
            dest = owner.base / name
            if not os.path.lexists(dest) or owner.r.regular(dest, owner=owner.uid) != expected:
                changed.append(name)
        need(owner._observe(op) == seen, "source_changed")
        return {"ok": not changed, "overlaySelectionAccepted": True,
                "selectedOverlays": len(selected), "helperCount": len(NAMES),
                "wouldChange": changed, "nativeFilesVerified": seen["nativeFilesVerified"],
                "sdkManifestSha256": owner.sdk, "nativeManifestSha256": owner.native,
                "workerSha256": seen["sdkSha256"], "controllerSha256": binding["controllerSha256"],
                "readerSha256": READER, "workerExecuted": False, "writesPerformed": False}
    finally:
        os.close(fd)
