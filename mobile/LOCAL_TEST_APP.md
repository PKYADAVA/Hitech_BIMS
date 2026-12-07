# Local test app ("BIMS Local")

A second copy of the app that talks to a server on your own PC. It installs **beside** the production app, never
over it, so the app your users run is untouched and local test entries never reach production.

## How it differs from the production app

| | Production | BIMS Local |
|---|---|---|
| Application id | com.hitechfarms.bims | com.hitechfarms.bims.local |
| Name on the phone | Hitech BIMS | BIMS Local |
| Server | https://hitechfarms.co.in/api/v1 | your PC, e.g. http://192.168.1.16:8000/api/v1 |
| Over-the-air updates | on | **off** (it can never pull a production bundle) |
| Plain http allowed | no | yes (the local server has no certificate) |
| Push notifications | yes | **no** (the Firebase file is registered to the production id) |
| Architectures | ARMv7 + ARM64 | ARM64 only (use a 64-bit phone) |
| Code shrinking | on | off (quicker build) |

Its data (login, queue, cache) is separate from the production app's.

## Build

From `mobile/`, in a copy of the project that has its own `android/` folder (so the production one is not disturbed):

```bash
export APP_VARIANT=local
export EXPO_PUBLIC_API_BASE_URL="http://<PC LAN IP>:8000/api/v1"
npx expo prebuild --platform android --no-install
cd android
NODE_ENV=production ./gradlew assembleRelease --no-daemon --max-workers=2
```

Read the final line for BUILD SUCCESSFUL and check the APK's time stamp is new. Do not pipe gradlew through another
command: it hides a failure.

## Before you use it

1. The Django server must listen on all interfaces: `python manage.py runserver 0.0.0.0:8000`.
2. The PC's address must be in `ALLOWED_HOSTS` in the server's `.env`.
3. Windows Firewall must allow port 8000 on the private network.
4. The phone and the PC must be on the same Wi-Fi.
5. The address is **baked in at build time**. If the PC's address changes (DHCP), the app loses the server until it is
   rebuilt. Give the PC a fixed address or a router reservation.

Check the phone can reach the server before blaming the app:

```bash
adb shell "printf 'GET /api/v1/health HTTP/1.0\r\n\r\n' | nc -w 4 <PC IP> 8000"
```

## Never ship this build

The plain-http setting and the disabled update check exist only for testing. Never register this APK in the server's
APK update, and never publish it to the production update channel.
