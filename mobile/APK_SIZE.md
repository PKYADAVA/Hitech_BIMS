# APK size report (0.3.4 work, workstream A)

All figures below are measured from APKs that were actually built (6-Dec-2026), not estimated. Sizes are the APK's
compressed contents, as `aapt` and `apksigner` report them.

## Result

| Build | APK size | vs baseline |
|---|---|---|
| 0.3.3 baseline (tag mobile-0.3.3-baseline, 584925c2) | 82.5 MB | |
| Stage 1: ARM only (armeabi-v7a + arm64-v8a), shrinker off | 47.8 MB | -42% |
| Stage 2: Stage 1 + R8 code shrinking + resource shrinking | 41.0 MB | -50% |

Still ONE universal APK: no ABI splits. Signed with the existing release key (SHA-256 aab5744f...40b9).

## Where the bytes were

| Part | Baseline | Stage 1 | Stage 2 |
|---|---|---|---|
| Native libraries | 62.2 MB | 27.8 MB | 27.8 MB |
| Code (DEX) | 10.5 MB | 10.5 MB | 4.0 MB |
| Resources | 4.7 MB | 4.7 MB | 4.5 MB |
| JavaScript bundle | 3.0 MB | 3.0 MB | 3.0 MB |
| Other | 1.4 MB | 1.4 MB | 1.4 MB |

The baseline carried four architectures. x86 (17.5 MB) and x86_64 (16.9 MB) are emulator-only; no phone needs them.
Dropping them is the whole of Stage 1. R8 is the whole of Stage 2.

## How it is set

`plugins/withSizeOptimisation.js`, listed in `app.json`. `android/` is generated and gitignored, so the plugin
re-applies the settings on every `expo prebuild`.

- To change the architectures: the plugin's `architectures` option.
- The shrinker (R8) is committed **off** (`"minify": false` in `app.json`) until the shrunk build has passed a real-phone
  regression. Set it to `true` to produce the Stage 2 size; set it back to `false` to isolate a shrinker fault.
- For an emulator build: `-PreactNativeArchitectures=x86_64` on the Gradle command line. Do not ship it.

## 0.4.1 (16-Dec-2026): 56 MB to 29.5 MB

Route recording and the selfie camera took the first 0.4.1 build to 56 MB (0.3.5 was 46 MB). Two changes bring it to
29.5 MB, still one universal ARM APK signed with the same key:

| Part of the smaller APK | Size |
|---|---|
| Native libraries, arm64 (compressed) | 5.5 MB |
| Native libraries, ARMv7 (compressed) | 4.8 MB |
| Code (DEX) | 11.0 MB |
| JavaScript bundle | 3.4 MB |
| Other | 4.6 MB |

- **Compressed native libraries** (`expo.useLegacyPackaging=true`, set by `plugins/withSizeOptimisation.js`). The
  trade-off below was accepted: the app takes a little more room once installed (76.0 MB against 73.7 MB for 0.3.5,
  measured on an emulator).
- **Unused parts left out** (`plugins/withoutUnusedParts.js`): the ML Kit barcode reader that comes with `expo-camera`
  (nothing in BIMS scans a code; `expo-camera` checks for it before using it) and the post-quantum tables in Bouncy
  Castle (used by nothing in the app). If a screen ever needs to scan a barcode or QR code, remove the first exclusion.

No app feature was removed. The shrinker (R8) is still off.

## What is NOT proven

- Stage 1 and Stage 2 were each installed over 0.3.3 on one 64-bit phone (Motorola edge 60 stylus, Android 16) and
  opened to the sign-in screen with no crash or library error in the log. That is all that has been tried.
- **R8 can remove code that only runs later.** Sign-in, camera, GPS, notifications, the offline database, reports and
  web views have not been exercised on the shrunk build. Do not distribute Stage 2 until they have been, on a real
  phone. Stage 1 is the lower-risk fallback.
- **No 32-bit phone has run it.** The ARMv7 libraries are in the APK but unverified.
- Nothing was removed from `package.json`: every native dependency is imported somewhere (some by dynamic import).

## Not done, and why

- Compressing the native libraries was left undone here; it was switched on for 0.4.1 (see above).
- Image optimisation: the images in `assets/` total about 1.9 MB, and resources are 4.5 MB in all. Little to gain.
