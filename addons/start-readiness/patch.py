"""Apply a minimal pinned overlay to the private controller and its manual Run UI."""
import hashlib
import re


def once(source, old, new):
    if source.count(old) != 1:
        raise RuntimeError("unrecognized_start_call_site")
    return source.replace(old, new)


def patch_controller(raw, module_name):
    if (hashlib.sha256(raw).hexdigest() != "b73cff2ab3ac6b8020a33f4e3035cba7f674bc2fd21b726c6848be321ae354db"
            or not re.fullmatch(r"panel_start_readiness_[a-f0-9]{64}", module_name)):
        raise RuntimeError("unsupported_controller")
    src = raw.decode()
    src = once(src, "from storage import utc_now\n",
               f"from storage import utc_now\nimport {module_name} as readiness\n")
    anchor = "CREATE TABLE IF NOT EXISTS device_script_events ("
    src = once(src, anchor, """CREATE TABLE IF NOT EXISTS panel_start_readiness (
    run_id TEXT PRIMARY KEY REFERENCES device_script_runs(run_id) ON DELETE CASCADE,
    step TEXT NOT NULL, created INTEGER NOT NULL, next_check INTEGER NOT NULL);
""" + anchor)
    src = once(src, '        allowed = {"base_version", "all", "targets", "settings"}',
               '''        allowed = {"base_version", "all", "targets", "settings", "restart_android"}
        manual_restart = data.get("restart_android", False)
        if type(manual_restart) is not bool:
            raise InputError("restart_android must be true or false")''')
    anchor = "                                   automatic_settings=automatic_settings if selected is not None else None)"
    src = once(src, anchor, anchor[:-1] + ",\n                                   manual_restart=manual_restart)\n"
               "            if manual_restart:\n                readiness.remember(db, assignments)")
    src = once(src, "                      automatic_settings=None):",
               "                      automatic_settings=None, manual_restart=False):")
    src = once(src, '                if same and active["desired"] == "run":',
               '''                if same and active["desired"] == "run" and (not manual_restart or
                        (active["phase"] == "new" and db.execute(
                            "SELECT 1 FROM panel_start_readiness WHERE run_id=?",
                            (active["run_id"],)).fetchone())):''')
    anchor = "    def _transition(self, ssh, snapshot):\n"
    src = once(src, anchor, anchor + """        if not readiness.schedule(self.storage, ssh, snapshot, event):
            return
""")
    return src.encode()


def patch_ui(raw):
    if hashlib.sha256(raw).hexdigest() != "ab50279ac8f5f19c22493fbb5f3f822ccefe75d86927ee1eaeb79c7e2deb6e76":
        raise RuntimeError("unsupported_ui")
    src = raw.decode()
    src = once(src, "const body = { base_version: version(latest), ...(target ?",
               "const body = { restart_android: true, base_version: version(latest), ...(target ?")
    src = once(src, "say('درخواست اجرای دوباره ثبت شد؛ دستگاه دارای اجرای فعال همزمان اجرا نمی‌شود.');",
               """say(response.affected_count
        ? numbers.format(response.affected_count) + ' دستگاه در صف راه‌اندازی دوبارهٔ اندروید قرار گرفت. وضعیت مجوز را کنار هر دستگاه ببینید.'
        : 'درخواست تازه ثبت نشد. صف فعلی، وضعیت دستگاه و تخصیص برنامه را بررسی کنید.');""")
    src = once(src, "$('script-run').addEventListener('click', () => rerun());",
               """$('script-run').textContent = 'راه‌اندازی دوبارهٔ اندروید و اجرای اسکریپت روی همه';
    $('script-run').addEventListener('click', () => rerun());""")
    src = once(src, "const run = make('button', 'button secondary compact', 'اجرای دوباره');",
               "const run = make('button', 'button secondary compact', 'راه‌اندازی و اجرا');")
    return src.encode()
