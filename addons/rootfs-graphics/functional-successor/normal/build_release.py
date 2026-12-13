"""Generate held installer assets. Never write into a previous release."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile
import types

ROOT = Path(__file__).resolve().parent
ADDON = ROOT.parent.parent
PREVIOUS = ADDON / "functional-default"
PARENT_MAIN = "29f26ba98b612203fc3d7f2f3429f7cb28bca3e103461588fe762c091f9414e5"
PARENT_ENTRY = "b9af7b47a2b6c049a56b6b3fa90d96467ff54a820a8df7e2530881fd78240d1b"
PATCH = "0cde44ca6818eebd53512b29a9acda8bddcc9bf7c70051a415fe08435b53e19f"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def module(path):
    mod = types.ModuleType("_release_" + path.stem)
    mod.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), "exec"), mod.__dict__)
    return mod


def candidate():
    normal = module(ROOT / "install.py")
    patch = module(ROOT.parent / "package.py")
    legacy = module(PREVIOUS / "build_release.py")
    raw = (PREVIOUS / "release.json").read_bytes()
    normal.need(sha(raw) == normal.LEGACY_DESCRIPTOR, "v3_release_pin")
    original, _, code = legacy.selected_release(raw)
    normal.need(sha(code) == original["codeArchive"]["sha256"]
                and len(code) == original["codeArchive"]["bytes"], "v3_tools_pin")
    loader, reviewed, entries = patch.entries()
    normal.need(sha(loader.archive(entries)) == PATCH, "helper_archive_pin")
    files = {"patch/" + name: row for name, row in entries.items()}
    files["install.py"] = ((ROOT / "install.py").read_bytes(), 0o755)
    files["v3-release.json"] = (raw, 0o644)
    with tarfile.open(fileobj=io.BytesIO(code), mode="r:gz") as archive:
        for item in archive.getmembers():
            data = archive.extractfile(item).read()
            pin = original["codeFiles"][item.name]
            normal.need((sha(data), len(data), item.mode) ==
                        (pin["sha256"], pin["bytes"], int(pin["mode"], 8)), "v3_code_file_pin")
            files["v3/" + item.name] = (data, item.mode)
    packed = loader.archive(files)
    tools = {"file": "xenoid-functional-successor-tools.tar.gz",
             "bytes": len(packed), "sha256": sha(packed)}
    manifest = {
        "schema": normal.SCHEMA, "tag": normal.TAG, "parentReleaseSha256": sha(raw),
        "archives": original["archives"], "candidate": reviewed["report"],
        "helperArchiveSha256": PATCH, "acceptedControllerSources": list(normal.CONTROLLERS),
        "tools": tools,
        "toolFiles": {name: {"sha256": sha(data), "bytes": len(data), "mode": "%04o" % mode}
                      for name, (data, mode) in files.items()},
        "runtimeQualified": False, "defaultActivation": False, "qualification": None,
    }
    return manifest, loader.canonical(manifest), packed


def once(raw, old, new):
    if raw.count(old) != 1:
        raise ValueError("one_approved_entry_site_required")
    return raw.replace(old, new, 1)


def controller_builder():
    return module(ROOT.parent / "normal-controller/build_release.py")


def paired_descriptors(qualified_host, loaded_evidence_sha):
    """Bind the matching controller using an already approved host qualification.

    The release operator verifies private evidence before selecting either
    descriptor. This helper checks bindings only and never performs qualification.
    """
    normal = module(ROOT / "install.py")
    host = normal.release(qualified_host, sha(qualified_host), candidate()[0]["candidate"])
    m, _, _, _, owner = controller_builder().candidate()
    m.update(runtimeQualified=True, defaultActivation=True, qualification=host["qualification"],
             actualLoadedControllerProof={"controllerSha256": m["target"],
                                          "readerSha256": m["readerSha256"],
                                          "evidenceSha256": loaded_evidence_sha})
    raw = (json.dumps(m, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()
    owner.release(raw, sha(raw))
    return qualified_host, raw


def outputs(selected_release=None, selected_controller_release=None):
    """Only evidence fields may differ in a separately approved release."""
    expected, raw, tools = candidate()
    if selected_release is not None:
        normal = module(ROOT / "install.py")
        actual = normal.release(selected_release, sha(selected_release), expected["candidate"])
        fields = {"runtimeQualified", "defaultActivation", "qualification"}
        normal.need({k: v for k, v in actual.items() if k not in fields}
                    == {k: v for k, v in expected.items() if k not in fields}, "frozen_inputs_changed")
        raw = selected_release
    if (selected_release is None) != (selected_controller_release is None):
        raise ValueError("host_and_controller_selection_required")
    controller = controller_builder()
    central = controller.outputs(selected_controller_release)
    peer = json.loads(central[controller.DESCRIPTOR])
    if (peer["target"] not in expected["acceptedControllerSources"]
            or peer["readerSha256"] != expected["candidate"]["readerSha256"]
            or peer["supportedSource"] != {key: expected["candidate"][key]
                                            for key in ("native", "sdk", "workerSha256")}
            or peer["qualification"] != json.loads(raw)["qualification"]):
        raise ValueError("host_and_controller_binding")
    entry = once((ROOT / "normal-entry.sh.in").read_bytes(), b"@RELEASE_SHA@", sha(raw).encode())
    legacy = module(PREVIOUS / "build_release.py")
    chain = legacy.central_builder().chain()
    old = chain.compose((PREVIOUS / "base-install-v54.sh").read_bytes(),
                        (PREVIOUS / "main-gate.sh.in").read_bytes(),
                        (PREVIOUS / "install-entry.sh").read_bytes(),
                        controller.previous_entry())
    gate = old["install.sh"]
    if sha(gate) != PARENT_MAIN:
        raise ValueError("original_v3_entry_required")
    gate = once(gate, sha(controller.previous_entry()).encode(), sha(central["install-controller.sh"]).encode())
    gate = once(gate, b"rootfs-graphics-addon-v3/xenoid-functional-controller-install.sh",
                (controller.TAG + "/" + controller.ENTRY).encode())
    gate = once(gate, PARENT_ENTRY.encode(), sha(entry).encode())
    gate = once(gate, b"functional-default/install-entry.sh", b"functional-successor/normal/normal-entry.sh")
    site = b"if [[ -n $entry_root && -f"
    adjacent = (b'if [[ -n $entry_root && -f "$entry_root/xenoid-functional-successor-install.sh" ]]; then\n'
                b' entry_relative=xenoid-functional-successor-install.sh\nfi\n')
    gate = once(gate, site, adjacent + site)
    gate = once(gate, b"rootfs-graphics-addon-v3/xenoid-functional-install.sh",
                b"rootfs-graphics-addon-v4/xenoid-functional-successor-install.sh")
    gate = once(gate, b"--check, --recover-owned.", b"--check, --recover-owned, --rollback-successor.")
    return {**central, "install.sh": gate, "xenoid-functional-successor-install.sh": entry,
            "functional-successor-release.json": raw, expected["tools"]["file"]: tools}


def write(output, *, selected_release=None, selected_controller_release=None):
    data = outputs(selected_release, selected_controller_release)
    output = Path(output)
    output.mkdir(mode=0o700)
    for name, raw in data.items():
        with (output / name).open("xb") as stream:
            stream.write(raw)
    with (output / "SHA256SUMS").open("x") as stream:
        stream.write("".join(sha(raw) + "  " + name + "\n" for name, raw in sorted(data.items())))
    return {name: {"sha256": sha(raw), "bytes": len(raw)} for name, raw in data.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--selected-release", type=Path)
    parser.add_argument("--selected-controller-release", type=Path)
    args = parser.parse_args()
    selected = args.selected_release.read_bytes() if args.selected_release else None
    peer = args.selected_controller_release
    print(json.dumps(write(args.output, selected_release=selected,
                           selected_controller_release=peer.read_bytes() if peer else None), sort_keys=True))
