# Model RAM report

The optional host command reads the nominal RAM from each saved Xenoid profile.
The default Bluejay profile declares 6 GiB. The result is independent of host
RAM, the container's memory cap and Android's live memory APIs. It does not
change any of these values.

## Install on a managed Linux host

From a trusted checkout of this repository, use Python 3.10 or later.
The installer verifies the original Fleet launcher and the report source.
It installs only `/usr/local/bin/xenoid-model-ram`. The base installer and
the Android guest do not need to be rerun. This command is separate from
the standard graphics installer.

```bash
cd addons/model-ram
sudo -H /usr/bin/python3 -I -B install.py --check
sudo -H /usr/bin/python3 -I -B install.py --install
sudo -H /usr/bin/python3 -I -B install.py --status
sudo -H xenoid-model-ram configured
sudo -H xenoid-model-ram 1,3 --json
```

The report matches numeric devices in the root-managed Xenoid registry with
their saved configurations. It checks that `totalBytes` and `totalKiB` agree.
The JSON field `model_ram_bytes` is the nominal value in bytes. No identifiers
other than the local numeric device IDs are included.

- `configured` lists devices with an instance directory and identifies missing
  directories in `unconfigured_ids`. Invalid or missing configuration files
  inside existing directories still cause an error.
- `all` requires a readable profile for every registered numeric device.
- A single numeric ID or a comma-separated selection requires every requested
  device to be registered and readable.

Exit 0 means at least one device was checked and every selected profile
was readable and consistent. Exit 1 indicates an empty or incomplete report.
Exit 2 indicates invalid arguments or a registry error.

## Remove

Use the same checkout. Removal verifies that the installed file still has
the expected contents, ownership and mode. A conflicting file is left intact.

```bash
sudo -H /usr/bin/python3 -I -B install.py --rollback
```
