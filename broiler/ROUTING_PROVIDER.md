# Routing provider: production setup

The Map & Route Planner and the Farm Distance Finder measure roads through
`broiler/services/routing.py`. Every call is made by the server; no key reaches
a browser or the phone app.

The default is the OSRM project's public demo server. It is for development and
testing only, has no live traffic and offers only the fastest route.

## Status: nothing paid is switched on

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

Before choosing, read the provider's current price list and terms. Saved routes
store the distances and the route line, and some providers restrict storing
their results.

## Settings

| Variable | Meaning | Default |
|---|---|---|
| `ROUTING_PROVIDER` | one of the above, or `straight` | `osrm` |
| `ROUTING_API_KEY` | secret; set it in the host's environment, never in git | empty |
| `ROUTING_BASE_URL` | your own OSRM or openrouteservice server | empty |
| `ROUTING_TIMEOUT` | seconds to wait for an answer | 20 |
| `ROUTING_DAILY_LIMIT` | calls a day (a table counts each cell); 0 is no limit | 0 |
| `ROUTING_CACHE_SECONDS` | how long an identical question is answered from memory | 3600 |
| `ROUTING_ALLOW_STRAIGHT_FALLBACK` | show labelled estimates when the provider fails | True |
| `ROUTING_ALLOW_PUBLIC_SERVICE` | False refuses the public demo server | True |

## Production checklist

Do not tick these from a development machine, and do not run any of it without
approval of the provider and its cost.

1. A provider is chosen and approved, with its monthly cost and its terms on
   storing results read (saved routes keep distances and the route line).
2. A key restricted to the server's address (or a self-hosted server) exists.
3. Environment on the host, not in git: `ROUTING_PROVIDER`, `ROUTING_API_KEY` or
   `ROUTING_BASE_URL`, `ROUTING_DAILY_LIMIT` (set a number: 0 means no limit),
   `ROUTING_CACHE_SECONDS`.
4. A spending cap and an alert in the provider's own console.
5. `ROUTING_ALLOW_PUBLIC_SERVICE=False`, only after step 3.
6. `GEOCODING_PROVIDER` is `google`, your own server, or `off`, with
   `GEOCODING_API_KEY` or `GEOCODING_BASE_URL` set, and `GEOCODING_USER_AGENT`
   identifying the company.
7. `python manage.py check --deploy` shows no `broiler.W001`.
8. Migrations `0092` and `0093` are applied by the normal release step. They only
   add two tables (pickup points and the daily routing count).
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
- Provider says the limit is reached: no more calls for a minute.
- `ROUTING_DAILY_LIMIT` reached: no more calls until the next day.
- Saving a route while the provider is down is refused if the route on screen
  was a road route, so an estimate never replaces it silently.

How it is told apart on screen: a road answer says "By road" or "Road
distance"; a fallback says "estimate" in the finder, the widget, the planner,
Route History, the phone app and the Excel/PDF exports. In the finder and the
dashboard widget the route line is also drawn dashed instead of solid.

The cache is per server process. The daily count is in the database
(`RoutingUsage`) and is shared by all of them.

## Traffic

No provider is asked for live traffic. Screens show when the figures were
calculated and say that traffic is not included.

Address search (`GEOCODING_PROVIDER`) has the same split: the public Nominatim
server is for light use; use `google` or your own server, or `off`.
