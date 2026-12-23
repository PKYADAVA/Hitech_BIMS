# PR 50 review fixes (findings A to E)

Written after the read-only code review of PR 50. It records what was confirmed, what was
changed and what is still a risk. Nothing here has been deployed.

## A. Real farm position in a public repository

**Confirmed.** `docs/farm-distance/loadtest/trips.csv` (two rows) and `broiler/test_osrm_integration.py`
(one constant) held the 7-decimal position of one real farm gate. The repository is public.

**Fix.** Both now use a rounded synthetic point near Gorakhpur (26.7600, 83.3600), checked to
sit 3 m from a road on the local OSRM, so the live tests keep their meaning. The trip list says
the row must be replaced by a measured farm gate before the accuracy test. The load-test
scripts no longer hard-code one machine's folders: the Python, repository and `.env` come from
`FD_PYTHON`, `FD_REPO` and `FD_ENV_FILE`, with defaults taken from the script's own folder.

**Searched and clear.** Real farm, branch and shed names read from the local development
database were looked for in every line the branch adds: only the one farm above matched.
Town coordinates (Akbarpur, Ayodhya and so on) are public geography. The OSRM guide names the
folder of the separate OSRM project on the development machine; that is not a secret and was left.

**Where the old value still lives: commits `1b333542` and `00daecfe`, both pushed.**
A new commit that removes it does not remove it from those two, and both are on
`origin/feature/farm-distance-finder` and in PR 50. No other branch, tag or ref has it.

### History clean-up plan (needs separate approval; nothing below has been run)

Goal: the value is in no commit that can be reached from a branch we keep, and GitHub is asked
to drop its cached copies.

1. **Do not merge PR 50 as it stands.** Merging, even squashed, leaves the two commits
   reachable through the PR's own ref.
2. Land the fix commits locally first (this change set, after review).
3. Build a clean copy of the history on a **new branch name**, so no force-push is needed:
   - `git switch -c feature/farm-distance-finder-clean origin/main`
   - Re-create the commits with the two files corrected at the commit that introduced them.
     Either `git filter-repo --replace-text` on a throw-away clone (install it only on
     the person's go-ahead), or `git filter-branch --tree-filter` on a throw-away local
     branch. Merge commits can be dropped by merging current main once at the end.
   - Prove it: `git diff feature/farm-distance-finder feature/farm-distance-finder-clean`
     must show nothing except the intended edits, and a `git log --all -S<value>` search for
     each of the two numbers (kept in the maintainer's notes, not in this repository) must
     print nothing.
4. Push only the new branch, open a new PR, link it from PR 50.
5. Close PR 50 with a comment and delete `origin/feature/farm-distance-finder`.
6. **GitHub keeps the old commits** reachable by their hash and through `refs/pull/50/*`
   until its garbage collection. Ask GitHub Support to remove the cached views and run
   garbage collection for the repository (their "sensitive data" request). Until they confirm,
   assume the value is readable by anyone with the old hash.
7. Anyone who cloned or forked in the meantime still has it; that cannot be undone.

Alternative if the exposure is judged acceptable (one farm gate, no name beside it that is
not already a demo name on main): force-push the cleaned branch over the same name. This
still needs step 6 for the old hashes, and it rewrites a branch other people may have fetched.

**Remaining risk:** the exposure since the push (a few hours on 23-12-2026) cannot be reversed.
Decide whether that position is sensitive enough to warrant steps 3 to 6.

## B. A request bigger than the per-minute cap

**Confirmed.** The default minute cap is 600 units and `_take` allowed a charge only when
`current <= cap - units`, which can never be true for a single call costing more than the cap.
A table of 7 pickup points by 90 farms costs 630, and the planner's 25-point matrix costs
625, so they were refused on every try with "wait a minute", which never helped. A table is
also asked in several calls, so even a legal total could be refused halfway, after the first
calls had been paid for.

**Fix** (`broiler/services/routing_control.py`, `farm_distance.py`):

- The minute is a *rate*, so the request that finds the login's minute **clear** is let
  through whatever its size; everything after it that minute is held to the cap. The same
  single conditional UPDATE decides, so two workers cannot both take a clear minute (tested
  with two real threads). Small requests are unchanged.
- A new hard ceiling, `ROUTING_USER_REQUEST_MAX_UNITS` (default 2500, one full OSRM table), plus
  the login's whole day and the day's allowance for everyone, is checked first. A request
  above any of them can never succeed, so it is refused at once with a sentence like
  "This needs 3,000 road lookups (10 pickup points x 300 farms), but the most one request may
  use is 2,500. Choose at most 250 farms for 10 pickup points, or fewer pickup points." Nothing
  is charged and no ruler stands in for it.
- A table asked in several calls takes the minute **once**, up front (`admit_request`); the
  day's counters are still charged call by call, so the daily and company limits are never
  bypassed. A failed table hands the minute back. A second big table in the same minute is
  answered as a labelled estimate whose reason now gives the numbers.
- The "held" message now says how much of the minute is used and that a clear minute lets the
  request through, which is now true.

**Tests:** 630 units in a clear minute; the same again held, then admitted next minute; normal
small-request enforcement unchanged; the hard ceiling with numbers; request above a login's
day; the day and the all-users limit not bypassed by a clear minute; two-thread race; a
7 x 90 table by road; a 7 x 200 table in three calls (minute charged 1,400 once, day 1,400);
a 10 x 300 table refused without a provider call; a failed table refunds the minute.

**Remaining risk:** a login can use one oversize request a minute, so the minute is no longer
a hard 600 for that one request. The daily caps are the cost guard and are unchanged. If a
tighter rate is wanted, lower `ROUTING_USER_REQUEST_MAX_UNITS`. Self-hosted OSRM is not billed
yet still counts against the same caps; exempting it is a policy choice not made here.

## C. Google and OpenRouteService "no road" read as 0 km

**Confirmed in code.** Google `matrix` turned a missing figure into 0 and ORS `matrix` did
`round(v or 0, 3)`, so an unreachable farm looked like the closest one to the ordering
algorithms (OSRM already used `UNREACHABLE`).

**Provider behaviour, checked against what is published (no paid call was made):**
- Google Distance Matrix: an element whose status is not OK (`NOT_FOUND`, `ZERO_RESULTS`) has no
  distance or duration. The Google reference says the values may be undefined. A real zero
  arrives with status OK and a value of 0.
- OpenRouteService matrix: community reports show `null` where no route is found; the
  official reference does not state it. The fix treats any missing value as "no road", which
  is right whatever the reason, and a real 0 stays 0.

**Fix** (`routing.py`): both `matrix` methods map a missing figure to `UNREACHABLE`, for
distance and time. `table` already kept it as `None`. Google `route` with no route now raises
`RoutingPointError` ("no road route") instead of a general service error, so it is reported as
the positions' problem and no ruler is shown in its place, as OSRM's `NoRoute` already was.
Provider outages and quota answers still raise their own errors.

**Not verified live:** ORS and Google were not called. The ORS HTTP error for "no route" on a
single route request (it answers an error body, not an empty route) is not mapped here;
that needs a recorded real answer before it is changed.

## D. One unplaceable farm in an OSRM table

**Partly confirmed.** OSRM answers `NoSegment` for the whole table and names the first
position it could not place ("... for coordinate 2"; checked on the local OSRM with a radius
set). Without a radius, as this ERP calls it, OSRM snaps even a far-off point to the nearest road
(a Jaipur point came back 157 km away) and the existing snap-distance check already blanks just
that farm. So the case the review described needs a router set up with a snapping limit or a
position with no road at all. The code is now safe for both.

**Fix** (`OSRMProvider.table_detail`): the error carries the position's index. A destination
that cannot be placed is left out and the table is asked again without it (at most five times;
each retry is a real, charged call). Its column reads "no road" with a rejected snap, so the
screens name that farm and ask for the position to be corrected, and every other farm keeps
the router's figure. A pickup point that cannot be placed is still an error, now numbered.
A refusal that names no position is still an error. Coordinate validation and the 1,000 m
snap-distance rule are untouched.

**Tests:** one bad farm, two bad farms, every farm bad (no empty request), bad pickup point,
numbered pickup point among several, unnamed refusal, bounded retries, an ordinary table is
still one call, the table the screens use, and the far-snap check unchanged.

## E. Advisory lock and connection pooling (documented only)

**Mechanism.** `remembered` takes `pg_try_advisory_lock(key)` and later `pg_advisory_unlock(key)`
on a cursor of Django's connection. These are **session-level** locks: they belong to the
Postgres backend process that ran the statement.

**Safe when** the app talks to Postgres directly or through a pooler in *session* mode, with
Django's persistent connection: the lock and the unlock run on the same backend.

**Unsafe when** a pooler runs in *transaction* (or statement) mode, as many managed pools do by
default. Django runs these statements in autocommit, so each is its own transaction and can be
sent to a different backend: the lock is taken on one, the unlock does nothing on another,
and the first backend keeps the lock until it is recycled. The effect is limited: the lock
is per question, so only repeats of that identical question wait their full
`SINGLE_FLIGHT_WAIT_SECONDS` (12 s) while holding one of the worker's few routing places,
then compute for themselves. Answers stay correct; the cost is delay and busy routing places.

**Not established.** Nothing in the repository says whether production uses a pooler. The
settings read `DATABASE_URL` and set no `DISABLE_SERVER_SIDE_CURSORS`, which a transaction pool
needs, a weak hint that the app connects directly. Production was not accessed.

**Needed from the person who runs production (non-secret):** is the application's database
address a direct connection or a connection pool, and if a pool, its mode (session or
transaction)?

**Recommended fix if it is a transaction pool:** do not use session locks. Claim the question
with a row in the shared cache table (an INSERT that fails on the unique key, with a lease
time so a crashed worker's claim expires) and delete it when done. That is already how the
cache is shared across workers, needs no session state, and works behind any pooler.

## Other findings (recorded, not changed)

- **Google geocoding refund:** keep the reservation in `_google` and call `refund()` when the
  call fails with no answer, as routing does.
- **Invalid origins:** in `_matrix`, check `isinstance(o, dict)` before `.get` and raise the same
  400 sentence the other validation uses.
- **Pickup labels:** `farm_distance.table` validates origins with `validate_points`, so a bad pickup is
  called "The destination" or "Stop N". Validate each with `validate_point(o, "Pickup point N")`.
- **First-request refusal:** when the day's first request is already over the limit, the
  counter row is created inside the rolled-back transaction, so the denial is not counted and
  the "used up" alert is not sent. Create the row before the atomic block.
- **Timezone test:** the widget test now builds its expected text from the same instant in the
  local timezone. Alternatively pin `TZ` to Asia/Kolkata in Jest and assert the literal
  "10:30". Separately, the PDF and Excel stamp uses the server time zone while the widget
  uses the viewer's; decide which is wanted.
