# APK installation mode

This add-on adds **فقط نصب اصلی، بدون بازیابی** to the panel's APK library.
Check it to use the existing native installer for that deployment and report
its errors directly. The option applies to both explicit device selection and
percentage targeting. Each queued installation keeps its own boolean value.

The checkbox starts unchecked. Existing callers that omit `allow_recovery`
keep the current recovery behavior. With the checkbox checked, preparation
errors and native installer errors propagate without the recovery helper.
An installer timeout can still complete on Android after its response expires.
This option does not cancel an install already submitted to Android.

The native installer, installer metadata, APK contents, device loop source and
existing APK bindings are unchanged. This option does not establish a Google
Play download or license. It does not initiate a device installation itself.

## Deploy

Deploy after the existing [APK recovery add-on](../apk-recovery/README.md) on the
reviewed controller release. The deployment checks byte hashes, saves originals
and publishes versioned JavaScript and Python modules. It restarts the central
web and controller services. Existing Android workers keep running and the
controller resumes tracking them. Active controller jobs must finish first.
No device loop is stopped and no device application is installed by deployment.

Use the controller virtual environment on a root-owned staged checkout.

```sh
cd addons/apk-install-mode
sha256sum --check SHA256SUMS
python=/opt/xenoid-fleet-panel/current/venv/bin/python
sudo "$python" -IB "$PWD/deploy.py" check
sudo "$python" -IB "$PWD/deploy.py" apply
sudo "$python" -IB "$PWD/deploy.py" check
```

Reload the panel, select the desired devices, open **نصب برنامه**, check
**فقط نصب اصلی، بدون بازیابی** and submit **نصب روی انتخاب‌شده‌ها** for the
desired APK. Verify the selected-device count before submission.

The API accepts `allow_recovery` as a JSON boolean together with exactly one
target selector. It defaults to `true`. A native-only request uses `false`.

```json
{
  "targets": [{"host_id": 1, "device_ids": [1]}],
  "allow_recovery": false
}
```

The deployment can restore the reviewed original files with its rollback action.

```sh
sudo "$python" -IB "$PWD/deploy.py" rollback
```

## Verification

The offline routing and request tests require no Android or SSH connection.

```sh
python3 -B -m unittest discover -s tests -p 'test_apk_install_mode*.py' -v
```
