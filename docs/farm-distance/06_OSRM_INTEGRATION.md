# 06. Self-hosted OSRM integration, staging and production preparation

Phase 4. Written 22-12-2026 on branch feature/farm-distance-finder. Nothing here has been pushed,
merged, deployed or run against production.

## 1. What was built

The ERP already had one routing layer (`broiler/services/routing.py`, with
`routing_control.py` for limits, cache and breaker). OSRM is one of its providers. No second
routing system and no new table were added; migrations 0092 to 0094 are unchanged.

```
screens (Finder, widget, planner, matrix, phone API)
        |
farm_distance.py / route_planner.py        what to ask, how to label the answer
        |
routing.py  RouteService / OSRMProvider    positions checked -> request -> answer checked
        |
routing_control.py                         limits, cache, single-flight, breaker, timeouts (PostgreSQL)
        |
OSRM  http://127.0.0.1:5000                separate project, private
```

Added in this phase:

| Change | Where |
|---|---|
| Positions checked before any request: range, finite, not 0,0, inside the country box, swapped pair named as swapped | `routing.validate_point(s)` |
| Snap distance measured from the returned waypoint location, with warn/review/reject limits | `routing._snaps`, `snap_status`, `snap_note` |
| OSRM's own error codes mapped (NoSegment, NoRoute, InvalidValue, InvalidQuery, TooBig, bad JSON) | `OSRMProvider._error` |
| A position problem is never answered by a ruler | `RoutingPointError`, fallback skips it |
| One unusable farm no longer fails a whole comparison | `farm_distance.table` (`invalid_destinations`) |
| An unreachable pair is "far", not 0 km, when ordering | `OSRMProvider.matrix` (`UNREACHABLE`) |
| Snap data on every answer, and shown on the Finder, matrix, widget and planner | views, JS |
| `OSRM_BASE_URL` accepted (same as `ROUTING_BASE_URL`) | `settings.py` |
| Farm position report against the real map | `manage.py routing_snap_report` |
| Hardened service scripts and a real-OSRM load test | the OSRM project's `scripts` folder, `loadtest/` |

## 2. Configuration

Environment only; nothing is hard-coded and no secret is involved.

| Setting | Default | Meaning |
|---|---|---|
| `ROUTING_PROVIDER` | `osrm` | |
| `OSRM_BASE_URL` / `ROUTING_BASE_URL` | empty | address of the private OSRM, must start with http:// or https:// (a system check refuses anything else). `ROUTING_BASE_URL` wins if both are set. |
| `ROUTING_ALLOW_PUBLIC_SERVICE` | `True` | set `False` wherever a private OSRM is configured, so a missing address can never send positions to the public demo server |
| `ROUTING_SNAP_WARN_M` | 50 | above this a note is shown |
| `ROUTING_SNAP_REVIEW_M` | 150 | above this the figure is flagged "not verified" and the farm is marked "check position" |
| `ROUTING_SNAP_REJECT_M` | 1000 | above this the position is refused and reads "no road" |
| `ROUTING_BBOX` | `6.0,68.0,38.0,98.0` | south,west,north,east of India. A pair outside it is refused; a pair valid only the other way round is called swapped. `off` switches the check off. |

Staging values (same machine as OSRM):

```
ROUTING_PROVIDER=osrm
OSRM_BASE_URL=http://127.0.0.1:5000
ROUTING_ALLOW_PUBLIC_SERVICE=False
ROUTING_DAILY_LIMIT=0            # OSRM is not billed per call; set a number to cap load anyway
ROUTING_TIMEOUT=8
ROUTING_CACHE_SECONDS=3600
```

## 3. Rules the ERP applies (and why)

**Coordinate order.** The ERP stores latitude, longitude; OSRM wants longitude, latitude. The
conversion is in one place (`OSRMProvider._coords`) and every position is validated first. A swapped
Akbarpur (82.54, 26.43) is refused as "the wrong way round" because latitude 82 is a valid latitude
but not an Indian one. Tests swap on purpose (`PositionTests`, live test 06).

**Snap distance.** OSRM moves each position to the nearest road and still says "Ok": a Mumbai
destination was "found" on a road 805 km from where it was asked about. HTTP success and code Ok are
therefore not trusted. The distance moved is measured by the ERP from the returned waypoint
location (not copied from the reply) and classed:

| Moved | Class | What the person sees |
|---|---|---|
| up to 50 m | ok | nothing |
| 51 to 150 m | warning | a note: distance may be a little off |
| 151 to 1000 m | review | "Check position": figure not verified, farm marked for correction |
| over 1000 m | rejected | no road distance; reads "no road" in a table, an error on a single route |

Why these numbers: a phone GPS fix is good to 5 to 20 m and a road is wide, so up to 50 m is noise.
Beyond 150 m the farm's access track is probably missing from OpenStreetMap or the pin is off, so the
figure is not claimed as verified. No farm gate is a kilometre from the road that reaches it, so over
1000 m is a wrong pin or a point outside the map. The suggested thresholds were 50 and 150 with
"review or reject" above; the hard refusal is set at 1000 m so a farm with a missing track is
flagged and still measured, instead of vanishing. All three are settings: set review and reject to
the same value (150) for the strict reading. Observed on the Uttar Pradesh graph: one farm
gate 17 m, Akbarpur town point 118 m, Bahraich 36 m. Demo farms in the scratch database
(synthetic positions, not real gates) ranged 78 m to 1141 m.

Farms are never moved. `manage.py routing_snap_report [--branch N] [--csv file]` lists each farm's
distance to the nearest road so a person can fix the position in Farm Geo Positioning, or the road
in OpenStreetMap.

**Road distance versus estimate.** A straight-line figure is labelled `basis="straight"` with the
reason, shown as an estimate on every screen and export, never cached, and never returned for a
position problem.

| Situation | Result |
|---|---|
| OSRM answers, snaps fine | road distance, cached 1 hour |
| OSRM down, timeout, 5xx, breaker open, limit reached, unreadable reply, InvalidQuery, TooBig | labelled estimate with the reason (error if estimates are switched off); not cached |
| Swapped, out-of-range, outside India, NoSegment, NoRoute, far snap on a single route | error sentence (HTTP 422); no estimate |
| One farm's pin unusable in a comparison | that farm reads "no road" and "check position"; the others are answered |
| Position moved 151 to 1000 m | road figure shown, flagged not verified |

**Multi-stop ordering.** OSRM's trip endpoint is a heuristic, and the other path is nearest-stop
with 2-opt; neither proves the shortest tour. The planner says so
("a good order, not a proven shortest tour"). The kilometres along any order are road distances.
The "Shortest Distance" mode name is an existing stored label and was not changed.

**Public demo server.** The default of `ROUTING_ALLOW_PUBLIC_SERVICE` is still `True` (an existing
default, not changed here), and with no address set the OSRM provider would use the public demo
server. A failing private OSRM is never replaced by it: the only fallback is the labelled ruler. With
`ROUTING_ALLOW_PUBLIC_SERVICE=False` and no address nothing is sent at all. Every environment that
uses the private OSRM must set it to `False` (staging and production values in section 2 and 8).

## 4. Security

- OSRM listens on 127.0.0.1 only and is not published. It has no authentication of its own.
- Only coordinates are sent: no name, login, employee id or device information.
- The ERP's login, role, branch and farm scoping are unchanged (`farms_for`), as are per-login
  limits, the minute rate limit, the daily limit, the 8 s timeout, one retry, the circuit breaker and
  the per-worker concurrency cap (all PostgreSQL based, no Redis or Celery).
- Table size is limited twice: the ERP batches destinations, and OSRM runs with `--max-table-size 200`.
- No error text carries a request address.
- If OSRM is ever moved to another server: bind it to a private interface, firewall port 5000 to the
  ERP host only, put a reverse proxy with authentication or an IP allow-list in front, and use https
  between them. Never publish it.

## 5. Operations (the OSRM project's scripts folder, outside the ERP repo)

start.ps1 (checks graph files, refuses duplicates and a busy port, waits for a real route),
stop.ps1, health.ps1, status.ps1, watchdog.ps1 (logs why, restarts at most every 2 minutes). See
the OSRM project's README for map updates and rollback.

## 6. Test results (22-12-2026, local, scratch databases, no production, no paid service)

| Suite | Result |
|---|---|
| broiler (includes 65 new tests in `test_osrm_integration`) | 1,466 run, OK, 16 skipped (the live OSRM tests, which need `OSRM_LIVE_URL`). Three public-service tests were added afterwards and run with the routing modules (207 tests, OK); the whole suite was not repeated. |
| api (phone endpoints, including Route History and route edit) | 608 run, OK |
| user, hr, alerts, layer | 2,790 run, 1 failure, 1 skipped: `user.tests.test_cache_busting` (pre-existing, section 9) |
| jest (widget, GPS and geofence utilities, others) | 5 suites, 155 tests OK (3 new) |
| Mobile app (React Native) jest suite | not run: the app code is unchanged; only the server's phone endpoints were tested (inside the api result above) |
| Live OSRM (`OSRM_LIVE_URL` and `OSRM_SCRIPTS` set) | 15 run, 14 passed, 1 skipped: NoRoute cannot be produced from this map |

Live checks, each against the real Uttar Pradesh graph: Akbarpur to Ayodhya 57.4 km (43 min),
Akbarpur to Gorakhpur 127.6 km, Akbarpur to Bahraich in range, five destinations in one table,
invalid coordinates, swapped coordinates, Mumbai (OSRM said Ok, 805 km snap, refused), Jaipur in a
table (reads "no road"), NoSegment, snap data present in every answer, cache hit (one request
for two asks), day limit (third answer is a labelled estimate; error when estimates are off),
matrix and trip, and a real stop and restart of the service (estimate while down, road again after
restart). These are technical integration checks, not accuracy certification.

Browser (Playwright, real OSRM behind the demo server, scratch database): Finder single, table
and matrix, dashboard and planner at 1400 px and 390 px. No horizontal scroll, no JavaScript or
HTTP errors, the snap notes and "check position" markers render, the new warning icon draws. Two
blank icons on the dashboard (`fa-wheat-awn`, `fa-sack-dollar`) belong to existing cards and are
unrelated (Font Awesome 6.0.0-beta3 lacks them).

Performance against the real OSRM (3 worker processes of 2 threads, 60 s each, mixed single,
comparison and list requests, 12 distinct start points; `loadtest/results/real_u*.json`):

| Users | Requests | Req/s | Median (single / compare) | P95 (single / compare) | Errors | Cache hit | OSRM CPU / peak RAM | ERP worker CPU | DB queries per request (single / compare) |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 1,058 | 17.5 | 53 / 72 ms | 161 / 157 ms | 0 | 28% | 7.6% of a core / 125 MB | 18% | 14 / 21 |
| 20 | 1,858 | 30.5 | 90 / 143 ms | 389 / 532 ms | 0 | 37% | 15.8% / 108 MB | 43% | 12 / 21 |
| 30 | 3,149 | 50.9 | 46 / 88 ms | 169 / 174 ms | 0 | 47% | 15.6% / 109 MB | 47% | 9 / 21 |

All answers were by road, none throttled, none estimated. Run to run variation on this 8-thread
laptop (which also hosts the database and the test harness) is large: the 20-user p95 is higher than
the 30-user p95. These numbers show the integration holds at 30 users on one PC; they are not a
production capacity claim, because production hardware, worker count and database differ.

## 7. Staging

Staging means the same code with the environment of section 2, a private OSRM next to it, and the
staging database. Steps, none of which have been run:

1. Copy the OSRM folder (bin, profiles, scripts, graph) to the staging host; run start.ps1 (or the
   Linux equivalent), then health.
2. Set the section 2 environment on the staging app only.
3. Deploy the branch to staging. Migrations 0092 to 0094 apply (additive, reversible). Only with
   approval.
4. `python manage.py check --deploy`, then `routing_snap_report --csv` against the staging farms.
5. Walk the screens (section 8) on a desktop and a phone; run the live test module with
   `OSRM_LIVE_URL`, and `load.py --real-osrm`.
6. Stop OSRM and confirm labelled estimates appear and recover on restart.
7. Sign-off by the person who owns the farm master.

## 8. Production deployment checklist (not to be started without separate approval)

Before: farm-gate accuracy validation scored (section 9); every farm from `routing_snap_report`
checked; production OSRM host chosen (RAM at least 4 GB free for the 2.5 GB graph and the build; the
dev PC has 7.6 GB); firewall and proxy designed; backup of the production database taken;
`ROUTING_ALLOW_PUBLIC_SERVICE=False` ready.

Deploy: start OSRM and pass health; set production environment; deploy the release (migrations run
at deploy); `check --deploy`; one known distance from the planner must read "By road".

Monitor: OSRM `status.ps1`/health every minute (watchdog), `routing_usage` daily for calls,
refusals and refunds, the ERP log for "routing provider failed", the share of answers labelled
estimates (should be near zero), free disk where the graph lives.

Rollback: set `ROUTING_PROVIDER=straight` (every figure becomes a labelled estimate immediately) or
point `OSRM_BASE_URL` back; the code is additive and migrations 0092 to 0094 reverse cleanly. Map
rollback: start OSRM on the previous graph folder (see the OSRM project's README).

Recovery: OSRM down: the ERP shows labelled estimates and the breaker retries by itself; run
start.ps1. Wrong distances reported: run `routing_snap_report`, compare with a measured trip, check
the OSM road.

## 9. Known limitations

- Farm-gate accuracy is not validated. No farm-gate GPS or measured distances exist yet; the
  20-trip framework (the OSRM project's `validation` folder) is ready. Until then nothing here certifies accuracy.
- Accuracy is bounded by OpenStreetMap: missing village tracks or gates cause large snaps or
  detours. There is no live traffic.
- The map covers Uttar Pradesh only. A farm in another state is refused as outside the map or
  flagged far; extend the extract before adding such farms.
- A genuine NoRoute could not be produced from this map (600 random points all connected), so that
  code is tested with a mocked reply only.
- The Google and openrouteservice providers are unchanged, legacy and unapproved.
- The existing test `user.tests.test_cache_busting` fails on the base branch: css/style.css,
  css/design-system.css and js/main.js were committed on 18-12-2026 without bumping the version
  stamp in templates/base.html (last committed 17-12-2026). This branch touches none of them. It
  needs a one-line stamp bump on the base branch; it was not suppressed or edited here.
- The production gunicorn setting for worker and thread counts is unverified; the per-worker
  routing cap follows GUNICORN_THREADS.
