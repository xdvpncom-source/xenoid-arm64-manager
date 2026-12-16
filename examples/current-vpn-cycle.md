# VPN cycle retry behavior

[The shared QA cycle](current-vpn-cycle.py) uses a zero base interval. The panel
starts a fresh process for each attempt. A route check succeeds only when the
SDK confirms the assigned package's connected VPN route without retrying.
A running service or a permission grant alone cannot satisfy that check.

If the final check initially misses the route, the cycle spends up to
45 seconds on read-only probes. A route detected within that time gets
a separate 15-second window to confirm the foreground app and read the
route again. A conflicting window or user fails the check. The check never
sends additional Connect input.

## When the route is unavailable

After cleanup, an unconfirmed final route requests another iteration with
exit code 75. The attempt remains a failure. The scheduler stores a randomized
interval and a deadline for that run, so a worker restarting during the wait
can honor the remaining delay.

| Consecutive final route failures | Delay before the next attempt |
| --- | --- |
| 1 | 45–60 seconds |
| 2 | 90–120 seconds |
| 3 | 180–225 seconds |
| 4 or more | 240–300 seconds |

The next process consumes the previous delay and restores the normal interval
before opening the app. A successful cycle or an unrelated fault ends the
streak. A new assignment starts at the first stage. Earlier readiness and
foreground failures keep their existing error handling. The workflow does
not infer a DNS outage from a missing route or change the device resolver.

Use this schedule only with the script's zero base interval. For a custom
nonzero interval, set it in the script's literal `RUN_SETTINGS` before
launch. A runtime override in the ranges above is indistinguishable from a
previous delay. The ordinary 15-second error wait remains the fallback if
the SDK cannot acknowledge the new retry interval.

Run the offline route and scheduling tests from the checkout root.

```sh
PYTHONPATH=tests:qa python3 -B -m unittest test_route_recheck test_cycle_vpn_outage
```
