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

## What is NOT proven

- Stage 1 and Stage 2 were each installed over 0.3.3 on one 64-bit phone (Motorola edge 60 stylus, Android 16) and
  opened to the sign-in screen with no crash or library error in the log. That is all that has been tried.
- **R8 can remove code that only runs later.** Sign-in, camera, GPS, notifications, the offline database, reports and
  web views have not been exercised on the shrunk build. Do not distribute Stage 2 until they have been, on a real
  phone. Stage 1 is the lower-risk fallback.
- **No 32-bit phone has run it.** The ARMv7 libraries are in the APK but unverified.
- Nothing was removed from `package.json`: every native dependency is imported somewhere (some by dynamic import).

## Not done, and why

- Compressing the native libraries (`expo.useLegacyPackaging=true`) would shrink the download further, but makes the
  installed app larger and slower to install. It is a trade-off for the owner, not a free win.
- Image optimisation: the images in `assets/` total about 1.9 MB, and resources are 4.5 MB in all. Little to gain.
