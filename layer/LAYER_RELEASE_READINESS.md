# Layer module: final validation and release readiness

Date: 3-Dec-2026. Scope: validate and release the existing Layer module. Nothing was rebuilt or redesigned, and none
of the excluded features was added.

## 1. Git and release status

| Item | State |
|---|---|
| Production (origin/main) | Everything built before this validation is on main, including the Layer module, Data Backup, the send-order changes and the save guard test fix. The CI change (PostgreSQL 18 with matching pg_dump) is the latest commit |
| Release commit | 584925c2 (local, on top of origin/main): the report speed-ups (section 3), the by-flock ordering (section 2), the download tests, the speed-up equivalence tests, the device test sheet, the 0.3.3 version bump and this document. File list in section 8 |
| Committed but not on main | 3ddf0ad5, tests for pages as a view-only user sees them (on the merge branch) |
| Stash | One: the checkout's old permission-matrix drafts, also saved in `f:\tmp\checkout_uncommitted_backup_20261203` |
| Pushed or deployed by this validation | Nothing. The release commit is not on main |

## 2. Reports (19)

| Check | Result |
|---|---|
| Excel, PDF and phone download of every report with records behind it | Done: `layer/tests/test_report_exports.py`. The workbook holds the same rows, in the same order, as the phone; each PDF is a real PDF |
| Reports that had rows in that test world | 10 of 19. The other 9 (Weight vs Standard, Vaccinations Due, Egg Grading, Sales Register, Customer Outstanding, Flock Cost Ledger, Weekly Cost per Egg, Budget vs Actual, Feed Plan vs Actual) need weights, vaccinations, graded eggs, posted sales, budgets or posted costs. They download as valid headed files with no rows here; their filled downloads are checked in `test_export_safety`, `test_costing` and `test_costing_extras` |
| Grouping by flock | Five reports list one line per day for several flocks: Mortality & Culling, Feed Consumption, Weight vs Standard, Egg Production and Egg Breakage & Wastage. When more than one flock is listed, each flock's days now come together, in day order, instead of the flocks being interleaved day by day. Only the order changes: the lines, figures, filters and the Total row are untouched, and one flock (or a single-flock filter) is left exactly as it was. Web, Excel, PDF and phone all follow it |
| Not grouped | The other reports are already one row per flock, farm, shed or customer, or one flock by definition |

## 3. Register and report performance

Probe: a throwaway database with 12 flocks over 18 months: 6,480 daily records, 12,960 egg collections, 6,480 feed
entries, 1,620 egg sales and 8,424 bird-ledger rows. Every register and report timed on web and phone.

**Registers: no change needed.**

| Page | Time at that volume |
|---|---|
| Web Daily Record, Egg Collection, Feed Consumption, Egg Sale registers | 0.2 to 1.1 s |
| Flock list | 0.07 s |
| Phone lists (daily record, egg collection, feed, egg sale) | 0.02 to 0.08 s |
| 15 of the 19 reports | 0.01 to 2.5 s |

Pagination, searching and filters were not touched.

**Four reports were slow, all from asking the database once or several times for every row:**

| Report | Before, all 18 months | Before, last 30 / 90 days | After, all 18 months | After, last 30 / 90 days |
|---|---|---|---|---|
| Egg Production (Hen-Day) | 88 s | 4.7 / 13.9 s | 2.0 s | 0.2 / 0.4 s |
| Feed Consumption | 31 to 43 s | 1.9 / 5.1 s | 1.5 s | 0.2 / 0.2 s |
| Mortality & Culling | 25 to 27 s (8,678 queries) | 1.5 / 4.4 s | 1.2 s | 0.2 / 0.3 s |
| Flock Cost & Profitability | 11 to 28 s (7,352 queries) | 10.8 / 12.0 s | 2.8 s | 3.1 / 3.3 s |

What changed (queries and code only; no index or table change was needed):
- The birds in a shed before and up to each record's day are worked out for the whole page in one query
  (`day_context.warm_birds`), with running totals.
- The breed standard in force on a day is read once per breed, not once per row (`StandardsInForce`).
- The egg production report works out its eggs and birds for all flock-days at once
  (`eggs.hen_day_parts_many`).
- Cost lookups for feed and medicine are fetched once per flock (`costing.net_stock_amounts`), and egg revenue uses
  running totals instead of re-adding every collection for every sale.

**Proof the figures did not change:** all 19 reports were saved before and after, on the same data (about 6,500
rows each for the biggest), and compared row by row: **19 of 19 identical**. New tests
(`layer/tests/test_report_speedups.py`) compare each new helper with the one-at-a-time helper it replaces.

Limits of this check: the data is synthetic (bulk-created posted records, with no stock links on feed, so the cost
report's stock amounts were zero in the probe); the cost code is covered by the existing costing tests. Flock Cost &
Profitability still takes about 3 s for 12 flocks because it works flock by flock. It was not worth a rewrite.
The probe measures one user on a quiet database; it is not a load test.

## 4. Physical Android testing

**Not done. No physical-device test has been performed.** What exists:
- `mobile/LAYER_DEVICE_TEST.md`: a 25-row sheet covering install, login, navigation, dashboard, registers,
  entry, row figures, context strips, camera, photos, GPS permission and capture, offline entry, reconnection,
  duplicate prevention, permissions and updates. All results are blank.
- Automated checks only: typecheck clean and 347 tests passing. These do not exercise a camera, GPS or a network.

## 5. Phone application update

| Question | Answer |
|---|---|
| Last built APK | 0.3.2 (versionCode 8), 5-Oct-2026 |
| Native changes since | One: the over-the-air update library (`expo-updates`) and its `updates` settings in `app.json`. Camera, location and file-picker libraries were already in 0.3.2; no permission changed |
| JavaScript changes since | 52 files under `src`, about 3,300 added lines: the Layer screens and the 2-Dec changes (row figures, Awaiting Action, record page key figure, report totals, Egg Sale grade groups, context strips) |
| New APK or over-the-air update? | **A new APK is required once.** A phone can receive over-the-air updates only if its installed build contains the update library, and 0.3.2 does not. After that build is installed, later JavaScript changes can go over the air |
| Server compatibility | The new server fields (`figure`, `totals`, `group`, `only_with`, `context`) are optional hints; an older app ignores them. A phone still on 0.3.2 keeps working and simply does not show the new figures, strips or groups |
| New app on the server | The new app asks for `layer/docs/<key>/context`, which production now has |
| Status | **Built and checked, not distributed, not tested on a device.** 0.3.3 (versionCode 9) was built on 3-Dec-2026 against `https://hitechfarms.co.in/api/v1` (BUILD SUCCESSFUL). The bundle inside holds the production address and no local-network address, the new Layer screens, and the update library; the app config reads 0.3.3 / 9. Saved as `mobile/dist-apk/hitech-bims-v0.3.3-vc9-20261203-160407.apk` (82.5 MB, not committed). To use it: sideload to a test phone and run the device sheet. Registering it in the server's APK update would push it to every phone, so that is held until the device sheet is complete and the owner agrees |
| Phones have received the changes | **No** |

## 6. Accounting controls

| Control | Result |
|---|---|
| Sales and ledger posting (`LayerPostingSettings.enabled`) | Default OFF in code; OFF on the local database |
| Cost posting (`post_costs`) | Default OFF in code; OFF on the local database |
| Flock closure posting | Posts nothing, by design. The posting service states it and no closure voucher exists locally |
| Production settings | Not read from here. Check Layer Settings, Ledger Posting, on the live site. Neither switch is to be turned on without the accountant's approval |

## 7. Explicit exclusions

Unchanged and not added: posting a flock closure, splitting costs between farms, moving feed or eggs with birds,
valuing live birds, several bills for one dispatch, dropping the second key for changing posted entries, and an
approve-a-request flow for them.

## 8. Files changed by this validation

- `layer/views.py`: by-flock ordering; warm bird counts and standards in the mortality, feed and egg production reports.
- `layer/models.py`: the opening birds read from the page's warm figure when it has one.
- `layer/services/day_context.py`, `eggs.py`, `standards.py`, `costing.py`: the many-at-once helpers.
- `layer/tests/test_report_exports.py`, `test_report_speedups.py`: new.
- `mobile/LAYER_DEVICE_TEST.md`: new.
- `mobile/app.json`: version 0.3.3, versionCode 9.
- `layer/LAYER_RELEASE_READINESS.md`: this document.

## 9. Outstanding

1. Run the device sheet on a real phone with the 0.3.3 APK (already built). Only then can phone testing be called complete.
2. Distribute the APK, and check what is live with the update list; decide whether to register it in the server's
   APK update.
3. Production: set `BACKUP_PASSPHRASE` and `USE_SPACES=True` for Data Backup; confirm pg_dump 18 exists on the server.
4. Production: read the two posting switches on the live site.
5. The accountant's approval before cost posting is turned on.
6. Rotate the SMS key. The local `.env` holds a live gateway key.
7. Live restricted-user check of the User Permissions page, and giving user-management rights where needed.
8. Your decision on pushing 584925c2 to main (a push is a production deploy). The full ERP run on that commit was still
   in progress when this was written; push only after it ends green.
