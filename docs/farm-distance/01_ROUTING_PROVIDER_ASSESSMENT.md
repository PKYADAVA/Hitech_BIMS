# Routing provider assessment (Phase 2 and Phase 7 costs)

Status: preparation only. No provider was activated, no paid call was made, no key was
changed. Written for the first version of the Farm Distance Finder.

How to read the figures. Three labels are used:

- VERIFIED: read from the provider's own page (or its own documentation) during this audit,
  via web search. Prices change; confirm on the live page before any commitment.
- NOT CONFIRMED: a search result said it, but the exact table or wording was not seen in full.
- ESTIMATE: my calculation or judgement. Not a quote.

## 1. A blocker found while reviewing the Google option

The code's "google" provider (broiler/services/routing.py, GoogleProvider) calls the older
Google endpoints: /maps/api/directions/json and /maps/api/distancematrix/json. It does not call
the Google Routes API (routes.googleapis.com, computeRoutes and computeRouteMatrix).

- VERIFIED (Google's legacy page, via search): Directions API (Legacy) and Distance Matrix API
  (Legacy) cannot be enabled on new Google Cloud projects. A project that does not already have
  them gets REQUEST_DENIED. Existing projects keep working and Google has announced no shutdown
  date.
- So, unless HiTech Farms already has a Google Cloud project with those two legacy APIs enabled,
  setting ROUTING_PROVIDER=google today would simply fail, and every screen would fall back to
  labelled straight-line estimates.
- Google's Routes API takes a POST body and a field mask, returns distanceMeters, and limits a
  matrix request to 100 elements. A new adapter (about the size of the existing GoogleProvider,
  plus tests) is needed. ESTIMATE: one to two days including tests. Not built; this task is
  preparation only.
- The same applies to Google geocoding if it were chosen for address search (that one is still
  available: Geocoding API is not legacy).

## 2. Provider comparison

| Topic | OSRM | OpenRouteService | Google Routes API | Straight-line fallback |
|---|---|---|---|---|
| What it is | Open source engine; public demo server or your own | Open source engine (HeiGIT); hosted API or your own | Paid managed service | A ruler (haversine) built into the code |
| Road accuracy | As good as the OpenStreetMap data you load | Same OSM data, slightly different cost model | Best on local roads; Google's own data (ESTIMATE, not measured here) | Not road distance. Always shorter than the road |
| India coverage | Whatever OSM has. Highways good; village lanes variable (ESTIMATE) | Same OSM data | Strong, incl. rural (ESTIMATE) | Everywhere, but wrong by the road detour |
| Traffic | None | None | Yes, on the paid traffic-aware tier. The code does not ask for it | None |
| Limits | Public demo: none published as a number, policy forbids heavy use. Own server: your hardware | Hosted free key: VERIFIED on its site: 2,000 directions and 500 matrix requests a day, 40 a minute (other pages in the same search showed different figures: NOT CONFIRMED). Own server: your hardware | Matrix: 100 elements per request (VERIFIED). Billed per element | None |
| Price | Public: free but demo-only. Own: server cost only | Hosted free key. Paid plans exist (price NOT CONFIRMED). Own: server cost | VERIFIED listing: Compute Route Matrix Essentials 10,000 free a month, then 5.00 per 1,000 for the first 100,000, falling at higher volume. Pro (traffic) 10.00 per 1,000. Tier edges beyond the first not confirmed | Free |
| Reliability | Public demo: no promise, can be offline or overloaded. Own: you run it | Hosted: no promise on the free key (NOT CONFIRMED). Own: you run it | Managed, with a service level for paying customers (terms to be read) | Cannot fail |
| Commercial rights | Public demo: VERIFIED that the policy forbids heavy use and it is a showcase; an older maintainer note says non-commercial only. Software and data licences allow own-server business use (OSM data needs attribution) | Hosted free key: NOT CONFIRMED whether commercial use is allowed (sources disagree). Own server: allowed, OSM attribution | Allowed under a paid account. VERIFIED: the Maps service terms (version dated 18-11-2025 seen) forbid using Directions, Distance Matrix and Geocoding content with a non-Google map. This ERP draws on Esri tiles. The Routes API clause was not found. Get a legal reading | Not applicable |
| Data privacy | Public demo: coordinates leave the server to a third party. Own server: nothing leaves | Hosted: coordinates leave. Own: nothing leaves | Coordinates leave, to Google, under its terms | Nothing leaves |
| Hosting | None (public) or a server (own) | None (hosted) or a Java server (own) | None | None |
| Integration in this code | Done, tested (OSRMProvider, with trip optimiser) | Done, tested (OpenRouteServiceProvider) | Adapter exists but for the legacy API only (see section 1) | Done, tested |
| Long-term upkeep | Own server: refresh the India map monthly, patch, monitor | Own server: same, heavier | None, but price changes and terms are Google's to change | None |

## 3. Recommendation A: paid managed provider

Google Routes API, with these conditions before it is used:

1. A Routes API adapter replaces the legacy one (section 1). Tests stay as they are.
2. A written legal reading of Google's terms on (a) using results beside non-Google (Esri)
   map tiles and (b) storing distances and route lines in saved routes. If the answer is no, either
   the map tiles must be Google's (cost and work) or this option is closed.
3. A budget cap and alert in the Google console and ROUTING_DAILY_LIMIT in the ERP.
4. The planner endpoints get per-user throttling first (see the security audit, finding M1).

Why Google: best road data for rural India (ESTIMATE), a service level, no servers to run.
Why not by default: running cost scales with use (section 5) and the terms question is open.

## 4. Recommendation B: self-hosted provider

Self-hosted OSRM on a small cloud server, in HiTech Farms's own DigitalOcean account:

- Needs only the Indian OSM extract (Geofabrik) processed with the OSRM car profile.
- No per-call cost, no daily limit needed (keep ROUTING_DAILY_LIMIT as a safety valve), no
  coordinates leave the company. This is the cleanest answer to the privacy question.
- Server size: OSRM's own wiki gives planet-scale car-profile figures (VERIFIED: about 123 GiB
  RAM and hundreds of GiB disk at planet scale, scaling roughly with extract size). It gave no
  India figure. ESTIMATE for India: building the data wants 16 to 32 GB of RAM (can be done on a
  larger machine for an hour and the result copied), serving wants 8 to 16 GB.
- Price: DigitalOcean memory-optimized, 16 GiB: NOT CONFIRMED, one page showed 84 a month and a
  2024 note showed 99 a month for a 2 vCPU 16 GB plan. ESTIMATE: 85 to 170 a month with backup,
  plus staff time: a few hours to set up, about an hour a month to refresh the map.
- Risks: village-road quality is whatever OSM has; no traffic; one more server to monitor. Check
  it on twenty known farm-to-farm trips (odometer or trusted driver figures) before relying on it.
- Fits the existing code with no new adapter: ROUTING_PROVIDER=osrm and ROUTING_BASE_URL=the
  company server. The public-service check (broiler.W001) then goes quiet.

OpenRouteService self-hosted is also possible (needs Java and more memory); OSRM is simpler and
is the one already optimised here (it has the trip solver the planner uses).

ESTIMATE of my preference for HiTech Farms: B first, for cost certainty and privacy, with Google
as a later add-on if the road quality test fails. This is a recommendation for you to decide,
not an action taken.

## 5. Estimated monthly cost, Google Routes (all ESTIMATE, not a quote)

Assumptions, stated so they can be changed:

- Pricing: Essentials SKU, 10,000 free a month, then 5.00 per 1,000 up to 100,000, 4.00 up to
  500,000, 3.00 up to 1,000,000, 1.50 up to 5,000,000 (the first tier is VERIFIED; the tier edges
  are assumed). Prices in US dollars. No traffic SKU. 26 working days.
- Every one of the 10, 20 or 30 users uses the tools every working day. That is a deliberate
  upper bound; if only a third do, divide by three (the free allowance then matters more).
- One unit of use is a matrix element (one origin to one destination) or one route call:
  - Light day: 5 single routes, 1 comparison of 40 farms, 1 planner round of 6 stops = 100
    elements and 7 route calls.
  - Typical day: 10 single routes, 2 comparisons of 100 farms, 2 planner rounds of 8 stops,
    2 dashboard "farms in range" searches over 150 farms = 662 elements and 14 route calls.
  - Heavy day: 20 routes, 4 comparisons of 150 farms, 4 planner rounds, 8 range searches
    = 2,124 elements and 28 route calls.
- The code's answer cache (one hour, per server process) is taken as saving 30% (ESTIMATE; with
  several workers and varying start points it may save less).

| Concurrent users | Light | Typical | Heavy |
|---|---|---|---|
| 10 | 41 | 542 | 1,606 |
| 20 | 132 | 1,024 | 2,890 |
| 30 | 223 | 1,506 | 3,851 |

Monthly cost in US dollars with the 30% cache saving. Without any cache saving, the typical
row would be 748, 1,437 and 2,124.

What cuts the cost most, in order (all ESTIMATE):

1. Straight-line pre-filter on "farms within X km" and compare-by-range. A road is never shorter
   than the straight line, so farms farther than X in a straight line cannot qualify and need no
   road call. Typical use drops to about 221, 492 and 711 a month for 10, 20 and 30 users. This
   is a code change, not made here.
2. Longer cache (a shared cache in the database or Redis, not per process).
3. A lower ROUTING_DAILY_LIMIT as a hard ceiling.

Self-hosted OSRM: the cost is the server, the same at 10, 20 or 30 users, as long as one 8 to 16 GB
server holds the load (the engine answers a one-to-many table in milliseconds).

## 6. Configuration guide (do not apply without approval)

Self-hosted OSRM (Recommendation B):

    ROUTING_PROVIDER=osrm
    ROUTING_BASE_URL=https://routing.<your-domain>      (your server, behind HTTPS and not public)
    ROUTING_TIMEOUT=8
    ROUTING_DAILY_LIMIT=20000                           (a safety valve, not a bill)
    ROUTING_CACHE_SECONDS=3600
    ROUTING_ALLOW_PUBLIC_SERVICE=False
    ROUTING_ALLOW_STRAIGHT_FALLBACK=True

Google Routes (Recommendation A, after the adapter and the legal reading):

    ROUTING_PROVIDER=google
    ROUTING_API_KEY=<set in the DigitalOcean dashboard only, restricted to the server's address>
    ROUTING_DAILY_LIMIT=<elements per day the budget allows, e.g. monthly budget / 26 / 0.005>
    ROUTING_TIMEOUT=8
    ROUTING_ALLOW_PUBLIC_SERVICE=False

In both cases GEOCODING_PROVIDER stays "off" or points at a company server until a geocoding
provider is chosen, and GEOCODING_USER_AGENT must be set to an identifying string.

The key goes into the DigitalOcean App Platform environment (encrypted value), never into git
and never into the .env file in the repository.

---

# Phase 2 update (22-12-2026)

The sections above are kept as written. What changed:

## Cost control in the code (supersedes the "Needed before Google" items 4 and the cache assumption)

- A paid provider now refuses to run without a key and a daily limit above 0 (settings
  ROUTING_DAILY_LIMIT, GEOCODING_DAILY_LIMIT), with a startup check, so the "limit 0 = unlimited"
  case in section 5 can no longer happen for Google or hosted OpenRouteService.
- The straight-line pre-filter named in section 5 as the biggest saving is now built into the
  dashboard widget: farms farther than the range limit in a straight line are not sent to the
  provider. The Finder's compare-by-range and the planner's range lookup are unchanged.
- The cache is no longer per process: it is a database table shared by all workers, so the 30%
  saving assumed in section 5 is more likely to be met than before. The load test measured 18% to
  28% fewer provider calls with a pool of 12 start points, and about 1% when every question differs.
  Treat 30% as a ceiling.
- Counting is by cost units (a table of N cells counts N), per login and for the company.

The Google adapter is still the legacy-API one: section 1 stands. Nothing about Google's terms
changed in this phase.

## Self-hosted OSRM validation: status and what is still needed

Requested: run a self-hosted OSRM in an isolated environment on an OpenStreetMap extract covering the
farm areas and check about 20 known trips against reference distances.

Done:
- The farms' branches (Akbarpur, Bahraich, Varanasi) and the only farm with a GPS position in the local
  data (Gorakhpur area) are all in Uttar Pradesh, which the Geofabrik "India northern zone" extract
  covers. That extract (226 MB) was downloaded from Geofabrik with its checksum verified.
- OSRM v26.11.0's own Windows release was downloaded into a separate folder and confirmed to start
  (osrm-extract and osrm-routed report v26.11.0), with the car profile from the same tag.
- A trip list of 20 pairs (branch to branch, town to town, branch to farm) is in
  docs/farm-distance/loadtest/trips.csv, and docs/farm-distance/loadtest/osrm_validate.py runs it
  against a local OSRM and reports distance, time, straight-line ratio, how far each end point is
  from the nearest mapped road, the main roads used, and the difference in km and per cent against a
  reference when one is given.

Not done, and why:
- The extract and route run did not happen: starting the data build was not permitted in this session,
  and this PC has about 1 GB of free memory against several GB needed for a 226 MB extract, so it
  would likely need a smaller extract or a larger machine in any case.
- No reference distances exist. The local database holds 2 farms (1 with a position), no trips and no
  odometer data. The reference_km column of trips.csv is empty on purpose. Distances from memory or
  from another map service were not substituted: they would be guesses presented as verification.
  The user must supply a measured or trusted figure per trip (odometer, a driver's record, or a
  mapping tool used under its own terms), and the farm-approach rows need the real farm gate positions.

Consequence: the road accuracy of self-hosted OSRM for these farms is UNVERIFIED. Recommendation B
in section 4 remains a recommendation, not a finding. Rural approach roads and farm entrances are the
likeliest gaps in OpenStreetMap; the Finder and the widget already print "The road ends about N m from
the farm; that last stretch is not in the road distance" when the route stops 100 m or more short, so a
route that ends on a nearby public road is not presented as reaching the farm entrance.

Do not deploy OSRM to production before the 20-trip check is done with real reference figures.
