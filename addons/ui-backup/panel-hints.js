  // Only describe the latest visible event for this run. Keep server detail,
  // state badges and run controls unchanged. Never render event text as HTML.
  function preferenceHints(assignments, events) {
    const fields = ['host_id', 'device_id', 'script_id', 'version', 'iteration'];
    function runKey(row) {
      if (typeof row?.run_id !== 'string' || !row.run_id || fields.some((field) =>
        !Number.isSafeInteger(row[field]) || row[field] < (field === 'iteration' ? 0 : 1))) return null;
      return JSON.stringify([row.run_id, ...fields.map((field) => row[field])]);
    }
    const latest = new Map();
    for (const event of events) {
      const key = runKey(event);
      if (!key || !Number.isSafeInteger(event.id) || event.id < 1) continue;
      const previous = latest.get(key);
      if (!previous || previous.id < event.id) latest.set(key, event);
    }
    return assignments.map((row) => {
      if (row?.state !== 'waiting' || row.detail) return '';
      const event = latest.get(runKey(row));
      if (event?.level !== 'warning') return '';
      switch (event.message) {
        case 'Official regeneration pending: ui_preferences_baseline_binding_or_digest_changed':
          return 'نسخهٔ پشتیبان تنظیمات رابط کاربری با مشخصات دستگاه یا محتوای ثبت‌شده مطابقت ندارد.';
        case 'Official regeneration pending: ui_preferences_native_baseline_binding_or_digest_changed':
          return 'اعتبار نسخهٔ پشتیبان تنظیمات منطقه تأیید نشد.';
        case 'Official regeneration pending: profile_native_display_geometry_pending':
          return 'ابعاد نمایشگر هنوز تأیید نشده است.';
        default:
          return '';
      }
    });
  }
