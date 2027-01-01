# Device & Session Management

Users > Security & Access: Signed-in Devices, Sign-in Rules, Device Policy.

## What was there before, and is still used

| Part | How it signs in |
| --- | --- |
| Website | Django username and password; session cookie, 8 hours, renewed by use |
| Android app | `/api/v1/auth/login`; access token 30 minutes, refresh token 14 days, rotated at each renewal and kept in Android's encrypted store (expo-secure-store) |
| Web pages inside the app | A 1-minute signed link that signs the in-app browser in |

No user, employee or role tables were added or changed. The module watches the sign-ins above; it
does not replace them.

## How it works

- Every sign-in is a row in `user_sessions`. The phone's tokens carry a random secret (claim `sid`)
  and only its SHA-256 is stored. The browser's session holds the row's number.
- The server checks the row on every request, so signing out, blocking or a rule change applies at
  once.
- A phone is identified by Android's ID for this app (survives a reinstall, changes on a factory
  reset). A browser is identified by its own cookie (`bims_browser`). The IMEI is not read: Android
  does not let apps read it.
- Sign-ins from before the module are not thrown out. They become sessions at their next request,
  and their phone is registered at the first request after the app update.
- `security/services.py` holds every rule; the website, the app and the token checks all call it.

## Defaults

Nothing is refused until a setting or a rule is changed.

| Setting | Default |
| --- | --- |
| Web login, Android login | on |
| Require device registration / trusted device / administrator approval | off |
| Default maximum phones, session expiry, idle timeout | 0 (no limit) |
| Minimum app version | empty (any) |
| Sign out after a password change | off |
| Administrator override | on |
| Device re-registration | on (a revoked phone may ask again; it waits for approval) |

"Maximum phones" counts approved phones only; browsers are not counted. "Lock to one phone" also
applies to phones only.

## Tables

`user_devices`, `user_sessions`, `device_signin_rules`, `device_policies`, `device_login_history`,
`device_security_logs`, `device_approval_requests`. All new (`security/migrations/0001_initial.py`,
and `0002_session_renewal.py` which adds two columns to `user_sessions`).

## API

Base: `/api/security/` (website, session cookie and CSRF token) and `/api/v1/security/` (app, bearer
token). Answers are `{"success": true, "data": ...}` or
`{"success": false, "error": {"code", "message", "fields"}}`. Lists take `page`, `page_size` (up to
200) and `search`, and return `rows`, `total`, `page`, `pages`. Token hashes are never returned.

| Method and address | Permission | Body / filters |
| --- | --- | --- |
| GET `me` | signed in | returns `permissions`, `is_admin` |
| GET `summary` | sessions.view or devices.view | the five figures and `pending_approvals` |
| GET `mine` | signed in | own devices and active sessions |
| GET `devices` | devices.view or devices.approve | `platform`, `status`, `sort` |
| GET `devices/export` | devices.view or devices.approve | same filters; CSV, up to 5000 rows |
| GET `devices/<id>` | devices.view or sessions.view | history included with audit.view |
| POST `devices/register` | signed in (app) | `device_name`, `device_model`, `os_version`, `app_version` |
| POST `devices/approve`, `reject` | devices.approve | `device_id`, `reason` |
| POST `devices/block` | devices.block | `device_id` |
| POST `devices/trust` | devices.trust | `device_id`, `trusted` |
| POST `devices/revoke` | devices.revoke | `device_id` |
| GET `sessions` | sessions.view | `channel`, `state` (default active), `trust`, `sort` |
| GET `sessions/export` | sessions.view | same filters; CSV, up to 5000 rows |
| POST `sessions/revoke` | own, or sessions.logout | `session_ids` |
| POST `sessions/revoke-all` | own, or sessions.logout_all | `user_id` (optional) |
| GET `signin-rules` | rules.manage | `only=ruled` or `locked` |
| PUT, DELETE `signin-rules/<user_id>` | rules.manage | `lock_to_one_phone`, `locked_device_id`, `release`, `app_only`, `web_only`, `max_devices`, `require_approval`, `is_enabled` |
| GET, PUT `policies` | policies.manage | `{"values": {...}}` |
| POST `policies/reset` | policies.manage | |
| GET, PUT `role-permissions` | administrators | `group_id`, `codes` |
| GET `login-history` | own, or audit.view | `user_id`, `device_id`, `event` |
| GET `login-history/export` | own, or audit.view | same filters; CSV, up to 5000 rows |
| GET `audit-logs` | audit.view | `search` |
| GET `audit-logs/export` | audit.view | same filters; CSV, up to 5000 rows |

The website and the app both export all four lists. The app saves the CSV and opens Android's share
sheet.

## Permissions

Django permissions named `security.<code>` on the existing roles:
`devices.view`, `devices.approve`, `devices.block`, `devices.trust`, `devices.revoke`,
`sessions.view`, `sessions.logout`, `sessions.logout_all`, `rules.manage`, `policies.manage`,
`audit.view`.

- Superusers and Admin roles hold all of them.
- No other role holds any until it is given on **Device Policy > Role permissions** (website or app,
  administrators only). For "HR Manager" and "Branch Manager" the grid offers suggested ticks.
- A viewer limited to warehouses or branches (Data Scope) sees only those employees' devices. A role
  with no Data Scope set sees everyone's, so set it for Branch Managers.
- Only a superuser can act on a superuser or Admin account. Only an administrator can change their
  own rule.
- Every signed-in person has **My Devices** (website account menu; app Profile).

## Deployment

1. Deploy the server first. It runs `migrate` (seven new tables). Older apps keep working.
2. Publish the app update afterwards. It is JavaScript only, on the same runtime, so it can go out
   over the air. The one new package, `expo-application`, was already built into the app through
   expo-notifications; check the first update on one phone before relying on it.
3. Give the roles their permissions.
4. Turn rules on one at a time. Before "require trusted device" or "require approval", make sure the
   people concerned have the updated app.
5. Run `python manage.py security_cleanup` now and then (daily or weekly). It marks unused sessions
   expired and deletes login history and ended sessions older than a year (`--days` to change). The
   audit log is never deleted.

To undo: redeploy the previous version. The new tables can stay; nothing else reads them.

## Security notes

- The device ID is sent by the app and the browser cookie by the browser. Someone who holds the
  password and can forge requests could imitate a known phone. The lock and approval stop ordinary
  account sharing, not a determined attacker.
- An app too old to send its ID cannot be locked or counted, so those rules refuse it and ask for an
  update. With no such rule on, it signs in as before.
- A token issued before the module stays usable for up to 30 minutes after deployment without a
  session check.
- IP addresses come from the proxy headers already used by the Alerts module.
- Android's ID differs for each app signing key. The same phone running a test build (Expo Go) and
  the released app is listed as two devices.
- A renewal token works once. If the reply carrying the new pair is lost, the same phone is answered
  again, only until the new pair is used. In that gap, someone who had copied both the old token and
  the phone's ID could get a pair of their own. It is written to the audit log (`renewal_repeated`).
- Audit rows cannot be edited or deleted through the application. Database administrators still can.
- With "Allow administrator override" on, administrators are not held to device limits; a blocked
  device is refused even for them.

## Not included

- Location: the column exists, but nothing sends a location at sign-in, so it stays empty.

## Tests

    python manage.py test security          # server
    cd mobile && npx tsc --noEmit && npx jest

## Password-guessing limit (website)

`security/login_guard.py` refuses the next password try on `/login/` and `/admin/login/` (answer 429, `Retry-After`) once the failed website sign-ins already recorded in `LoginHistory` reach a limit inside a window. It reads that table rather than keeping counters, so the count is the same on every worker and instance.

| Setting (env var of the same name) | Default | Meaning |
|---|---|---|
| `LOGIN_GUARD_ENABLED` | True | Master switch |
| `LOGIN_GUARD_WINDOW_MINUTES` | 15 | How far back failures count |
| `LOGIN_GUARD_PER_IP` | 5 | Failures for one username from one address (0 = off) |
| `LOGIN_GUARD_PER_USERNAME` | 15 | Failures for one username from anywhere, the cap on an attacker who changes address each try (0 = off) |

Only website failures count, so guessing against the phone cannot lock the office out of the website (the phone has its own limit in `api/auth.py`). The recorded address is the left-most `X-Forwarded-For` entry, which a client can write itself, so the per-username cap is the limit that holds if the address is faked. A refused try is not recorded as a failure, so the block lifts as old failures leave the window.
