"""Add per-deployment APK recovery control to the reviewed panel release."""
import hashlib

UI = 'static/live-app-6ed4aa6ce3e38f42.js'
RECOVERY_MODULE = 'panel_apk_recovery_9c949cb5840449541ba37eefc668b22ffdd6b0bddef5479c1bf752f5ce732c82'
RECOVERY_SHA = '9c949cb5840449541ba37eefc668b22ffdd6b0bddef5479c1bf752f5ce732c82'
PINNED = {
    'app.py': 'a910636e22a39f1081b4d1993eb61f4aaf6cb2967fd95f2ac0152ea269d1724e',
    'controller.py': '1d5ef27369d4020a68de9cf934d6283226b423d9b91a8c788fbf4667b64e025c',
    'jobs.py': 'c957039a8777f3b52cee350857cb1e0becbabc8850a31ef328c4ace563b00110',
    'static/index.html': 'c32643587779455dd4517a0ad498f9d4e8319eba83215554afc6f4eed08eabba',
    UI: '6ed4aa6ce3e38f427d6241661d40cfff5ec4b7af050f7b0f2ce66c47071627ed',
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def replace_once(raw, before, after):
    before, after = before.encode(), after.encode()
    if raw.count(before) != 1:
        raise RuntimeError('unsupported_source_anchor')
    return raw.replace(before, after)


def render(bases, routing_source):
    if set(bases) != set(PINNED) or any(sha(bases[k]) != pin for k, pin in PINNED.items()):
        raise RuntimeError('unsupported_panel_sources')
    route = replace_once(routing_source, '__APK_RECOVERY_MODULE__', RECOVERY_MODULE)
    module = 'panel_apk_install_mode_' + sha(route)
    outputs = {module + '.py': route}
    raw = bases['app.py']
    raw = replace_once(raw,
        '        if set(selection) not in ({"percent"}, {"targets"}):',
        '        if set(selection) - {"allow_recovery"} not in ({"percent"}, {"targets"}):')
    raw = replace_once(raw,
        '        data = control("apk.deploy", {"apk_id": apk_id, **selection})',
        '        if type(selection.get("allow_recovery", True)) is not bool:\n'
        '            raise WebError("allow_recovery must be a Boolean")\n'
        '        data = control("apk.deploy", {"apk_id": apk_id, **selection})')
    outputs['app.py'] = raw
    raw = bases['controller.py']
    raw = replace_once(raw,
        '        return self.jobs.submit_apk(required_id(data, "apk_id"), percent, self.apks, data.get("targets"))',
        '        allow_recovery = data.get("allow_recovery", True)\n'
        '        if type(allow_recovery) is not bool:\n'
        '            raise InputError("allow_recovery must be a Boolean")\n'
        '        return self.jobs.submit_apk(required_id(data, "apk_id"), percent, self.apks,\n'
        '                                    data.get("targets"), allow_recovery=allow_recovery)')
    outputs['controller.py'] = raw
    raw = bases['jobs.py']
    raw = replace_once(raw,
        f'from {RECOVERY_MODULE} import install as install_apk_with_readback',
        f'from {module} import install as install_apk_with_readback')
    raw = replace_once(raw,
        '    def submit_apk(self, apk_id, percent, library, selection=None):\n        with self.guard:',
        '    def submit_apk(self, apk_id, percent, library, selection=None, *, allow_recovery=True):\n'
        '        allow_recovery = boolean(allow_recovery, "allow_recovery")\n'
        '        with self.guard:')
    raw = replace_once(raw,
        '                                                             "identities": selected}, apk_deployment=deployment)',
        '                                                             "identities": selected,\n'
        '                                                             "allow_recovery": allow_recovery}, apk_deployment=deployment)')
    outputs['jobs.py'] = raw
    raw = bases[UI]
    raw = replace_once(raw,
        "  $('apk-selection-mode').value = 'percent';",
        "  $('apk-selection-mode').value = 'percent';\n  $('apk-native-only').checked = false;")
    raw = replace_once(raw,
        '  let selection;\n  if ($(\'apk-selection-mode\').value === \'devices\') {',
        '  let selection;\n  const allowRecovery = !$(\'apk-native-only\').checked;\n'
        '  if ($(\'apk-selection-mode\').value === \'devices\') {')
    raw = replace_once(raw,
        "    const response = await api(`/api/apks/${encodeURIComponent(form.dataset.apkId)}/deploy`, { method: 'POST', body: selection });",
        "    const response = await api(`/api/apks/${encodeURIComponent(form.dataset.apkId)}/deploy`, { method: 'POST', body: { ...selection, allow_recovery: allowRecovery } });")
    new_ui = 'static/live-app-' + sha(raw)[:16] + '.js'
    outputs[new_ui] = raw
    raw = replace_once(bases['static/index.html'], '/' + UI, '/' + new_ui)
    raw = replace_once(raw,
        '                <div id="apk-picked" hidden>',
        '                <div class="field"><label><input id="apk-native-only" type="checkbox"> فقط نصب اصلی، بدون بازیابی</label><p class="field-hint">در صورت خطای مسیر اصلی، بازیابی خودکار انجام نمی‌شود. نتیجهٔ نصب هر دستگاه در گزارش نمایش داده می‌شود.</p></div>\n'
        '                <div id="apk-picked" hidden>')
    outputs['static/index.html'] = raw
    for path, contents in outputs.items():
        if path.endswith('.py'):
            compile(contents, path, 'exec')
    return outputs
