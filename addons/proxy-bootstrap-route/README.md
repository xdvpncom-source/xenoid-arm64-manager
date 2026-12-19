# Public bootstrap-list routing

Foxi reads its public server-list domains from `raw.githubusercontent.com`. The existing `github.com` routing exception does not cover that hostname. This root-only add-on adds one exact `raw.githubusercontent.com` exception through the installed native routing helper. The native engine gives that exception both a direct route and its existing direct DNS policy. TLS verification remains enabled.

The host policy is shared by devices on that host. Existing exceptions, their order, custom choices and the failure policy are preserved. An existing exact hostname or covering parent-domain exception makes the amendment a no-op. Configure uses the native normalizer and atomic writer. Reconciliation uses its ordinary ownership, source, container, image, data and routing checks.

Run the check on a managed host before applying to explicitly selected devices.

```sh
sudo bash install.sh --check
sudo bash install.sh --apply --device phone-6 --timeout 180
sudo bash install.sh --apply --device phone-1 --device phone-2 --timeout 180
```

Check reads the current policy and calls native `show`. It performs no network mutation or reconciliation. The native helper and wrapper may create their ordinary private lock files. Apply requires at least one device. It never expands the selection to every registered device. Other devices can adopt the shared host policy during later native reconvergence.

Before a changed policy is configured, its exact previous bytes are saved in a dated root-only file under `/var/backups/xenoid-proxy-bootstrap-route`. Policy readbacks surround native reconciliation. A failed reconciliation retains the configured policy and reports the native error together with the backup and partial results. After investigating the failure, repeat apply for the selected devices. An already configured amendment creates no new backup. The wrapper serializes its own invocations and detects an observed concurrent policy change. Perform administrative routing changes sequentially because the native configure command has no compare-and-swap argument.

The helper must match the reviewed SHA-256 in `install.py`. Unknown helper code or unsafe policy ownership is rejected. The application, loop, Android system DNS servers, proxy source, selected upstream node, UDP setting, IPv6 setting and failure policy retain their existing values. Native reconciliation may briefly quarantine a selected device's underlay while applying the route.

`ok` from native reconciliation proves the local policy and owner-bound routing state. With the existing `retry_proxy` failure policy, `native_proxy_verified` can remain false while the upstream is unknown or retrying. The wrapper preserves those fields. Verify the app's public-list fetch and actual VPN connectivity before treating the rollout as healthy.

Run the offline regression tests from this directory.

```sh
python3 -B -m unittest discover -s . -p 'test_*.py' -v
```
