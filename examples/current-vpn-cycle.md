# VPN cycle retry behavior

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

A running VPN service or a permission grant alone cannot satisfy the final
check. The SDK must confirm a connected route owned by the assigned package.
If the initial sample misses the route, the cycle allows up to 45 seconds for
read-only probes. A late positive result gets up to 15 seconds for a fresh
foreground and route check. Both are subject to the same overall deadline.
A timeout or an unavailable route remains a failed attempt.

Native maintenance after a successful app attempt is separate. Its durable
transaction must finish or resume under the original operation key. Interrupting
it could repeat an already committed action. After commit, display restoration
has its own bounded wait. Host startup, device readiness and recovery of pending
transactions can extend the time between app starts.

Run the offline route and scheduling tests from the checkout root.

```sh
PYTHONPATH=tests:qa python3 -B -m unittest test_route_recheck test_cycle_vpn_outage
```
