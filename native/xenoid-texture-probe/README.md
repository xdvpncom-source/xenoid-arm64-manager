# Offscreen GLES 3 texture precision probe

Use this probe to compare bilinear texture sampling across two Android graphics configurations. It draws synthetic pixels into a private framebuffer and compares the readback with an integer CPU calculation. It needs no visible Android window, app, or screen capture.

## Build for Android ARM64

Run the following in the directory containing `main.c`. Set `ANDROID_NDK_HOME` to Android NDK 27.2.12479018. The example uses the macOS host toolchain. On Linux x86-64, use `linux-x86_64` for `host`.

```bash
host=darwin-x86_64
toolchain="$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/$host/bin"
"$toolchain/aarch64-linux-android33-clang" -std=c11 -O2 -Wall -Wextra -Werror \
  main.c -o texture_probe -lEGL -lGLESv3 -lm
```

## Run on a local QA device

Choose an ARM64 Android 13 or later test device with GLES 3 and an EGL pbuffer configuration. Set `ANDROID_SERIAL` to its serial from `adb devices`. This Bash example uses a temporary executable on that device and removes it on exit.

```bash
(
  set -eu
  qa_adb() { adb -s "${ANDROID_SERIAL:?Select a local QA device}" "$@"; }
  probe=$(qa_adb shell -T 'mktemp /data/local/tmp/texture_probe.XXXXXXXX')
  trap 'qa_adb shell -T rm -f "$probe" >/dev/null' EXIT
  qa_adb push ./texture_probe "$probe" >&2
  qa_adb shell -T chmod 700 "$probe"
  qa_adb shell -T "$probe"
)
```

Run the same executable several times per configuration, starting a fresh process each time. Keep the device, driver build, and other settings fixed. Repeat the baseline after restoring the original configuration. A fresh process can still use an existing disk shader cache. The probe leaves driver settings and caches under system control.

## What the probe measures

A fixed seed generates one 31 × 23 RGBA8 texture. Eight draws use different offsets, with sample coordinates expressed in multiples of 1/2048 texel from the first texel center. All four neighboring texels stay inside the texture. Both filters use `GL_LINEAR` at level zero. The test samples under magnification and disables blending and dithering.

A 1 × 1 EGL pbuffer supports the context. The actual target is an 80 × 64 single-sample RGBA8 renderbuffer. The CPU reference combines four texel values using exact integer weights and rounds once, with ties rounded up. The comparison covers 40,960 pixels and 163,840 channels, including alpha.

## Interpret the JSON

The probe writes one JSON object to stdout. Exit code zero and `ok=true` mean the graphics operations and cleanup completed. The probe applies no numerical pass threshold. On a detected failure it exits nonzero and reports `stage`, `egl_error`, and `gl_error`.

| Field | Meaning |
| --- | --- |
| `reference_fnv1a64` | CPU reference checksum. This source should produce `3e0102d65308d21d`. |
| `fnv1a64` | Checksum of the RGBA bytes in frame and readback order. |
| `max_error` | Largest absolute difference in any 8-bit channel, in units of one code value. |
| `mean_pixel_max_error` | Mean of the largest channel difference at each pixel. |
| `pixels_with_error` | Pixels with any differing channel. |
| `mean_channel_error` | Mean absolute difference over all channels. |
| `channels_with_error`, `channels_over_1` | Channels differing by at least one or by more than one code value, respectively. |

Check the CPU checksum first. Compare error magnitudes and counts alongside the readback checksum. A different checksum alone says nothing about which result is closer to the reference.

## Limits

`GL_LINEAR` filtering and framebuffer conversion can differ from the CPU reference through coordinate precision, interpolation precision, and rounding. Small discrepancies alone do not establish a driver defect. Matching bytes also cannot identify the active sampler implementation or prove a requested option took effect.

The test covers a single uncompressed texture format and an interior sampling pattern. It does not evaluate mipmaps, wrap boundaries, Vulkan, window presentation, frame rate, or application responsiveness. Eight frames bound the workload. Use an external timeout if the QA harness needs a wall-clock limit.
