# Lower-load panel screenshots

This controller update reduces the size and frequency of panel screenshots. It preserves PNG downloads, device identity checks, timeouts, image age checks, and pause-on-hidden-page behavior.

| Capture | New maximum edge | Refresh interval |
| --- | --- | --- |
| Fleet grid | 320 pixels | 10 seconds per device |
| Device screenshot or live dialog | 480 pixels | 5 seconds while live mode is enabled |

Capture work is serial within each host batch. The browser and controller allow up to four concurrent batches or screenshots. The previous official grid produced up to 640 pixels and the browser requested images every five seconds. The former device dialog used full-resolution device-side PNG output and refreshed every 2.5 seconds.

The raw Android frame is still captured at the device's current resolution. The host samples that frame before PNG compression. Moving single-screenshot PNG compression to the host avoids compressing a full-resolution PNG in Android. Lower polling frequency reduces device capture work. This update changes no display dimensions, DPI, renderer, APK, or device profile.

## Build and apply

The builder accepts the reviewed controller snapshot and verifies all inputs. Supply a directory containing these files from the same running panel release.

- `controller.py`
- `preview_capture.py`
- `preview_remote.py`
- `live_preview.py`
- `static/index.html`
- `static/live-app-2ba4226b807627b2.js`
- `static/live-grid-2bf8528644e9426a.js`

```sh
python3 -B addons/light-preview/build.py /path/to/panel-source /path/to/bundle
```

Copy the generated bundle to a private directory on the controller. After active controller jobs finish, run the deployment tool as root.

```sh
python3 -IB /path/to/bundle/deploy.py check
python3 -IB /path/to/bundle/deploy.py apply
python3 -IB /path/to/bundle/deploy.py check
```

The update restarts the controller service. Existing Android instances remain running. Refresh open panel tabs to load the new versioned browser assets. The saved source files can be restored using the same bundle.

```sh
python3 -IB /path/to/bundle/deploy.py rollback
```

## Checks

```sh
python3 -B -m unittest discover -s tests -p 'test_light_preview*.py'
```

The tests cover raw formats, image dimensions, pixel sampling, invalid frames, serial capture, single-image output, scheduler limits, hidden tabs, stale responses, deployment and rollback. Scheduler tests use Node.js when it is available.
