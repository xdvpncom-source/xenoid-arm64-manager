"""Prepare smaller PNG screenshots and lower-load polling for the current panel."""
import argparse
import ast
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
BASELINE = {
    "controller.py": "1e4639c8124e782c63e490669b570e8f0289cae9060bf10dce6ce096c5807a34",
    "preview_capture.py": "3404b35336a4adf9d9a5dd4de61612c98be14fe787caa4b4a9b25e6f1b2c5d8c",
    "preview_remote.py": "939c259fed2d8693c54c3fdb7ef6b56f8af9a22c8550571280f3e97978a3df1f",
    "static/index.html": "66b4b515eb295ae2719be0e47baf959bfc2653e761315473084900b89edee35d",
}
APP = "static/live-app-2ba4226b807627b2.js"
GRID = "static/live-grid-2bf8528644e9426a.js"
DEPENDENCIES = {
    APP: "2ba4226b807627b204408a50463ba9de9d0253a786362cddf7afe9cb308165fd",
    GRID: "2bf8528644e9426a85982210972321ccef1741f7384936e21524d386e4fe028b",
    "live_preview.py": "1b59758e4ee5be337a85087e1f9e84309eb37c15f1de32da7fc99ede567fcc22",
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def once(text, before, after):
    if text.count(before) != 1:
        raise ValueError("The reviewed panel source changed")
    return text.replace(before, after)


def build(source, output):
    inputs = {name: (source / name).read_bytes() for name in {**BASELINE, **DEPENDENCIES}}
    if {name: sha(raw) for name, raw in inputs.items()} != {**BASELINE, **DEPENDENCIES}:
        raise ValueError("Unsupported panel source snapshot")
    control = inputs["controller.py"].decode()
    control = once(control, "import ipaddress\n", "import ipaddress\nimport json\n")
    control = once(control, "from live_preview import preview\n",
                   "from live_preview import preview, REMOTE, CONVERTER\n")
    control = once(control, "self.shots = threading.BoundedSemaphore(6)",
                   "self.shots = threading.BoundedSemaphore(4)")
    control = once(control,
        '        return ssh.root(["bash", "-c", CAPTURE, "fleet-frame", container_id, instance_id, resource_tag, name],\n'
        '                        timeout=15, capture=8_000_000)',
        '        request = {"devices": [{"device_id": device_id, "container_id": container_id,\n'
        '                                "instance_id": instance_id, "resource_tag": resource_tag}],\n'
        '                   "converter": CONVERTER, "max_edge": 480, "single_png": True}\n'
        '        return ssh.root(["python3", "-B", "-c", REMOTE],\n'
        '                        stdin=json.dumps(request).encode(), timeout=25, capture=1_000_000)')
    tree = ast.parse(control)
    capture = [node for node in tree.body if isinstance(node, ast.Assign)
               and any(isinstance(target, ast.Name) and target.id == "CAPTURE" for target in node.targets)]
    if len(capture) != 1:
        raise ValueError("The full-resolution capture definition changed")
    lines = control.splitlines(keepends=True)
    control = "".join(lines[:capture[0].lineno - 1] + lines[capture[0].end_lineno:])
    app = inputs[APP].decode()
    app = once(app, "const FRAME_HOSTS_IN_PARALLEL = 6;", "const FRAME_HOSTS_IN_PARALLEL = 4;")
    app = once(app, "تصویر همهٔ دستگاه‌ها با فاصلهٔ ۵ ثانیه برای هر دستگاه",
               "تصویر سبک همهٔ دستگاه‌ها با فاصلهٔ ۱۰ ثانیه برای هر دستگاه")
    app = once(app, "setTimeout(() => takeScreenRound(context), 2500)",
               "setTimeout(() => takeScreenRound(context), 5000)")
    app = app.encode()
    grid = (ROOT / "live-grid.js").read_bytes()
    app_name = "static/live-app-" + sha(app)[:16] + ".js"
    grid_name = "static/live-grid-" + sha(grid)[:16] + ".js"
    index = once(inputs["static/index.html"].decode(), "/" + APP, "/" + app_name)
    index = once(index, "/" + GRID, "/" + grid_name)
    index = once(index, "هر دستگاه یک تصویر در هر ۵ ثانیه",
                 "هر دستگاه یک تصویر سبک در هر ۱۰ ثانیه")
    payloads = {
        "controller.py": control.encode(),
        "preview_capture.py": (ROOT / "preview_capture.py").read_bytes(),
        "preview_remote.py": (ROOT / "preview_remote.py").read_bytes(),
        "static/index.html": index.encode(), app_name: app, grid_name: grid,
    }
    for name, raw in payloads.items():
        if name.endswith(".py"):
            compile(raw, name, "exec")
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    manifest = {"schema": "xenoid.light-preview/v1", "baseline": BASELINE,
                "dependencies": DEPENDENCIES,
                "target": {name: sha(raw) for name, raw in payloads.items()}}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    (output / "deploy.py").write_bytes((ROOT / "deploy.py").read_bytes())
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output), indent=2, sort_keys=True))
