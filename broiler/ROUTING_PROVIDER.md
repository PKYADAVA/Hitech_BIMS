# Routing provider: production setup

The Map & Route Planner and the Farm Distance Finder measure roads through
`broiler/services/routing.py`. Every call is made by the server; no key reaches
a browser or the phone app.

The default is the OSRM project's public demo server. It is for development and
testing only, has no live traffic and offers only the fastest route.

## Status: nothing paid is switched on

Phase 2 (routing infrastructure hardening) changed how routing is protected. The
short version, with the detail in the sections below:

- A **paid provider cannot start without an explicit daily limit** (`ROUTING_DAILY_LIMIT`
  above 0). The check runs at start-up and in `manage.py check`, so a bad setting
  stops the release instead of running unlimited.
- The daily allowance, each login's allowance and the request rate are counted in
  **PostgreSQL**, so they hold however many gunicorn workers there are.
- Every provider call has an **8 second** limit, one safe retry for network faults
  only, a shared circuit breaker and a per-worker cap on routing calls.
- Road answers are cached in a **shared table**, one asker per identical question.
- A straight-line figure is **never shown as a road distance**. It is labelled an
  estimate on every screen, with the reason.

The code ships with the public OSRM demo server and the public Nominatim
address search. Both are for development and demonstration. No paid provider is
configured, no key is stored in the repository, and no call that costs money is
made until someone with authority sets `ROUTING_PROVIDER` and a key in the
host's environment. Choosing and funding a provider is a business decision that
is still open.

### Why the public services are not for production

- OSRM demo server (router.project-osrm.org): its usage policy allows light,
  non-commercial use only, with no uptime promise, no live traffic and no
  support. A daily route-planning workload for a company is outside that.
- Nominatim (nominatim.openstreetmap.org): the OpenStreetMap usage policy
  allows at most one request a second, requires an identifying User-Agent,
  asks for results to be cached, and forbids heavy or bulk use. Set
  `GEOCODING_USER_AGENT` to your own contact before any use that is not a demo.
- Both send the coordinates or address typed into the screen to a third party.
  Pickup points, farm coordinates and searched addresses leave the server. Tell
  whoever approves the provider.

Re-read both policies before relying on them; they change.

## Choose a provider

| `ROUTING_PROVIDER` | Needs | Route choices | Notes |
|---|---|---|---|
| `osrm` with `ROUTING_BASE_URL` | your own OSRM server | fastest | no per-call charge |
| `openrouteservice` | `ROUTING_API_KEY` | fastest, shortest, avoid tolls, avoid highways | has a free tier with daily limits |
| `google` | `ROUTING_API_KEY` | fastest, avoid tolls, avoid highways | billed per request and per table cell |

### Self-hosted OSRM

The company's own OSRM (a separate project kept outside this repository; built from the
Uttar Pradesh OpenStreetMap extract) is used by setting only:

    ROUTING_PROVIDER=osrm
    OSRM_BASE_URL=http://127.0.0.1:5000        # or ROUTING_BASE_URL, which wins if both are set
    ROUTING_ALLOW_PUBLIC_SERVICE=False         # so it can never fall back to the public demo server

The service is private (127.0.0.1, or a private network address behind a firewall). OSRM answers
"Ok" for a point nowhere near a road, so the ERP checks every position before sending it
(`ROUTING_BBOX`) and how far the router moved each one (`ROUTING_SNAP_WARN_M` 50,
`ROUTING_SNAP_REVIEW_M` 150, `ROUTING_SNAP_REJECT_M` 1000 metres). The details, the staging plan
and the production checklist are in `docs/farm-distance/06_OSRM_INTEGRATION.md`.

Before choosing, read the provider's current price list and terms. Saved routes
store the distances and the route line, and some providers restrict storing
their results.

## Settings

Provider and cost:

| Variable | Meaning | Default |
|---|---|---|
| `ROUTING_PROVIDER` | one of the above, or `straight` | `osrm` |
| `ROUTING_API_KEY` | secret; set it in the host's environment, never in git | empty |
| `ROUTING_BASE_URL` | your own OSRM or openrouteservice server | empty |
| `ROUTING_DAILY_LIMIT` | cost units a day for the whole company (a table counts each cell). **Must be above 0 for a paid provider** (`google`, hosted `openrouteservice`); the system will not start otherwise. For a self-hosted server 0 means no limit. | 0 |
| `ROUTING_CACHE_SECONDS` | how long a road answer is kept and shared | 3600 |
| `ROUTING_ALLOW_STRAIGHT_FALLBACK` | show labelled estimates when the provider fails | True |
| `ROUTING_ALLOW_PUBLIC_SERVICE` | False refuses the public demo server. **Defaults to the DEBUG setting: on in development, off on a production server**, where with no private OSRM every distance is a labelled straight-line estimate | follows `DEBUG` |
| `GEOCODING_PROVIDER` | `nominatim`, `google`, your own server, or `off`. **Defaults to `nominatim` in development and `off` on a production server** (the public server asks for an identifying contact in `GEOCODING_USER_AGENT`, which only the owner can give) | follows `DEBUG` |
| `GEOCODING_DAILY_LIMIT` | address look-ups a day; **must be above 0 for `GEOCODING_PROVIDER=google`** | 0 |

Per login (so one person cannot use the day's allowance up):

| Variable | Meaning | Default |
|---|---|---|
| `ROUTING_USER_MAX_SHARE_PERCENT` | the most of the day's allowance one login may use | 25 |
| `ROUTING_USER_DAILY_UNITS` | the most units one login may use a day (the lower of this and the share applies) | 5000 |
| `ROUTING_USER_MINUTE_UNITS` | the most units one login may use in a minute. A single request bigger than this is let through when the login's minute is clear (it then uses the whole minute); anything after it that minute waits | 600 |
| `ROUTING_USER_REQUEST_MAX_UNITS` | the most units one request may cost. Above this (or above the login's whole day, or the whole day's allowance) a request is refused at once, with the numbers and how many farms would fit; 0 switches it off | 2500 |
| `ROUTING_USER_REQUESTS_PER_MINUTE` | routing requests one login may make in a minute | 40 |
| `ROUTING_WARN_PERCENT` | an alert is raised when the day's allowance passes this share | 80 |

Time and protection:

| Variable | Meaning | Default |
|---|---|---|
| `ROUTING_TIMEOUT` | seconds to wait for an answer (read time-out) | 8 |
| `ROUTING_CONNECT_TIMEOUT` | seconds to wait to connect | 4 |
| `ROUTING_RETRIES` | extra tries after a network fault or a 502/503/504 | 1 |
| `ROUTING_BACKOFF_SECONDS` | first wait before a retry; doubles, with jitter | 0.4 |
| `ROUTING_REQUEST_BUDGET_SECONDS` | one web request stops asking the provider after this long | 20 |
| `ROUTING_MAX_CONCURRENT` | provider calls (and waits for one) one worker may hold at once | `GUNICORN_THREADS` - 1 |
| `ROUTING_GATE_WAIT_SECONDS` | how long a request may wait for a place before it is told "busy" | 1 |
| `ROUTING_BREAKER_FAILURES` / `ROUTING_BREAKER_SECONDS` | failures in a row that stop calls, and for how long | 3 / 30 |

## Mandatory daily limit

Paid providers (`google`, and `openrouteservice` on its hosted address) **fail
closed**. With no `ROUTING_API_KEY`, or with `ROUTING_DAILY_LIMIT` at 0 or unset, two
things happen. First, `python manage.py check` reports `broiler.E001` with the
variable to set; Django runs that check at the start of `migrate` and
`runserver`, so a release whose migrate step runs with an unlimited paid provider
stops there. Second, whatever the check, the provider itself refuses to be created,
so no paid call can be made and every screen shows labelled estimates and the same
sentence. (gunicorn does not run Django's checks by itself, which is why the
runtime refusal exists as well.) Google address search has the same rule with
`GEOCODING_DAILY_LIMIT`. The free demo services stay available for
development only (`ROUTING_ALLOW_PUBLIC_SERVICE`).

One limit per provider can differ from the company limit through
`ROUTING["PROVIDER_LIMITS"]` in settings, for example `{"google": 4000}`.

The company allowance and each login's allowance are separate counters. A request
takes units from three counters in one database transaction (the login's minute,
the login's day, the company's day) with a conditional `UPDATE`, so two workers
cannot both take the last unit. A provider call that gets no answer gives its units
back. A call the provider answered (including a refusal such as 429 or 400) does
not. The count comes from the server's own work, never from anything the browser
or the phone sends.

When 80% (`ROUTING_WARN_PERCENT`) and again when 100% of the day's allowance is used
an alert is raised once. When the company allowance is used up, screens show
labelled estimates (if fallback is on) or a clear message, until 12:00 am local
time. A login that used its own share sees "Your own routing allowance for today is
used up" while others continue.

`python manage.py routing_usage` prints the day's units, calls, denials and the
busiest logins; `--purge` removes old counter rows. The same tables are visible
read-only in the admin (Routing usage, Routing user usage).

## Protected endpoints

Single farm, compare, matrix, farms in range, planner calculate, planner save,
route recalculate, route edit, the phone app's versions of all of these, and the
address search all take the same checks: a per-login request rate, then the login's
unit allowances, then the company's. The phone app calls the same functions as the
website, so a login has one allowance, not one for each.

## What each limit answers

| Situation | What the user sees |
|---|---|
| more than 40 routing requests in a minute | "Too many requests in one minute. Wait a moment and try again." (429) |
| this login's allowance used | "Your own routing allowance for today is used up. It starts again at 12:00 am." |
| company allowance used | "Today's routing allowance for everyone is used up." plus a labelled estimate |
| provider slow or down | a labelled estimate with the reason (for example "did not answer within 8 seconds") |
| worker has no routing place | "Routing is busy right now. Try again in a moment." as a labelled estimate |

## Keeping slow routing away from the ERP

A slow or failing provider must not hold the threads the rest of the ERP needs.
What is built, inside the existing web workers and PostgreSQL (no new service):

1. 8 s read and 4 s connect time-out on every call, one retry only for network
   faults and 502/503/504, with growing waits. Quota and validation answers (429,
   400-series) are never retried. A timeout is not retried: it used the whole wait.
2. A per-worker cap (`ROUTING_MAX_CONCURRENT`, default one less than the worker's
   threads) on requests that call the provider or wait for another request's answer.
   Extra requests wait at most 1 s, and only as many may wait as there are places;
   the rest are answered at once with a labelled estimate.
3. A shared circuit breaker: 3 failures in a row stop calls to that provider for 30 s
   for every worker.
4. One web request stops asking the provider after 20 s in total.
5. Identical questions asked together are answered by one provider call
   (PostgreSQL advisory lock), the others read the result.

Sizing: leave at least one thread free. With `GUNICORN_THREADS=2` routing gets one
place per worker, which serialises provider calls (about 6 a second with a 150 ms
provider). For a busier site raise `GUNICORN_THREADS` to 4 so routing gets three.

### Recommendation on a job queue (not built)

A queue (Celery, Redis) would move every road lookup out of the web request, but a
person is waiting for the number, so the web request would still wait for it. The
gains (no thread held while waiting, retries after a restart) are covered here by
the places, the breaker and the time-outs, and the load test in
`docs/farm-distance/05_TEST_AND_CI_REPORT.md` shows the ERP's other pages stay
responsive. Add a queue only if (a) route recalculation of many saved rounds in the
background is wanted, or (b) measured thread waits stay high after the sizing above.
If so, the smallest step is a database job table with a management-command worker
under the same host's supervisor, not a new broker. Self-hosting OSRM (see below)
removes the per-call cost and most of the latency and is a better first move than a
queue.

## Shared cache

Road answers are stored in the table `broiler_routingcacheentry`, shared by every
worker. The key holds the provider and its address, the kind of question, the route
preference and the coordinates (rounded to 5 decimal places), and nothing about the
user, so one person's lookup serves another's but nothing else about them is shared.
Changing the provider or its address changes the key, so old answers are not reused.
Only road answers are kept; estimates never are. A live-traffic answer is kept 5
minutes, others for `ROUTING_CACHE_SECONDS`. Every answer carries `calculated_at`,
which the screens show, so a remembered figure says when it was measured.

Rows past their expiry are removed a little at a time while the system runs and by
`routing_usage --purge`.

## Production checklist

Do not tick these from a development machine, and do not run any of it without
approval of the provider and its cost.

1. A provider is chosen and approved, with its monthly cost and its terms on
   storing results read (saved routes keep distances and the route line).
2. A key restricted to the server's address (or a self-hosted server) exists.
3. Environment on the host, not in git: `ROUTING_PROVIDER`, `ROUTING_API_KEY` or
   `ROUTING_BASE_URL`, `ROUTING_DAILY_LIMIT` (a number above 0: a paid provider
   will not start without it), `ROUTING_CACHE_SECONDS`.
4. A spending cap and an alert in the provider's own console.
5. `ROUTING_ALLOW_PUBLIC_SERVICE=False`, only after step 3.
6. `GEOCODING_PROVIDER` is `google`, your own server, or `off`, with
   `GEOCODING_API_KEY` or `GEOCODING_BASE_URL` set, and `GEOCODING_USER_AGENT`
   identifying the company.
7. `python manage.py check --deploy` shows no `broiler.W001`.
8. Migrations `0092`, `0093` and `0094` are applied by the normal release step. They
   add the pickup points table, the daily routing count, and (0094) the shared cache
   table, the per-login counters and four new count columns on the daily table.
   0094 changes no existing data and can be reversed.
9. One known distance is checked from the planner; the screen must say "By road"
   and not "estimate".
10. After a week, compare the day count in the `RoutingUsage` table with the
    provider's invoice.

## Order of work

1. Create the key with the provider and restrict it to the server's address.
2. Set `ROUTING_PROVIDER`, `ROUTING_API_KEY` and `ROUTING_DAILY_LIMIT`.
3. Also set a spending cap in the provider's own console.
4. Check one known distance from the planner.
5. Set `ROUTING_ALLOW_PUBLIC_SERVICE=False`.

Setting step 5 before step 2 leaves every distance a straight-line estimate.
`python manage.py check --deploy` warns (`broiler.W001`) while the public server
is in use.

## Behaviour when something goes wrong

- No answer, a refusal or an unreadable reply: a straight-line estimate,
  labelled as one. Estimates are not cached.
- Provider says the limit is reached (429): no more calls for a minute, for all workers.
- `ROUTING_DAILY_LIMIT` reached: no more calls until 12:00 am local time (Asia/Kolkata).
- Saving a route while the provider is down is refused if the route on screen
  was a road route, so an estimate never replaces it silently.

How it is told apart on screen: a road answer says "By road" or "Road
distance"; a fallback says "estimate" in the finder, the widget, the planner,
Route History, the phone app and the Excel/PDF exports. In the finder and the
dashboard widget the route line is also drawn dashed instead of solid.

The cache and every count are in the database and shared by all workers.

## Traffic

No provider is asked for live traffic. Screens show when the figures were
calculated and say that traffic is not included.

Address search (`GEOCODING_PROVIDER`) has the same split: the public Nominatim
server is for light use; use `google` or your own server, or `off`.
