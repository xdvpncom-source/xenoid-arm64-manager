# APK installer package

For the official controller installed on 2026-12-20, this patch sets the recorded
installer to `com.android.vending` after each verified APK installation through
the panel. It reads back that exact package's installer before accepting success.
It preserves the existing native installation command and APK verification.

The patch changes only `upstream_panel.py` and saves its original beside it.
No Android build or device restart is needed. It affects future installations;
existing apps are left alone. An unrecognized controller module is rejected.

Run on the controller after current APK deployments finish:

```sh
python3 -IB deploy.py check
python3 -IB deploy.py apply
systemctl restart xenoid-fleet-control.service
python3 -IB deploy.py check
```

To restore the saved installer behavior:

```sh
python3 -IB deploy.py rollback
systemctl restart xenoid-fleet-control.service
```
