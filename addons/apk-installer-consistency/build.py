"""Build a controller-only installer update from the reviewed panel release."""
import argparse
import ast
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
BASELINE = {
    "jobs.py": "ebdec4db5ef21962b8070ac82564300257f0ca2575230a4d3c74e53216fdde25",
    "upstream_panel.py": "352137cec025876f04ced4a226d9e795b5c85fcc48f35208f9fe81745e814497",
}
INSTALLED_BASELINE = {
    "jobs.py": "7af19f7e56244a66efdc5a4ba2ba930e589328434c8a76de0b78d5d9fb65620c",
    "upstream_panel.py": "074f777e8b961d03cff05073dea0333e580d9ba816ec94ecefa88c02111dcdb5",
}
V2_BASELINE = {
    "jobs.py": "17bc9deaca410c37ad7cb62ae9ef08262d44d70e6d4e001959380833aa60b020",
    "upstream_panel.py": "86aae776b77b7f109217fe6e13e51ec363d89e451debb385de4609666a6bcd26",
}
OLD_ROUTER = "panel_apk_install_mode_78f1f5bb103d618ba92048d4d226ca6395278c2773bc08ff3b03aec1713d6b3d"
INSTALLED_ROUTER = "panel_apk_install_mode_7fb835976296e88f1271ddb89a71d316cc46d7b2f76149a4b5bfb14217fc37f3"
INSTALLED_HELPER = "panel_apk_installer_c41e3018b3bd4d7f0c9b89080492c1a865d9528a515f0f5b6824ef95e2ecda72"
V2_ROUTER = "panel_apk_install_mode_7fb835976296e88f1271ddb89a71d316cc46d7b2f76149a4b5bfb14217fc37f3"
V2_HELPER = "panel_apk_installer_602427823cacd5d2051d2fa0128b3926f5986e12587b7a03105e30b63dcd83b4"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def once(raw, before, after):
    if raw.count(before) != 1:
        raise ValueError("The reviewed source anchor changed")
    return raw.replace(before, after)


def build(panel_source, output):
    sources = {name: (panel_source / name).read_bytes() for name in BASELINE}
    predecessor = {name: sha(raw) for name, raw in sources.items()}
    if predecessor not in (BASELINE, INSTALLED_BASELINE, V2_BASELINE):
        raise ValueError("The controller source differs from the reviewed release")
    installed = predecessor == INSTALLED_BASELINE
    installed_v2 = predecessor == V2_BASELINE
    legacy = (ROOT.parent / "apk-recovery/controller.py").read_bytes()
    legacy += b"\nDEVICE_SOURCE = " + repr(
        (ROOT.parent / "apk-recovery/device.py").read_text()).encode() + b"\n"
    legacy_name = "panel_apk_recovery_" + sha(legacy)
    native = (ROOT.parent / "apk-native-recovery/controller.py").read_bytes()
    native = once(native, b"__APK_RECOVERY_MODULE__", legacy_name.encode())
    native += b"\nPROBE_SOURCE = " + repr(
        (ROOT.parent / "apk-native-recovery/probe.py").read_text()).encode() + b"\n"
    native_name = "panel_apk_native_recovery_" + sha(native)
    route = (ROOT.parent / "apk-native-recovery/routing.py").read_bytes()
    route = once(route, b"__APK_RECOVERY_MODULE__", native_name.encode())
    route_name = "panel_apk_install_mode_" + sha(route)
    sessions = (ROOT / "sessions.py").read_bytes()
    sessions_name = "panel_apk_install_sessions_" + sha(sessions)
    helper = once((ROOT / "installer.py").read_bytes(), b"__SESSION_MODULE__", sessions_name.encode())
    helper_name = "panel_apk_installer_" + sha(helper)
    upstream = sources["upstream_panel.py"].decode()
    node = next(n for n in ast.parse(upstream).body
                if isinstance(n, ast.FunctionDef) and n.name == "install_apk")
    lines = upstream.splitlines(keepends=True)
    wrapper = (
        "def install_apk(ssh, device_id, identity, target, expected, inventory):\n"
        "    \"\"\"Use the native installer and verify matching recovery evidence.\"\"\"\n"
        f"    from {helper_name} import install\n"
        "    return install(ssh, device_id, identity, target, expected, inventory)\n")
    upstream = "".join(lines[:node.lineno - 1]) + wrapper + "".join(lines[node.end_lineno:])
    previous_router = V2_ROUTER if installed_v2 else INSTALLED_ROUTER if installed else OLD_ROUTER
    jobs = once(sources["jobs.py"], previous_router.encode(), route_name.encode())
    anchor = (
        "                        proof, verified = upstream_panel.install_apk(\n"
        "                            ssh, device_id, identity, target, new_apk, live_devices)")
    replacement = (
        f"                        from {helper_name} import manifest_package\n"
        "                        selected_apk = {**new_apk, 'package': manifest_package(parameters['source'], new_apk)}\n"
        "                        proof, verified = upstream_panel.install_apk(\n"
        "                            ssh, device_id, identity, target, selected_apk, live_devices)\n"
        "                        if proof.get('recovered'):\n"
        "                            log.write(f\"phone-{device_id}: native APK late completion verified; \"\n"
        "                                      \"installer=com.android.vending\\n\", force=True)")
    # Keep the newline escape inside the generated Python string.
    replacement = replacement.replace('vending\n", force', 'vending\\n", force')
    if installed or installed_v2:
        previous_helper = V2_HELPER if installed_v2 else INSTALLED_HELPER
        jobs = once(jobs, previous_helper.encode(), helper_name.encode())
    else:
        jobs = once(jobs, anchor.encode(), replacement.encode())
    verified_call = (
        "                        proof, verified = upstream_panel.install_apk(\n"
        "                            ssh, device_id, identity, target, selected_apk, live_devices)")
    guarded_call = (
        "                        def can_restart():\n"
        "                            with self.storage.connection() as db:\n"
        "                                return not db.execute(\n"
        "                                    \"SELECT EXISTS(SELECT 1 FROM device_script_runs \"\n"
        "                                    \"WHERE host_id=? AND device_id=? AND phase<>'done')\",\n"
        "                                    (host_id, device_id)).fetchone()[0]\n"
        "                        selected_apk['_can_restart'] = can_restart\n"
        "                        selected_apk['_log'] = lambda message: log.write(\n"
        "                            f'phone-{device_id}: {message}\\n', force=True)\n"
        + verified_call)
    if not installed_v2:
        jobs = once(jobs, verified_call.encode(), guarded_call.encode())
    artifacts = {
        "jobs.py": jobs, "upstream_panel.py": upstream.encode(),
        legacy_name + ".py": legacy, native_name + ".py": native,
        route_name + ".py": route, helper_name + ".py": helper,
        sessions_name + ".py": sessions,
    }
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"schema": "xenoid.apk-installer-consistency/v1", "baseline": predecessor,
                "target": {name: sha(raw) for name, raw in artifacts.items()}}
    for name, raw in artifacts.items():
        compile(raw, name, "exec")
        (output / name).write_bytes(raw)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    (output / "deploy.py").write_bytes((ROOT / "deploy.py").read_bytes())
    print(json.dumps(manifest, indent=2, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel_source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.panel_source, args.output)
