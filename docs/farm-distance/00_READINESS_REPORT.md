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
