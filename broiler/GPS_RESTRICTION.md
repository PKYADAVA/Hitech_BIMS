# Farm GPS Restriction

Controls where farm transactions may be made from. Settings page: Account menu >
Daily Entry Geofence (superusers only), or the Geofence button on the Daily Entry
lists. Audit page: the "Audit & exceptions" button on that page.

## What it does

For a person the rule applies to, a covered transaction needs, in this order:

1. The farm's own position on file (Farm Geo Positioning & Photos). Missing: refused in
   either mode, with the instruction to record it.
2. A position from the device. None: refused (Block) or saved flagged (Flag). If the
   company has "Require GPS" off, none is accepted unchecked.
3. A fix accurate enough (company "Minimum GPS accuracy", default 50 m). A poorer fix is
   asked to be retaken (Block) or flagged "poor_accuracy" (Flag). It is never counted
   as a distance breach.
4. Within the allowed distance (default 500 m). Beyond it: refused (Block) or saved
   flagged "outside_radius" (Flag).

Company rule: on/off, distance, action, minimum accuracy, require GPS, and which
transactions it covers (Daily Entry by default). Per user: Follow company / Enabled /
Disabled, with optional own distance and action (empty = company's). Accuracy and
require-GPS always come from the company.

All of it is enforced on the server. The page and the phone only collect the position.

## Where the evidence lives

- `GpsValidationRecord`: one row per judged transaction, saved or refused: user, farm,
  transaction id, device position, farm position, distance, accuracy, time the device took
  the fix, time the server received it, result, reason, device, source (web/phone), sync
  status, anomalies, and the exact rule that applied (including the company rule version).
  A refused attempt is kept too (entry empty).
- `DailyEntry`: `entry_latitude/longitude`, `entry_accuracy_m`, `entry_position_at`,
  `distance_from_farm_m`, `away_from_farm`, `gps_reason`. The last three are worked out by
  the server and cannot be written by a client.
- `GpsConfigChange`: every change to a setting, who, when, old, new, company rule version.
- A unique constraint stops a second saved record for the same transaction id.

## Offline entries

The phone keeps the position, its accuracy and the time it took the fix inside the queued
entry, and marks the send `X-Sync-Origin: offline-queue`. On sync the server judges it on
that original position and time, never the server's. Policy: **the settings in force when
the entry arrives apply**; the record stores both times and the rule used. If the rule
changed after the position was taken, the record carries the note
`rule_changed_since_capture` so a reviewer can see it. A refused offline entry stays
refused (the phone shows the reason); it is never approved by arriving late. A re-sent
entry is stopped by the idempotency key and by the unique constraint.

## Anomalies (recorded, never a refusal on their own)

`mock_location`, `perfect_accuracy`, `stale_position`, `clock_ahead`,
`impossible_travel`, `rule_changed_since_capture`. GPS shows where the device said it was;
it is not proof against deliberate spoofing, and these are prompts for a person to look.

## Covering another transaction

1. Add it to `GPS_KINDS` in `services/entry_geofence.py`.
2. Where it is saved: call `check_transaction(kind, user, farm, lat, lon, accuracy=...,
   captured_at=..., transaction_id=..., source=...)` before the save (it raises
   `GeofenceRefused`; call `log_refusal` outside any transaction that is rolled back), and
   `write_audit(obj, verdict)` after it.
3. Web: include `broiler/_entry_position.html` in the form and add
   `await entryPosition()` to the submit (see the Medicine form), and pass
   `geofence_active` in the page context.
4. Phone: send `entry_latitude`, `entry_longitude`, `entry_accuracy_m`,
   `entry_position_at` with the row.
Medicine & Vaccine Consumption is wired on the server and the website; the phone's medicine
form does not capture a position yet, so do not switch it on in Block mode for phone users
until it does.

## Deploy and roll back

Migrations 0085-0087 are additive (new columns with defaults and two new tables). The rule
is off until the company switches it on, so deploying changes no behaviour.
To stop it instantly: switch "Restrict Daily Entry by farm location" off on the settings
page (takes effect on the next save). To roll back the code, deploy the previous commit;
the extra columns and tables are harmless to it. Do not run `migrate broiler 0084` on a
database that has entries carrying GPS evidence you want to keep.
