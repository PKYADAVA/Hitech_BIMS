# Testing and CI readiness (Phase 6)

First version of the feature. No test was skipped, deleted or weakened for this report. No tracking or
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

---

# Phase 2 update (22-12-2026): routing infrastructure hardening

Everything above is the earlier report and is kept as written. This section adds to it. Phase 2
changes are in the worktree, uncommitted. Nothing was pushed, merged, deployed or migrated in
production, and no paid or public routing service was called: automated tests use mocked providers,
and the load test used a stand-in routing server on this machine.

## New and changed automated tests

| Area | Where | Tests |
|---|---|---|
| Shared limits, refunds, day boundary, timeouts and retries, circuit breaker, paid-provider fail-closed, allowance warnings, shared cache, usage report, endpoint throttles (web and phone), workers on separate connections, isolation, estimates never shown as road | broiler/test_routing_control.py (new) | 79 |
| Provider adapters, key handling, limits (adapted: spend helper, 8 s timeout, fail-closed) | broiler/test_routing_provider.py | adapted |
| Finder, planner, widget markup (adapted: Google needs a limit, allowance-used-up answers 429) | broiler/test_farm_distance.py | adapted |
| Geofence circle, coordinate validity, GPS failure messages | static/js/__tests__/farmGeo.test.js (new, jest) | 34 |
| Dashboard widget behaviour in jsdom, using the real template and script | static/js/__tests__/farmDistanceWidget.test.js (new, jest) | 51 |

The routing group (test_routing_control, test_routing_provider, test_farm_distance, test_route_planner,
test_route_save_trust, test_phone_route_edit, test_route_scoping, test_route_screens_api): 244 tests,
all pass (the final code was re-run after the last change to the gate; see the regression table below).
Jest: 5 suites, 152 tests, all pass (the 3 existing suites are unchanged).

### Geofence circle and GPS pickup (automated, no screenshots)

The geofence arithmetic and the location rules moved into static/broiler/farm_geo.js (no page
access) so they can be tested directly. Covered: inside, outside, a point exactly on the radius
(inside), a farm with no usable position (null, empty, NaN, out of range, 0,0), a pickup with no
usable position, a missing or tiny radius, and GPS accuracy (whole error circle inside gives inside,
whole circle beyond gives outside, the edge within the error gives "cannot tell", missing or nonsense
accuracy is treated as exact). New behaviour: the Finder's geofence test now says "Cannot tell" in
warning colour when the fence edge is within the GPS error, and refuses a farm or pickup with no
usable position instead of computing a distance to 0,0.

GPS pickup in the widget: permission granted, denied, position unavailable, timed out, page not secure,
no geolocation support, impossible coordinates from the device (0,0, NaN, out of range, all refused),
recapture moves the start point, manual map selection (only after the pick button is on), and a saved
pickup point. Each failure gives a different sentence and a way forward.

Not covered by an automated test: the Finder page's own wiring of these functions (its 1,000-line
script needs a larger DOM fixture); that was checked in the browser pass (script loads, geofence view
renders, no errors). A real phone's GPS was not used.

### Dashboard widget (jsdom)

Initial loading text, farm markers (running, idle, no usable position excluded), start point from an
office, a saved point, a map click, and GPS; the route drawn solid for a road and dashed for an
estimate; the "road ends about N m from the farm" warning (new in the widget; the Finder already
had it); the distance range (only farms within the straight-line limit are asked about, an impossible
range asks nobody, idle farms on request, faded markers); a cached answer shows its original
"Measured" time; empty results; a refused or failed request (429, dropped connection, farm list
forbidden); markup in a farm name stays text; a login without the card gets no script action
(Python: widget withheld without the tab, already tested); narrow width (controls present and
labelled, container-query rules present, still measures). Real layout at 390 px was checked in a
browser: no sideways scroll, map 303 to 341 px wide.

## Performance with a stand-in provider

Method. A stand-in routing server on 127.0.0.1 (fixed 150 ms answer, made-up distances) and three
web workers of two threads each (a pool server standing in for gunicorn, which cannot run on
Windows), all sharing one scratch PostgreSQL database with the new migration applied. Virtual users
send single-farm and compare requests (55% / 30%) and farm-list reads (15%), 0.5 s apart on average,
for 45 s. Start points come from a pool of 12 (so identical questions recur), compare sets are random
8-farm samples. A probe asks for a plain page twice a second as a stand-in for "the rest of the
ERP". The load generator, the workers, the stand-in and PostgreSQL all ran on one 8-core PC with
about 7.6 GB of RAM, so figures are indicative of behaviour, not of production capacity.
Raw results: docs/farm-distance/loadtest/results.

| Run | Requests (per second) | Single farm p50 / p95 ms | Compare p50 / p95 ms | Plain page p50 / p95 ms | Provider calls per answer | Cache hit rate | DB queries per request | Worker CPU | Errors |
|---|---|---|---|---|---|---|---|---|---|
| 10 users | 640 (14.0) | 203 / 452 | 218 / 465 | 22 / 114 | 0.82 | 17.9% | 16.5 / 21.2 | 10% | 0% |
| 20 users | 1,021 (22.2) | 373 / 904 | 445 / 867 | 126 / 594 | 0.74 | 25.9% | 14.7 / 21.2 | 14% | 0% |
| 30 users | 1,077 (23.2) | 617 / 2,209 | 750 / 2,238 | 418 / 1,776 | 0.75 | 25.3% | 14.8 / 21.2 | 17% | 0% |
| 30 users, every question different | 863 (17.6) | 672 / 2,728 | 787 / 2,886 | 337 / 2,420 | 0.99 | 1.0% | 21.0 / 21.3 | 14% | 0% |

Reading it: with six threads in all, throughput levels off near 23 requests a second; beyond that
requests queue, so latency rises but nothing fails. CPU is low, the threads are the limit. The cache
hit rate depends on how often the same question recurs (a compare of a random 8-farm set rarely
repeats); a real day with repeated start points will land between the first and last rows. Provider
calls never exceeded three at once (one per worker). No deadlocks.

Isolation, fairness and failure, 20 to 30 users:

| Scenario | Result |
|---|---|
| Daily allowance of 120 units, 30 users | Provider received 43 calls and 120 units were counted: never over. After it ran out every request got a labelled estimate ("Today's routing allowance for everyone is used up") or a cached road answer; 0 errors. 1,600 refused reservations rolled back cleanly. |
| One greedy login (six connections at once) with the request rate at 40 a minute | That login got 310 of 398 requests answered 429 "Too many requests in one minute"; the other 29 users had 0 refused and normal latency. |
| One greedy login against a 1% share of a 20,000 allowance | That login's 148 requests past its share were answered with "Your own routing allowance for today is used up" and a labelled estimate; the other 29 users got road answers throughout (811 roads, 0 estimates). |
| Provider takes 6 s per answer (8 s limit), 20 users, 2 threads a worker | Plain page p50 30 ms, p95 842 ms (median in the two earlier runs, before routing places covered waiting and refused at once when held long: 18,257 ms and 2,008 ms). 1,323 routing requests answered at once "Routing is busy" with a labelled estimate; 30 provider calls; 0 errors. |
| Same, 4 threads a worker | Plain page p50 26 ms, p95 46 ms; 98 single-farm road answers against 30 with two threads. |
| Provider fails 40% of the time | Retries and the shared breaker: 478 provider calls for 459 requests, 228 units refunded, 63 estimates with a reason, 0 errors. |
| One of three workers killed for about 12 s, then restarted | Other workers kept answering; shared counters stayed correct; the restarted worker rejoined. The test client sends to each port in turn with no load balancer, so 46 requests aimed at the dead or starting worker failed to connect (4.5%); a real load balancer would route around it. |

Known weakness. A slow provider makes most routing requests come back as labelled estimates (here
1,260 of about 1,520) because the worker refuses to queue behind a call that has been running a long
time. That protects the ERP and is deliberate; a faster provider (self-hosted OSRM answers in
milliseconds) avoids it.

Migration 0094 was applied forward, reversed to 0093 and applied again on a scratch database, and
makemigrations --check reports no changes.

## Full regression on the Phase 2 code (22-12-2026)

| Run | Result |
|---|---|
| broiler | 1,401 OK |
| api | 608 OK |
| layer | 1,592 OK |
| tracking, sales, hatchery, purchase, inventory, alerthub, account, notification, databackup, security | 1,651 OK |
| user, hr, alerts | 1,198 run, 1 failure, 1 skipped. The failure is the existing user.tests.test_cache_busting (css/style.css, css/design-system.css and js/main.js changed after base.html's stamps); unchanged and not touched. |
| jest (static/js) | 5 suites, 152 tests, all pass |
| manage.py check; makemigrations --check; collectstatic --dry-run | pass |
| Migration 0094 forward, back to 0093, forward again (scratch database) | OK |
| Browser pass: six screens plus dashboard at 1366 and 390 px | no script errors; no sideways scroll except the 6 px from the existing top-bar clock at 1366 |

Notes. The first broiler run stopped on one of my own tests that compared wall-clock time and failed
on a loaded machine; it now counts overlap instead of time, and the broiler run above is the re-run.
The first user/hr/alerts run stopped on the existing cache-busting failure because the parallel runner
cannot report a failure without the tblib package; it was re-run with tblib supplied from a scratch
folder (the project's environment was not changed). The mobile app was not touched in this phase, so
its tests were not re-run. gunicorn, a real phone and a real routing provider were not used.
