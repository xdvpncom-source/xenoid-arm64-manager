# VPN cycle outcomes and retries

[The shared QA cycle](current-vpn-cycle.py) gives each app attempt 300 seconds.
One process handles one attempt. The clock includes setup, app launch, UI and
route checks, cleanup and any short retry pause. An early failure pauses for
at most 15 seconds within the same budget. A timeout requests an immediate
fresh iteration with exit code 75. There is no additional scheduled interval.

Keep the panel's terminal timeout at zero for this script. The pinned worker
marks the entire run failed on a host timeout. The script uses a process timer
so a blocked read or sleep can instead return a retryable result. On expiry
the script sends no further device commands. The next iteration checks the
assignment and closes any surviving app before reopening it. The supervisor
drains outstanding device requests before accepting another iteration.

## Reading the result

The panel repeats completed iterations. To measure VPN availability, count
the online and offline outcomes separately. A completed iteration alone
does not establish connectivity.

| Result | Evidence | Next step |
| --- | --- | --- |
| Online | `QA cycle completed successfully` | Continue with the next iteration after any selected maintenance. |
| App completed without a VPN | `outcome=offline vpn=unavailable cleanup=confirmed` | Skip native maintenance and start another app attempt. |
| Android authorization required | `QA blocked` at VPN preflight and exit 78 | The run ends before launch. Check Android consent for the assigned app and user before starting a new run. |
| Failed | A failed attempt or deadline event with retry exit 75 | Keep the failure visible and restart the attempt. |

The SDK must identify the assigned package's connected default VPN route
for an online result. A running service or a permission grant is insufficient.
An app that never obtains a VPN can finish its ordinary UI checks. Offline
completion requires three explicit negative replies for the assigned package,
one at the end of the dwell and two before cleanup, normally ten seconds
apart. The script checks the assigned Android user's package UID and reads
the current networks independently. A connected ordinary network must be
visible and no VPN may be present. The offline result is recorded only
after successful cleanup and the app crash check.

The workflow keeps the original permission, foreground and post-HOME checks.
Lost connections and inconclusive readings can still recover for up to
45 seconds. A late positive result gets up to 15 seconds for a fresh
foreground and route check. The same 300-second deadline applies throughout.
A missing UID, an unreadable network list or an ambiguous reply cannot
establish offline completion. App crashes, command failures, cleanup failures
and timeouts still request a fresh attempt. No probe replays Connect.
These checks do not test a particular DNS provider or outside service.

Native maintenance after a verified online attempt is separate. Its durable
transaction must finish or resume under the original operation key. Interrupting
it could repeat an already committed action. After commit, display restoration
has its own bounded wait. Host startup, device readiness and recovery of pending
transactions can extend the time between app starts.

Run the offline route and scheduling tests from the checkout root.

```sh
PYTHONPATH=tests:qa python3 -B -m unittest test_route_recheck test_cycle_vpn_outage test_cycle_offline
```
