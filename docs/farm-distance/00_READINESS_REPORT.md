# Farm Distance Finder: production readiness report

Project: HiTech Farms ERP. Branch feature/farm-distance-finder at commit 8d7b4c4b on
origin/main 4baedc34. Not pushed, merged or deployed. Companion files in this folder:

- 01_ROUTING_PROVIDER_ASSESSMENT.md (providers, costs, configuration)
- 02_PRIVACY_DATA_FLOW.md
- 03_SECURITY_AUDIT.md
- 04_DATABASE_AND_RELEASE_RUNBOOK.md (migration checklist, runbook, staging checklist)
- 05_TEST_AND_CI_REPORT.md

## A. Executive summary

Baseline (Phase 1): confirmed. Branch and HEAD match, the working tree was clean apart from
these reports, the main checkout is unchanged (its own earlier uncommitted file and untracked
folders only), no .env or key is in the commit, no database setting was changed, and the
committed tree rebuilds from an empty folder with all 133 feature tests passing.

The feature is complete and well tested for what it does. It is not ready to go live with a paid
or business-critical routing provider, for reasons that are about the provider and cost control,
not the screens:

1. The Google option cannot be switched on as built: its adapter uses Google's legacy
   Directions and Distance Matrix APIs, which new Google projects cannot enable. A Routes API
   adapter is needed, and Google's terms about using its data beside non-Google maps need a
   legal reading.
2. The planner endpoints that spend routing quota have no per-user rate limit, and a paid
   provider can be set with no daily limit and no warning.
3. The default routing and address services are public demo servers that forbid heavy or
   commercial use, and company coordinates go to them.
4. Routing calls run inside web workers; a slow provider can tie up the app (see G).
5. CI will be red because of an existing cache-busting failure that this work did not cause.

## B. Routing provider recommendation

Details and costs in 01. Summary: the preferred option is self-hosted OSRM on a company server
(about 85 to 170 a month in server cost, ESTIMATE; no per-call cost; no coordinates leave the
company; works with the code as it is). The paid alternative is Google Routes API, after a new
adapter and a legal reading; ESTIMATED 40 to 1,500 a month in US dollars for 10 to 30 daily
users at light to typical use (up to about 3,900 at heavy use), and about 220 to 710 at typical use
with a straight-line pre-filter, assuming every one of those users uses the tools every day. Verified prices and estimates are labelled separately in 01. Nothing was activated
and no paid request was made.

## C. Privacy report

Details in 02. No user name, id, branch or device identifier goes to any provider. Coordinates
(pickup points, every visible farm in a compare or range search) go to the routing provider;
typed addresses and picked points go to the geocoder; the person's browser sends tile requests to
Esri. A company-run OSRM keeps coordinates in-house. Recommended: identifying User-Agent, geocoding
off until approved, a one-line notice, and removing coordinates from proxy logs (the planner's
range search is a GET).

## D. Security audit

Details in 03. Critical: none. High: none. Medium: three. M1 planner endpoints are not
rate limited per user; M2 a paid provider can run with limit 0 and no warning; M3 rate limit
and cache are per worker process and count requests rather than cost. Low: four (key may travel in
a chained geocoding error; unlimited read endpoints; widget escape helper; unthrottled invalid
requests). Information: three. Access control, cross-branch scope, server recalculation, driven-route
locks, audit, CSRF and export safety all tested and passing.

## E. Database readiness

Details in 04. Two new tables, no change to existing tables, correct dependency on 0091,
foreign key, unique constraints and a non-negative check, rollback and re-apply verified on a
disposable PostgreSQL database. Important: production runs migrations automatically on start-up of
a deploy from main, so the backup must be taken before the merge.

## F. Testing

Details in 05. Full backend suite on the final code: 6,371 tests. 5,173 are in the four groups that
passed fully (1322 + 608 + 1592 + 1651); the fifth group (user, hr, alerts: 1,198 tests) has one
failure, the existing cache-busting test, which also fails on origin/main. Mobile 876 passed. The two tracking
tests that once failed across midnight passed in the final run and alone. None of the four known
issues is caused by this feature.

## G. Performance (10 to 30 concurrent ERP users)

No load test was run (not allowed). Reasoning from the code:

- Database: the finder reads the farm list and writes only a user's own saved points and one
  usage counter row per day; negligible at 30 users.
- Provider calls are synchronous inside the web request. The provider timeout defaults to 20
  seconds per call; a compare of 500 farms makes up to six calls. gunicorn is sync with two
  threads per worker and a 120-second request timeout, and the number of workers is derived from
  the container's memory (often one to three). With the public OSRM demo overloaded, a handful of
  users could hold every thread for tens of seconds and slow the whole ERP.
  Mitigation: ROUTING_TIMEOUT=8, a company-run OSRM (answers in milliseconds), and the planner
  throttle (M1).
- Cache: per worker, one hour. With 2 to 3 workers the hit rate is lower than the 30% assumed
  in the cost estimates; a shared cache would help.
- Matrix batching: 90 farms per call (public OSRM and own OSRM), 100 elements per call for Google.
  One-origin compare of 150 farms is 2 calls.
- Map markers: the finder groups markers when more than 80 are shown at low zoom; the planner and
  dashboard widget draw every pin, which is fine up to a few hundred farms (their count in the
  company's data is not known to me).
- Export: Excel and PDF of up to 500 rows is small; the gunicorn memory note says spreadsheet
  exports spike, but this one is a few hundred kilobytes.
- Expected behaviour at 10, 20 and 30 users: fine on the database and web tier with a company OSRM
  or with Google (answers in a few hundred milliseconds), provided the timeout is lowered and the
  daily limit is set; risky on the public OSRM demo.

## H. Deployment runbook

In 04, with a separate staging checklist. Nothing was executed.

## I. Final release recommendation

READY FOR STAGING.

Reason: the screens, rights, scoping, recalculation, migrations and fallbacks are verified, and
the code defaults are safe (public demo services, labelled estimates, no paid key). Staging can
use the straight-line or a self-hosted provider and cost nothing.

It is NOT ready for production review as a paid-provider release until, at minimum: (1) a provider
is chosen and approved; (2) if Google, the Routes adapter is written and the terms are cleared;
(3) the planner endpoints are throttled and a paid provider requires a daily limit (M1, M2);
(4) the timeout is lowered; (5) the cache-busting stamps are fixed so CI is meaningful.
A release that keeps the defaults and the current behaviour could go to production review after
staging passes, with the public-service limits understood by the owner.

Awaiting explicit approval before any next stage. These reports are saved in docs/farm-distance
inside the worktree and are not committed.

---

# Phase 2 update (22-12-2026): routing infrastructure hardening

The report above is kept as written. Where Phase 2 changed a conclusion, this section says so and
the earlier statement should be read as superseded. Phase 2 changes are uncommitted in the worktree;
nothing was pushed, merged, deployed or migrated in production, and no paid or public routing
service was called.

## Blockers from section A, one by one

| Earlier blocker | Now |
|---|---|
| 1. Google adapter uses legacy APIs; Google terms about non-Google maps | UNCHANGED. Not addressed in this phase. Self-hosted OSRM remains the preferred route, but its accuracy for the farms is UNVERIFIED (see below). |
| 2. Planner endpoints unthrottled; paid provider may run with limit 0 | RESOLVED in code and tests: shared per-login rate and unit allowances on every endpoint that can spend quota (web and phone); a paid provider cannot run without a key and a daily limit above 0 (startup check broiler.E001 plus runtime refusal). |
| 3. Public demo services in the defaults | UNCHANGED (development only; the check broiler.W001 still warns). |
| 4. Routing inside web workers; a slow provider can tie up the app | MITIGATED and measured: 8 s time-out, one safe retry, per-worker routing places, shared circuit breaker, per-request budget, single asker per identical question. With a provider answering in 6 s the rest of the ERP stayed responsive (plain page median 30 ms). No queue or new service was added; see the recommendation in broiler/ROUTING_PROVIDER.md. |
| 5. CI red from the cache-busting test | UNCHANGED, pre-existing (user.tests.test_cache_busting), not touched. |

Security findings M1, M2, M3 and L1, L3 are resolved in code (see 03). Still open: L2 (read-only
list endpoints unthrottled), the default User-Agent, and everything about the Google terms.

## What was built

- Shared limits in PostgreSQL (migration 0094, additive and reversible; verified forward, back and
  forward on a scratch database): per login (requests a minute, units a minute, units a day, a share of
  the company day) and per company per provider per day, counted in cost units, reserved atomically,
  refunded when the provider gives no answer, with local-midnight day windows (Asia/Kolkata), an alert
  at 80% and 100%, read-only admin screens and a routing_usage command.
- Fail-closed paid providers (routing and Google address search).
- Time-outs 8 s read and 4 s connect, one retry for network faults and 502/503/504 only, growing waits,
  never for quota or validation answers; a straight line is never shown as a road distance and every
  estimate carries its reason on the Finder, the widget and the planner.
- Isolation: places per worker, shared breaker, request budget, single-flight for identical questions.
- Shared road-answer cache (table, keyed by provider and address, question, preference and
  coordinates; no user data; road answers only; shows when measured).
- Tests: 79 new Python tests for the above, 85 new jest tests (geofence, GPS failures, the widget).
- Widget: farms beyond the range in a straight line are no longer sent to the provider; warns when the
  road ends 100 m or more short of the farm; shows when a figure was measured.
- Finder: "Cannot tell" verdict when the geofence edge is within the GPS error; refuses a farm or
  pickup with no usable position.

## Performance (stand-in provider, one PC, indicative)

At 10, 20 and 30 users the system answered every request with no errors; throughput levelled off
near 23 requests a second with three two-thread workers, latency rising from about 0.2 s to 0.6 s
(single farm median) and the 95th percentile to 2.2 s at 30 users; CPU stayed under 20%, so the threads
are the limit (raise GUNICORN_THREADS to 4 for more room). Shared limits held under contention: the
company allowance was never exceeded, one greedy login was throttled without touching the others.
Details and caveats in 05.

## Open items before any production review

1. Self-hosted OSRM road accuracy: UNVERIFIED. The 20-trip check needs real reference distances and
   farm gate positions from the company (none are in the data), and a machine with enough memory for
   the OSM extract (this PC had about 1 GB free); the data build was not run. The tools are ready
   (docs/farm-distance/loadtest). Do not deploy OSRM before this is done.
2. Google: Routes API adapter and a legal reading, if Google is wanted.
3. Provider and cost approved; ROUTING_DAILY_LIMIT and the per-login limits chosen for the real size.
4. gunicorn was not used in the load test (Windows): confirm GUNICORN_THREADS and the number of
   workers on the real host; a staging run with the real worker settings is advised.
5. Migration 0094 runs automatically on deploy from main (additive tables and columns); back up first.
6. Cache-busting test fix so CI is meaningful.
7. Real-phone GPS and the Finder page's own wiring of the new geofence rules were checked in a browser
   but have no automated test beyond the pure rules.

Recommendation: READY FOR STAGING, as before, and now safe to stage with a paid or self-hosted
provider configured, because a paid provider cannot run without a limit. NOT ready for production on
the strength of self-hosted OSRM until item 1 is done.

## Known limitations at the Phase 2 commit

- The self-hosted OSRM 20-trip accuracy validation is still pending (no reference distances, no data build run).
- The Google provider still uses the legacy Directions and Distance Matrix APIs.
- No production routing provider has been approved; nothing paid is switched on.
- The production gunicorn configuration (workers, threads) is unverified; the load test used a stand-in server on Windows.
- The existing cache-busting CI failure (user.tests.test_cache_busting) remains unresolved.
- The Finder page's own geofence wiring needs more automated coverage; only the pure rules and the widget are tested.
