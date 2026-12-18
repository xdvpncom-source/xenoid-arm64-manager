# Recovery for repeating Android QA runs

The companion runs on the controller as its existing service account. It checks the current shared assignment once a minute, after the previous check has exited. It admits only the reviewed workflow from `examples/current-vpn-cycle.py` and the installed panel and SDK hashes in the source. It uses the panel's authenticated, pinned connection and never starts unassigned devices.

* A failed location read is eligible only before app work. Two independent complete reads must match under native ownership. Both must validate the live daemon, runtime epoch, stored profile and radio file.
* A failed UI reader cleanup is eligible only directly after the 300-second timeout. The old service and process group must be empty and both scans must find no reader in the owned PID namespace. Recovery never removes an unverified directory or signals an orphan.
* For these two terminal errors the panel queues a new run. The old failure remains visible. The new job must have the same script, APK, timing, execution options, device and container. A third failure within the hour defers another retry. Stopped, disabled and finite runs are excluded.
* A Play Store ANR can block an otherwise compatible runtime for the rest of the Android boot. Only an aged, pre-journal receipt for a closed app with a confirmed Play Store ANR and no other failed Google checks permits one normal Android userspace restart. A durable per-attempt claim precedes the request. A lost response cannot authorize another restart. Native readiness and the original worker still decide whether the transaction can continue.

* Android can retain a sleep token for display 0 while the display is on, the system is awake and both lock policies report unrestricted input. After three consecutive failed foreground checks with missing UI XML, the companion checks twice for the same token aged at least ten minutes. It can restart Android userspace only between iterations, with no pending native changes or receipts. Actual screen locks, missing evidence and a changed assignment block recovery. Each token gets one attempt, with an hour between attempts per device. A new runtime epoch, healthy daemon and matching resumed and focused activity are required to report recovery. This does not unlock the screen or reset app identifiers.

## Deployment

Deploy the matching `qa/qa_ui_reader.py` to the panel and managed hosts through the QA update procedure first. On an existing compatible controller run `sudo bash install.sh` from this directory. The script installs only the companion and its systemd units. The panel stages its updated reader on new worker connections. Running workers must load the new reader between iterations.

Run `python3 -B -m unittest` in this directory for offline tests. On the controller, `journalctl -u xenoid-qa-recovery.service` shows decisions. To disable new checks use `systemctl disable --now xenoid-qa-recovery.timer` and let an in-flight check finish. Runtime pins must be reviewed on upgrades. A changed pin stops recovery for the affected component.
