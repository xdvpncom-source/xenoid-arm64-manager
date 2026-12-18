"""Reproduce the v4 public controller installer without touching the old release.

The only source transformation is the approved reader and one formatting
newline in INSTALL. The two original public source owners run byte-for-byte.
The third keeps its original transaction and checks the new exact output.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import types

ROOT = Path(__file__).resolve().parent
ADDON = ROOT.parent.parent
PREVIOUS = ADDON / "functional-controller-default"
V3 = "58ab832be8480841cfc3ba5e31bbbf2068336641ad3449869c44a18d8cd41822"
TAG = "rootfs-graphics-addon-v4"
BASE = "https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download/" + TAG + "/"
DESCRIPTOR = "functional-successor-controller-release.json"
ENTRY = "xenoid-functional-successor-controller-install.sh"
TARGET = "controller-update/functional/device_scripts.py"
REGISTRY = "sdk-compat/overlay_registry_v3.py"
THIRD = "controller-update/functional/install-controller-functional-overlay.py"
THIRD_PIN = "6af713c229f905bac31cd27bd000c4f6d25f2636c0636c44cb2530efdee1369f"
INPUTS = "7401d2df779f21b6d63b507ababdf03b93bea382acb84957b818050f797d23a7"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def need(test, message):
    if not test:
        raise ValueError("successor_controller_" + message)


def once(raw, old, new):
    need(raw.count(old) == 1, "unique_replacement")
    return raw.replace(old, new, 1)


def program(raw, path):
    mod = types.ModuleType("_controller_" + path.stem)
    mod.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), mod.__dict__)
    return mod


def pinned(path, digest):
    data = path.read_bytes()
    need(sha(data) == digest, "changed_input_" + path.name)
    return data


def previous_entry():
    """Always reconstruct the historical held bytes, even after the root switches."""
    template = pinned(PREVIOUS / "install-entry.sh.in",
                      "ad1141721767a7e7a04b598f90dbee673d99ca498a086fa611a8d352666c297b")
    return once(template, b"@MANIFEST_SHA@", V3.encode())


def specialize(legacy, registry, target, owner, helpers):
    """The original controller owner still controls the service, database and backups."""
    def source(name):
        return pinned(PREVIOUS / name, legacy["codeFiles"][name]["sha256"])
    old = legacy["target"].encode()
    observe = once(source("observe.py"), old, target.encode())
    observe = once(observe, b"==root/'venv'and", b"==(root/'venv').resolve(strict=True) and")
    observe = once(observe, b"final_aef_not_installed", b"final_controller_not_installed")
    code = source("install.py")
    oldpin = legacy["controllerFiles"][THIRD]
    code = once(code, ("'%s',%s" % (oldpin["sha256"], oldpin["bytes"])).encode(),
                ("'%s',%s" % (sha(owner), len(owner))).encode())
    code = once(code, old, target.encode())
    code = once(code, b"normal-public-controller-owner/v1", b"normal-public-controller-owner/v2")
    code = once(code, b"xenoid-controller-normal-v3", b"xenoid-controller-normal-v4")
    code = once(code, b"originalThreeOwnersExecuted", b"allThreeOwnersExecuted")
    code = once(code, b"third_owner_did_not_reach_aef", b"third_owner_did_not_reach_target")
    code = once(code, b"new_owner_cannot_adopt_existing_aef", b"unowned_target")
    # An independently owned controller can only be observed. This branch is
    # reachable with --check while held and creates neither a lock nor an archive.
    code = once(code, b"    if mode=='check':\n",
                b"    if current['sha256']==AFTER and mode in ('apply','check') and not os.path.lexists(archive):\n"
                b"        result=compatible_loaded(controller_root,root,archive,current,owner,observer,service,third)\n"
                b"        return dict(result,check=mode=='check')\n"
                b"    if mode=='check':\n")
    code = once(code, b"    archive=Path(archive);",
                b"    if current['sha256']==AFTER:\n"
                b"        need((Path(archive)/'state.json').is_file(), 'unowned_target')\n"
                b"    archive=Path(archive);")
    # Check closed third-owner backups before service control on rollback too.
    marker = b"'explicit_recovery_phase')\n"
    code = once(code, marker, marker +
                b"            if 'functional' in state['completed']:\n"
                b"                third_lineage(third,intent['thirdArchive'],current,owner)\n")
    start = code.index(b"def release(raw,pin,*,check=False):")
    end = code.index(b"def operate(", start)
    gate = (ROOT / "release_gate.py").read_bytes()
    code = (code[:start] + ("READER = %r\nHELPER_NAMES = %r\nINPUTS = %r\n" % (registry, helpers, INPUTS)).encode()
            + gate[gate.index(b"def release("):] + b"\n" + code[end:])
    for name, data in (("install.py", code), ("observe.py", observe)):
        compile(data, name, "exec", dont_inherit=True)
    return {"install.py": (code, 0o755), "observe.py": (observe, 0o644)}


def payload_entries(loader, reviewed, legacy):
    old = loader.controller_entries()
    need(sha(loader.archive(old)) == legacy["controllerArchive"]["sha256"], "parent_archive")
    # Do not place the old historical descriptor in a new payload.
    rows = {name: row for name, row in old.items()
            if name.startswith("controller-update/") and name.endswith(".py")}
    controller = ROOT.parent / "controller.py"
    source = program(pinned(controller, "d32629b8ede53fdf4eda24608192058272a74b98c05bbe87de7567d25cc0fe42"),
                     controller)
    new_reader = reviewed["reader"]
    target = source.AFTER[source.OBSERVED]
    normalized = source.transform(rows[TARGET][0], old[REGISTRY][0], reviewed)
    # The observed format differs by one blank line after the registry.
    # Reconstruct it exclusively from the public input and verify both hashes.
    text = source.literal(normalized)
    prefix = source.PREFIX + new_reader.decode()
    need(text.startswith(prefix), "registry_location")
    literal = prefix + "\n" + text[len(prefix):]
    expected = once(normalized, repr(text).encode(), repr(literal).encode())
    need(sha(expected) == target and source.literal(expected) == literal, "measured_format")
    compile(literal, "INSTALL", "exec", dont_inherit=True)
    compile(expected, "device_scripts.py", "exec", dont_inherit=True)
    owner = once(rows[THIRD][0], source.PUBLIC.encode(), target.encode())
    owner = once(owner, source.READER.encode(), sha(new_reader).encode())
    owner = once(owner, b"value.replace(prefix, registry.decode(), 1)",
                 b"value.replace(prefix, registry.decode() + '\\n', 1)")
    need(sha(owner) == THIRD_PIN, "third_owner_pin")
    sdk = "controller-update/sdk/install-controller-sdk-overlay.py"
    initial = program(rows[sdk][0], ADDON / sdk).patched(rows["controller-update/maintenance/device_scripts.py"][0])
    need(program(owner, ADDON / THIRD).candidate(initial, new_reader) == expected, "owner_reconstruction")
    rows[THIRD] = (owner, 0o755)
    rows[REGISTRY] = (new_reader, 0o644)
    rows[TARGET] = (expected, 0o644)
    return rows


def release_inputs():
    """Reconstruct v4 from its original helpers, independent of later QA releases."""
    raw = gzip.decompress((ROOT / "v4-inputs.json.gz").read_bytes())
    need(sha(raw) == INPUTS, "frozen_helper_inputs")
    return json.loads(raw)


def candidate():
    transition = ROOT.parent / "transition.py"
    t = program(pinned(transition, "1bed044a09f9f050230a5cb6e58112e5e5c7f8d523f9c702f8b4e82a93806d66"),
                transition)
    b, reviewed = t.reviewed()
    loader = b.builder()
    legacy = json.loads(pinned(PREVIOUS / "release.json", V3))
    payload = payload_entries(loader, reviewed, legacy)
    target = sha(payload[TARGET][0])
    reader = sha(payload[REGISTRY][0])
    check = ROOT.parent / "reader_check.py"
    helpers = program(pinned(check, "ec365ef7a7cfbd4b02e88e70537d0059357c4e300968b222d76041a857c2b0dd"), check)
    binding = helpers.controller_binding(payload[TARGET][0], release_inputs())
    need(binding == {"controllerSha256": target, "readerSha256": reader, "inputSha256": INPUTS},
         "reader_check_binding")
    code = specialize(legacy, reader, target, payload[THIRD][0], helpers.NAMES)
    tools, sources = loader.archive(code), loader.archive(payload)

    def asset(name, data):
        return {"sha256": sha(data), "bytes": len(data), "file": name, "url": BASE + name}

    def files(rows):
        return {name: {"sha256": sha(raw), "bytes": len(raw), "mode": "%04o" % mode}
                for name, (raw, mode) in rows.items()}

    report = reviewed["report"]
    manifest = {
        "schema": "dev.xenoid.normal-public-controller-release/v2", "tag": TAG,
        "parentReleaseSha256": V3, "target": target, "readerSha256": reader, "sdkInputSha256": INPUTS,
        "supportedSource": {key: report[key] for key in ("native", "sdk", "workerSha256")},
        "runtimeQualified": False, "defaultActivation": False, "qualification": None,
        "actualLoadedControllerProof": None, "originalTwoOwnersUnchanged": True,
        "upstreamPanelBootstrapModified": False, "normalCentralEntry": "install.sh --controller",
        "codeArchive": asset("xenoid-functional-successor-controller-tools.tar.gz", tools),
        "controllerArchive": asset("xenoid-functional-successor-controller-payload.tar.gz", sources),
        "codeFiles": files(code), "controllerFiles": files(payload),
    }
    return manifest, loader.canonical(manifest), tools, sources, program(code["install.py"][0], ROOT / "install.py")


def outputs(selected_release=None):
    expected, raw, tools, sources, owner = candidate()
    if selected_release is not None:
        actual = owner.release(selected_release, sha(selected_release))
        fields = {"runtimeQualified", "defaultActivation", "qualification", "actualLoadedControllerProof"}
        need({k: v for k, v in actual.items() if k not in fields}
             == {k: v for k, v in expected.items() if k not in fields}, "frozen_inputs_changed")
        raw = selected_release
    entry = once((ROOT / "normal-entry.sh.in").read_bytes(), b"@MANIFEST_SHA@", sha(raw).encode())
    return {ENTRY: entry, "install-controller.sh": entry, DESCRIPTOR: raw,
            expected["codeArchive"]["file"]: tools, expected["controllerArchive"]["file"]: sources}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    outputs_held = outputs()
    args.output.mkdir(mode=0o700)
    for name, raw in outputs_held.items():
        with (args.output / name).open("xb") as stream:
            stream.write(raw)
    print(json.dumps({name: sha(raw) for name, raw in outputs_held.items()}, sort_keys=True))
