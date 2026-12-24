# Security audit: Farm Distance Finder and Broiler Tools & Utilities (Phase 4)

> **Updated 22-12-2026 (Phase 2, routing infrastructure hardening).** The original findings below
> are kept as written. Each one that Phase 2 changed has an "Update" paragraph under it saying what
> was done and what was tested; the conclusions in those paragraphs replace the earlier ones.
> Phase 2 changes are uncommitted in the worktree and nothing has been deployed.

Scope: the first version of the feature against origin/main 4baedc34. Method: code reading of every view, the
phone API views, the scripts and the settings; the automated tests listed in the test report;
and a clean rebuild from the committed tree (133 feature tests pass). No production system was
contacted. No unrelated security changes were made or proposed outside this module.

## Findings by severity

No critical findings. No high findings in the security sense. One blocker for paid activation
is in the routing provider assessment (the Google adapter uses the legacy API).

### Medium

M1. The planner's endpoints that spend routing quota have no per-user rate limit.
- Where: farm_route_calculate, farm_distances_from_start (a GET, called on every start-point
  change, asks the road table for every visible farm), route_update and route_recalculate in
  broiler/views_route_planner.py, and their phone equivalents. Only the finder (40 requests a
  minute per login) is limited.
- Effect: one login, or one script with a valid session, can use up ROUTING_DAILY_LIMIT for
  everybody, so everyone gets labelled estimates until the next day. With a paid provider and
  ROUTING_DAILY_LIMIT left at its default of 0 (no limit) the cost has no ceiling.
- Needed before any paid provider: a shared per-user throttle on those endpoints, and a rule that
  a paid provider cannot start with a limit of 0 (see M2). Not changed here.
- **Update (Phase 2): resolved in code, tested.** Every endpoint that can spend quota (single farm,
  compare, matrix, farms in range, planner calculate, planner save, route recalculate, route edit,
  address search, and the phone app's versions, which call the same functions) now takes a shared
  per-login request rate (40 a minute) and per-login unit allowances (minute, day, and a share of the
  company day, default 25%), counted in PostgreSQL. Tests: test_routing_control (UserLimitTests,
  EndpointLimitTests incl. phone paths, WorkersTests with threads on separate connections) and a
  load test with 30 users and one greedy user (docs/farm-distance/05).

M2. A paid provider can be switched on with no daily limit and no warning.
- ROUTING_DAILY_LIMIT defaults to 0, meaning unlimited. The deployment check broiler.W001 warns
  about the public OSRM server but nothing warns about "paid provider and limit 0".
- Needed: a second deployment check, and the runbook below makes the limit a required step.
- **Update (Phase 2): resolved in code, tested.** A paid provider (google, hosted openrouteservice)
  and Google address search now fail closed: without a key and a daily limit above 0 the provider
  refuses to be created (no call can be made) and `manage.py check` reports error broiler.E001, which
  stops `migrate`/`runserver`. Tests: PaidProviderTests. Note that gunicorn alone does not run
  Django's checks; the runtime refusal is what holds there.

M3. Rate limit and cache are per server process.
- The ERP uses the in-memory cache of each gunicorn worker. The finder's 40-a-minute limit is
  therefore 40 times the number of workers, and the one-hour answer cache is not shared, so it
  saves less and is lost on restart. The daily quota is in the database and is shared (good).
- The finder limit counts requests, not cost: one compare of 500 farms counts the same as one
  single-farm distance but is charged 500 elements to the quota.
- Needed: a shared cache (database or Redis) if cost control matters; counting by cost.
- **Update (Phase 2): resolved in code, tested.** The rate limit, the allowances and the road-answer
  cache are PostgreSQL tables shared by all workers (broiler_routinguserusage, broiler_routingusage,
  broiler_routingcacheentry; migration 0094). Limits count cost units (a table of 8 farms counts 8),
  not requests, and never anything sent by the browser. Redis was not needed. Residual: the tables
  are written on every request (about 12 to 21 queries per routing request, measured), which is
  acceptable at this scale but is the reason to move to Redis if traffic grows ten-fold.

### Low

L1. Address-search errors keep the original exception chained (raise ... from exc in
broiler/services/geocoding.py). A connection error's text can contain the request address, and for
Google geocoding that address contains the API key. Nothing logs it today (views return only the
message), but an error reporter added later could capture it. The routing code already hides the
chain and has a test for it; geocoding has neither. Also: the default User-Agent does not
identify the company, which the Nominatim policy requires for real use.
- **Update (Phase 2): chain fixed.** Geocoding errors are now raised `from None`, with a test that
  neither the message nor the logs carry the key. The default User-Agent is unchanged: set
  GEOCODING_USER_AGENT before real use (documented in ROUTING_PROVIDER.md).

L2. The farm list, pickup-point list and farm-by-id reads are not rate limited. They read the
database only, so the effect is load, not cost.

L3. The widget's escape helper does not escape single quotes (the finder's does). No
single-quoted attribute was found in the widget, so there is no exploit today; it should match.
- **Update (Phase 2): fixed.** The widget's escape helper now also escapes single quotes; a jest test
  feeds a farm name containing markup and checks it appears as text.

L4. Requests that fail validation are not counted by the finder's throttle (validation runs
first). Harmless.

### Information

I1. The satellite, hybrid and terrain layers are fixed to Esri URLs in the finder and the planner;
they ignore MAP_TILE_URL. Changing the tile provider later needs a code change in two scripts.

I2. Route reading follows the existing "any place" rule: a saved route that has no branch is
visible to users who can see Route History. Planner routes created by this code fill the branch
when all their farms share one; routes with farms of several branches stay branchless. Known and
accepted earlier; it is the same as before this work.

I3. mobile/google-services.json (a Firebase client key) is tracked in the repository. It is not
part of this branch and is not secret in the sense a server key is, but it should be restricted to
the app's package in the Firebase console. Reported, not touched.

I4. A page-level sideways scroll of about 85 px at 1250 px comes from the existing top-bar clock.
Not caused by this work.

## Checks that passed

Farm Distance Finder
- Branch and farm scope: the farm list, distance, compare, matrix and export all resolve farms
  through the data-scope helper. A farm of another branch gives 403 on every endpoint (tests:
  another_branch_s_farm_cannot_be_measured_by_id, finder_refuses_the_other_branchs_farm_everywhere).
- Tab rights: a login without the tab is refused; the three read-only POST endpoints need View
  only; saving a pickup point needs Add; export needs Print (registry-driven; tests present).
- Pickup point ownership: every read, rename and delete is filtered by the owner; another
  login gets "not found" (tests present, including the cross-branch set).
- Input validation: coordinates are range-checked and (0,0) refused; farm id lists are
  de-duplicated and capped (500 compare, 100 matrix, 10 origins); bad JSON is refused; unknown
  route choices are refused rather than ignored.
- Rate limit: 40 a minute per login on search, reverse, calculate, compare, matrix and export
  (but see M1 and M3).
- Export: spreadsheet cells are written as text so a farm named "=HYPERLINK(...)" is not run as
  a formula; estimated figures are labelled in both file types.
- CSRF: no endpoint is exempt; a forged cross-site POST is refused (test present).

Map & Route Planner
- Server-side recalculation: figures, labels and pins in a saved route come from the server, not
  from the posted values. An estimate cannot replace a road route silently.
- Farm id validation and cross-branch refusal on create, edit, template and load; 12 cross-branch
  tests.
- Ownership and rights: edit and delete need their own rights; a route with a farm you cannot see
  is not yours to change; other-branch routes return not found.
- Driven (started or completed) routes cannot be edited or deleted; a cancelled one can be
  deleted but not edited; a stale screen cannot overwrite a newer edit (version check).
- Audit: every edit and delete is recorded with the user.

Dashboard widget
- Shown only to logins holding the finder tab (test present); data comes from the same finder
  endpoints, so branch filtering and rights are the finder's.
- Cached data isolation: the answer cache is keyed by coordinates and route choice only. It holds
  no user data, and the farm id is checked for the asking user before any cache lookup, so no one
  can read an answer for a farm they cannot see.

Mobile app
- All phone endpoints require authentication (IsAuthenticated on the shared base view) and then
  apply the same right and scope checks as the web (phone tests: view-only cannot open the
  editor; other branch's round not found; forged farm refused).
- Phone edit sends only name, date, farm ids and a version; start point, mode, branch and
  supervisor are taken from the saved route.
- Session validation is the app's existing device-bound token (DeviceJWTAuthentication, checked
  against the session the token came from) plus session authentication, which this work did not
  change. The only rate limit on the phone API is on sign-in; the route screens have none (M1).
  Error handling follows the app's existing pattern. A refused or failed save is shown to the person and leaves the route
  unchanged (tests present).

## Not covered

- No penetration test was run. (Phase 2 added a load test against a stand-in routing server on this
  machine; it is a capacity and fairness test, not a security test.)
- The browser scripts were reviewed, not scanned by a tool.
- Dependency vulnerability scanning was not part of this task.
