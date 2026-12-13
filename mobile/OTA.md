# Over-the-air updates

JavaScript changes (screens, layout, logic) can reach phones that already have the app installed, with no
new APK. Native changes still need a new build. This is how it is set up and how to use it.

## What can and cannot be sent over the air

| Change | Over the air? |
|---|---|
| Screens, layout, styles, logic in `src/` | Yes |
| Layer's fields, labels, icons, tabs, reports, permissions | Not needed: the server describes these, so they change with no update and no build |
| A new native library, a new permission, a new Expo SDK, a change to `app.json` plugins | **No - build a new APK** |

If in doubt: did you run `npx expo install <something>` or touch `app.json` plugins or permissions? Then it is
a new build.

## How it fits with the existing sideload update

The app already asks the server at launch whether a newer *APK* exists (`UpdateGate`). That stays, for native
releases. Over-the-air updates are separate: they replace the JavaScript inside the APK that is installed.
A phone downloads a published update in the background (at launch, and when the app comes back to the front
after 30 minutes or more), then shows "Update ready - Restart now" (`OtaGate`). The restart is mandatory: there
is no "Later" and Back does not close it. Anything typed on a form and not saved is lost, so publish at a quiet
time of day.

## One-time setup (done once, on a machine that builds the app)

1. The code and config are already in the repo: `expo-updates`, `updates` and `runtimeVersion` in `app.json`.
2. **Build a new APK once.** Phones only receive updates if the installed build contains the update library, so
   the first build after this change has to go out the normal way (Gradle release + the server's APK update).
   Builds made before this cannot receive updates.
3. Sign in to Expo as the project owner (`akash17s`): `npx eas-cli login`.

## Publishing an update

```bash
cd mobile
npm test && npx tsc --noEmit            # never publish what does not pass
npx eas-cli update --channel production --message "What changed"
```

Phones on the **same app version** (`version` in `app.json`; the runtime version follows it) pick it up.

- **Bump `version` and `versionCode` for every new APK** (you already do). A new version starts a new update
  stream, so a JavaScript update written for new native code never reaches an older APK that lacks it.
- Check what is live: `npx eas-cli update:list --branch production`.
- **Roll back** a bad update: publish the last good commit again, or
  `npx eas-cli update:republish --channel production --group <group id of the good update>`.

## Testing an update safely

Publish to a different channel and build a preview APK that asks for it (`expo-channel-name` header), or use
`--channel preview` with an `eas.json` `preview` build. Do not test on `production`.

## Security

An update is code that runs on every phone, so whoever can publish to the channel controls the app.
Keep the Expo account on two-factor sign-in and share publish access with as few people as possible. Expo
also offers code signing for updates (the phone refuses code not signed with your private key); it is worth
turning on, but check Expo's current plan limits first. Not enabled here.

## What does not work

- Expo Go, development builds and `expo start` ignore updates (they load code from your computer instead).
- Without a signal nothing downloads; the phone keeps running the version it has.
