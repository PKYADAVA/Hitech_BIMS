# Testing and CI readiness (Phase 6)

Commit 8d7b4c4b. No test was skipped, deleted or weakened for this report. No tracking or
cache-busting code was touched.

## Results on the final code

| Run | Result |
|---|---|
| broiler (Django) | 1322 OK |
| api | 608 OK |
| layer | 1592 OK |
| tracking, sales, hatchery, purchase, inventory, alerthub, account, notification, databackup, security | 1651 OK |
| user, hr, alerts | 1198 run, 1 failure, 1 skipped |
| Rebuild from the committed tree in an empty folder (check, makemigrations --check, 133 feature tests) | OK |
| Mobile jest | 876 passed, 1 skipped; 1 suite fails to load (olderInstall, missing expo-camera) |
| Mobile typecheck | 9 errors, all in files this work did not touch |
| collectstatic --dry-run | passes |
| Python 3.12-only syntax scan of the 31 changed Python files (CI uses 3.11) | none found (heuristic; Python 3.11 is not installed here, so CI is the real check) |
| Browser pass over the six screens, desktop and 390 px | no script errors, no failed requests, no sideways scroll |

Not run here: the CI job's mobile typecheck and test on a clean install (npm ci) and the
static/js web-script tests (this work changes none of those files). Ruff and Pylint are
skipped by CI (no configuration).

## The known issues and whether they touch this feature

1. user.tests.test_cache_busting (1 failure). Does not touch the feature. css/style.css,
   css/design-system.css (18-12-2026 14:04) and js/main.js (14:29) were committed after
   templates/base.html (17-12-2026 11:03), so base.html's ?v= stamps are stale. The test fails
   the same way on origin/main (those files are not modified by this branch). It will make CI red
   on any pull request until base.html's stamps are bumped in a separate fix. This branch's own
   scripts and styles carry their own stamps in their own templates, which this test does not
   check.
2. Two tracking tests that failed once in an earlier run that crossed midnight:
   PhoneTests.test_a_resting_phone_adds_no_distance (found 2 routes, expected 1) and
   RouteMapApiTests.test_a_punch_out_and_back_in_leaves_the_stretch_unmarked (1 segment, expected
   2). Do not touch the feature (the tracking app is unmodified). They pass on the final run and
   when run alone. The cause is not proven; the likeliest is that they depend on the clock date and
   a run spanning midnight splits one day's route in two. Treat them as flaky near midnight.
3. expo-camera and other packages missing from the shared mobile node_modules (olderInstall
   suite does not load). An environment problem on this PC; CI installs its own with npm ci.
   Does not touch the feature.
4. Nine TypeScript errors in untouched files (missing expo packages in the same shared
   node_modules, and implicit any in routeRecording.ts). None in files this work changed.

Conclusion: none of the four is caused by or affects the Farm Distance Finder. Issue 1 does make
CI red and should be fixed (in a separate small change) before a pull request is opened.

## Coverage of the requested areas

| Area | Automated coverage | Gap |
|---|---|---|
| Single-farm routing | Yes: straight-line answer, provider choice, fallback | |
| Multi-farm comparison | Yes: ordering, averages, batching of long lists | |
| Distance matrix | Yes: batching, unreachable farms, Google size limits | |
| Geofence validation | Page renders the view with the configured radius | The circle and in/out test run only in the browser script; there is no automated test of it. Covered by my manual browser pass only |
| GPS pickup | Browser geolocation, no automated test | Needs a device; manual only |
| Address search | Yes: results, short query not sent, switched off, rate limit | The real Nominatim and Google were never called (offline by design) |
| Saved pickup points | Yes: create, rename, delete, owner only, Add right | |
| Saved routes | Yes: figures, labels and pins from the server | |
| Route editing | Yes: web and phone, version check, audit | |
| Route deletion | Yes: rights, driven, cancelled, template | |
| Cross-branch access | Yes: 12 dedicated tests plus per-endpoint tests, web and phone | |
| Quota enforcement | Yes: daily limit, table cost charged first, 429 cool-off, and (new) allowance used up gives labelled estimates without calling out | No test of the planner under a per-user throttle (none exists, finding M1) |
| Provider fallback | Yes: estimate labelled, not cached, can be switched off | |
| Dashboard widget | Yes: shown or withheld by the tab, order, map markup | The widget's JavaScript behaviour has only the manual browser pass |
| Export security | Yes: Print right, formula text, estimate label | |
| Google adapter | Mocked requests only; never called | Needs the Routes API adapter and a test key under approval |

No JavaScript unit test framework covers static/broiler/*.js (the repository's web-script tests
cover static/js only). Adding tests for the geofence arithmetic and the range filter is a
reasonable follow-up, not done here.
