# Host log retention

This root-only add-on repairs skipped host log rotation on the audited Ubuntu fleet. The host exposes a discharging battery, which makes the distribution's `ConditionACPower=true` skip `logrotate.service` even though its daily timer fires. A service drop-in clears that condition. Android battery state, applications, device workers and loop sources are unchanged.

The existing six-file rsyslog stanza changes to daily rotation with an additional 128 MiB size threshold. The timer checks hourly. Up to 28 compressed rotations are retained for each log. The original file list, shared rsyslog reopen hook and inherited `create` behavior remain in place. Immediate compression also compresses the first large rotated authentication log. At high log volume, the 28-file limit may represent less than 28 days.

Journald is configured with `SystemMaxUse=512M` and `SystemKeepFree=2G`. Apply rotates the journal and vacuums archived journal files to 512 MiB. Active journal files also count towards usage, so measured usage can temporarily exceed that amount. This permanently removes older journal records. Authentication and syslog history are retained through the configured compressed rotations.

## Run on a managed host

```sh
sudo bash install.sh --check
sudo bash install.sh --apply
```

Check reads configuration and runs `logrotate --debug` with a null state file. It validates the replacement through a temporary regular file with mode 0600 in a private 0700 directory, then removes both automatically. The parser must report considering all six expected logs. Check performs no rotation or persistent configuration changes. Unknown rsyslog paths, hooks, directives or existing content at this add-on's drop-in paths are rejected. Symlinks and configuration writable by non-root users are rejected.

Apply saves existing configuration and file modes under a dated private directory in `/var/backups/xenoid-host-log-retention`. It validates the replacement before publication, writes configuration atomically, validates the complete include tree, reloads systemd, restarts journald and enables the hourly timer. Configuration activation failures restore the prior files. After successful activation it performs native journal retention and normal log rotation, without forcing a second rotation. A maintenance failure leaves the new retention configuration installed and reports failure, so an operator can inspect the native services before retrying. Existing log rotations and journal vacuuming cannot be undone by restoring configuration.

Reapplying the same policy creates no new configuration backup. Run `python3 -B -m unittest discover -s .` from this directory for the offline regression tests.
