این افزونه فایل‌های گرافیکی CPU را از مسیر عادی راه‌اندازی Xenoid روی rootfs متوقف‌شدهٔ هر دستگاه نصب می‌کند. Docker image تنظیم‌شده حفظ می‌شود و هش پچ گرافیکی جدا ثبت می‌شود. داده‌های دستگاه و لمس بومی Xenoid با سازوکار فعلی مدیریت می‌شوند.

در آزمون جداگانهٔ Chrome 158، هر دو نسخهٔ WebGL مقدار بدون پوشش Vendor را `Google Inc. (ARM)` و Renderer را `ANGLE (ARM, Mali-G78, OpenGL ES 3.2)` نشان دادند. مقادیر معمولِ پوشیده‌شده همان `WebKit` و `WebKit WebGL` بودند. رندر با Mesa llvmpipe/Lavapipe روی CPU انجام می‌شود. این نام‌های اندازه‌گیری‌شده، تطابق کامل قابلیت‌ها، extensions، limits یا سرعت با Pixel 6a را ثابت نمی‌کنند. مقایسهٔ Chrome از پیش‌نیاز سازگاری جداگانهٔ شرح‌داده‌شده در پایین استفاده کرد؛ این آزمون Chrome روی تک‌تک دستگاه‌های اصلی انجام نشده است.

بستهٔ source شامل نصب‌کننده، ابزار بازگشت، manifest سورس، آداپتور گرافیک Manager و اصلاح بررسی تنظیم حافظه است. بستهٔ payload شامل ۲۳ فایل گرافیکی است و کتابخانهٔ Bluejay را که اپ‌ها بارگذاری می‌کنند نیز پوشش می‌دهد. هنگام بازتوزیع payload، بستهٔ سورس و مجوزها را نیز همراهش نگه دارید.

اصلاح بررسی حافظه، تنظیم موجود را از طریق mount فقط‌خواندنی بررسی می‌کند تا بایت‌های rootfs اصلی هنگام بازگشت سرد تغییر نکنند. اگر هنوز فایل اولیهٔ تنظیم حافظه موجود باشد، رفتار قبلیِ جایگزینی آن حفظ می‌شود.

میزبان باید از قبل Xenoid Fleet v0.1.54 داشته باشد. روی میزبان تازه، ابتدا نصب‌کنندهٔ اصلی همان نسخه را با `--install-only` اجرا کنید. فرمان‌های زیر Docker image جدید نمی‌سازند.

اگر پنل Fleet فایل‌های Manager را نصب می‌کند، ابتدا اصلاح جداگانهٔ کنترلر را طبق `CONTROLLER-INSTALL.md` روی همان کنترلر اعمال کنید. آرشیو `xenoid-rootfs-graphics-controller.tar.gz` را استخراج کنید و پوشهٔ استخراج‌شده را کامل نگه دارید. این بسته پچ سازگاری SDK را نیز در اتصال‌های بعدی پنل حفظ می‌کند و فایل عمومی SDK کنترلر را روی نسخهٔ پایه نگه می‌دارد. این اصلاح، فایل‌های گرافیکی ثبت‌شده را حفظ می‌کند و درخواست‌های تاریخیِ قبلاً تأییدشده را پس از اصلاح مستقل و تأییدشدهٔ ثبت بوت می‌شناسد؛ خودش سوابق هویت را تغییر نمی‌دهد و کار نیمه‌تمامی را تکمیل‌شده اعلام نمی‌کند. نصاب افزونه روی سرور، دو فایل Manager تأییدشده را خودکار ثبت می‌کند تا اتصال‌های بعدی پنل آن‌ها را حفظ کنند. میزبانی که فقط از CLI استفاده می‌کند و این کنترلر را ندارد، به این مرحله نیاز ندارد.

۱. فایل‌های انتشار و SHA-256 آن‌ها را بررسی کنید. سپس سازگاری سورس نصب‌شده و تمام فایل‌های payload را بسنجید. مقدار جایگزین هش metadata را از همان انتشار بردارید.

```sh
sha256sum --check SHA256SUMS
sudo -H python3 install-addon.py \
  --release-metadata publication-files.json \
  --release-metadata-sha256 METADATA_SHA256_FROM_RELEASE \
  --source-archive xenoid-rootfs-graphics-source.tar.gz \
  --payload-archive xenoid-rootfs-graphics-payload.tar.gz \
  --sdk-archive xenoid-manager-sdk-compat.tar.gz \
  --check
```

۲. همان فرمان را بدون `--check` اجرا کنید. افزونه ابتدا منتظر مرز امن و تأییدشدهٔ worker می‌ماند؛ اگر تراکنش ناتمام یا ناسازگار باشد، پیش از توقف سرویس‌ها نصب را رد می‌کند. سپس سرویس‌هایی را که سورس را می‌خوانند موقتاً متوقف می‌کند، نصب را بررسی می‌کند، دو فایل Manager و سپس پچ سازگاری SDK را با نسخهٔ پشتیبان جدا نصب می‌کند و workerها و timerهای قبلاً فعال را برمی‌گرداند. آزمون‌های یک‌باره از زمان‌بندی عادی timer دوباره اجرا می‌شوند. فرمان راه‌اندازی یا توقف Android اجرا نمی‌کند. اگر نصب پس از توقف سرویس‌ها شکست خورد، همان فرمان پین‌شده را دوباره اجرا کنید تا بازیابی انجام شود. پیش از کار روی میزبان عملیاتی، `INSTALL.md` را بخوانید.

برای اجرای موجودی که پنل و SDK آن را دنبال می‌کنند، فعال‌سازی سرد باید همراه توقف امن، انتقال تأییدشدهٔ شناسهٔ کانتینر و سوابق بوت و تنظیمات، و ادامهٔ همان اجرا انجام شود. مثال‌های مستقل راه‌اندازی زیر برای دستگاهی هستند که اجرای فعالِ تحت پیگیری کنترلر ندارد. نصاب میزبان فقط سورس و payload را نصب می‌کند و خودش مالکیت اجرای Android را منتقل نمی‌کند.

۳. برای دستگاه تازه، همان فرمان‌های فعلی Fleet یا پنل را به کار ببرید. برای دستگاه موجود، ابزار بازگشت را از آرشیو source استخراج کنید، نقطهٔ بازگشت بسازید و راه‌اندازی معمول را اجرا کنید. برای دستگاه دیگر، شمارهٔ `1` و نام `phone-1` را هماهنگ عوض کنید. برای چند دستگاه، از صف فعلی پنل استفاده کنید یا روی هر سرور دستگاه‌ها را نوبتی فعال کنید. سرورهای مختلف می‌توانند مستقل کار کنند.

```sh
mkdir addon
tar -xzf xenoid-rootfs-graphics-source.tar.gz -C addon
sudo -H python3 addon/rollback-instance.py \
  --upstream /opt/xenoid-fleet/upstream --instance phone-1 --checkpoint
sudo -H xenoid-fleet run 1 -- up --skip-build
sudo -H xenoid-fleet graphics status 1
sudo -H xenoid-fleet run 1 -- doctor --require-runtime
```

۴. فرمان بازگشت همان دستگاه به این صورت است.

```sh
sudo -H python3 addon/rollback-instance.py \
  --upstream /opt/xenoid-fleet/upstream --instance phone-1
```

بازگشت inode اصلی rootfs را برمی‌گرداند و پچ را برای همان دستگاه غیرفعال نگه می‌دارد. descriptor میزبان برای دستگاه‌های دیگر و ساخت دستگاه تازه باقی می‌ماند. نصب دوبارهٔ افزونه را با همین نصب‌کننده انجام دهید؛ نصب‌کنندهٔ نسخهٔ پایه مسیر به‌روزرسانی افزونه نیست.

فقط اگر پس از بازگشت می‌خواهید پچ را دوباره اعمال کنید، آن دستگاه را پیش از راه‌اندازی معمول صریحاً فعال کنید. نصب دوبارهٔ افزونه، نشانگر غیرفعال بودن دستگاه را حفظ می‌کند. دستگاه‌های تازه با UUID جدید خودکار پچ را فعال می‌کنند و به این مرحله نیاز ندارند. برای `phone-1` با همان ابزار بازگشت استخراج‌شده در مرحلهٔ ۳ اجرا کنید:

```sh
sudo -H python3 addon/rollback-instance.py \
  --upstream /opt/xenoid-fleet/upstream --instance phone-1 --checkpoint
sudo -H python3 -B - <<'PY'
import json
import os
import sys
from pathlib import Path

root = Path("/opt/xenoid-fleet/upstream")
os.chdir(root)
sys.path.insert(0, str(root / "src"))
from xenoid.backend import RuntimeManager
from xenoid.config import resolve_instance
from xenoid.graphics_patch import enable

context, config, lease = resolve_instance(
    "phone-1", project_root=root, migrate_legacy=False
)
manager = RuntimeManager(context, config, lease)
with manager.instance_operation_lock():
    result = enable(root, context.state_root / "graphics-patch")
if result.get("enabled") is not True:
    raise SystemExit("Graphics payload is not installed")
print(json.dumps(result))
PY
sudo -H xenoid-fleet run 1 -- up --skip-build
sudo -H xenoid-fleet graphics status 1
sudo -H xenoid-fleet run 1 -- doctor --require-runtime
```

برای دستگاه دیگر، `phone-1` و شمارهٔ `1` در فرمان‌های Fleet را هماهنگ تغییر دهید. فرمان پایتون ابتدا payload را بررسی می‌کند و انتخاب همان دستگاه را زیر قفل فعلی instance فعال می‌کند؛ سپس راه‌اندازی معمول پچ را اعمال می‌کند.

محدودهٔ اندازه‌گیری و هش دقیق سورس و payload در `same-image-graphics-validation.json` آمده است. کامل بودن گزارش Doctor معمولی و پاس شدن Doctor با گزینهٔ `--full` جداگانه ثبت می‌شوند. تطابق کامل با Pixel 6a ادعا نمی‌شود.

Doctor پایه برای بررسی مشخصات پروفایل ۱۰ ثانیه مهلت می‌دهد. در یکی از محیط‌های CPU، خواندن کامل مشخصاتِ منطبق بیشتر طول کشید. سیاست جداگانه و ثبت‌شدهٔ آزمون ناوگان، فقط مهلت همان بررسی را تا ۳۰ ثانیه افزایش می‌دهد؛ سقف کلی ۳۰۰ ثانیه و هر ۴۱ معیار قبولی حفظ می‌شوند. این سیاست فایل‌های Doctor پایه را تغییر نمی‌دهد. سیاست زمان‌بندی در پروندهٔ جداگانهٔ آزمون ثبت می‌شود و JSON بومی Doctor قالب قبلی را دارد.

برای تکرار همین سیاست زمان‌بندی، دو فایل اختیاری `cpu-doctor.py` و `diagnostic_cold_profile_budget.py` را از همین انتشار افزونه بگیرید، کنار هم نگه دارید و هش آن‌ها را با `SHA256SUMS` بررسی کنید. سپس اجرا کنید:

```sh
sudo -H python3 cpu-doctor.py --project-root /path/to/xenoid --instance phone-1
```

مسیر پروژه و نام instance را با نصب موجود خود جایگزین کنید. این فرمان جداگانه، Doctor معمولی اصلی را با `--require-runtime` اجرا می‌کند؛ دستگاهی را راه‌اندازی یا تعمیر نمی‌کند و فایلی نصب نمی‌کند. سورس خارج از هش‌های دقیقِ آزموده‌شده رد می‌شود. قالب خروجی `dev.xenoid.cpu-doctor/v1` است: بخش `doctor` همان گزارش اصلی است و بخش `diagnosticPolicy` زمان‌بندی، هش سورس‌ها و هش گزارش اصلی را ثبت می‌کند. کد خروج و معیارهای ناموفق Doctor اصلی حفظ می‌شوند. این فرمان `--full` را اجرا نمی‌کند و CLI پیش‌فرض را تغییر نمی‌دهد.

مقایسهٔ Chrome 158 از پیش‌نیاز سازگاری موجودِ libcutils در هر دو محیط ایزولهٔ نسخهٔ اصلی و پچ‌شده استفاده می‌کند. این پیش‌نیاز جزو payload گرافیکی ۲۳ فایلی نیست و این آزمون گرافیکی آن را روی دستگاه‌های عملیاتی اعمال نکرده است.
