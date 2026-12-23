# 07. Phone usability fixes (Phase 7)

Follows the real-phone acceptance test (Phase 6, Samsung SM-F127G, Chrome). Baseline commit 00daecfe.
Nothing in this phase changes routing policy, the OSRM graph, the database or any saved coordinate.

## Defects fixed

| Ref | Problem seen on the phone | Cause | Fix |
|---|---|---|---|
| D1 | A down address lookup showed "The server could not save that. Press Save to try again." | The Finder's POSTs did not carry the X-Bims-Own-Errors header, so the site-wide save guard in main.js answered any 5xx with its save message. | Every Finder POST (and the Planner's calculate) goes through FarmGeo.postInit, which sets the header. The lookup now says "Address lookup is unavailable: <reason> The pickup point is still set, and distances do not need an address." GPS is untouched. |
| D2 | A swapped or wrong pin zoomed the map over the Arctic | The map was fitted to every farm pin, including positions the router can never serve. | The server now offers the covered area (the existing BBOX setting) as "coverage"; FarmGeo.mapView frames only valid, covered positions, and the Finder also leaves out farms whose snap was rejected or invalid. Empty = keep the view, one = centre on it. The skipped farms are named on the page. Saved coordinates are never altered. |
| D3 | Planner said "road distances" while on the straight-line fallback | Hard-coded sentence. | FarmGeo.basisSentence reads the plan: estimated means "straight-line estimates ... not road distances"; a road answer says "road distances (provider)". |

## Smaller items

1. GPS denied vs Location off: the Permissions API is asked. Site allowed but refused: "Location is switched off on this device...". Real-phone finding (Phase 7 retest): Android Chrome reports "denied" for a refused site and also for a device whose Location switch is off (the site setting still reads Allowed), so for "denied" the message names both causes: "Location is blocked: either this site is not allowed to use it (browser site settings) or Location is switched off on this device (device settings). Check both...". Where the browser cannot say, the message also names both causes.
2. "Failed to fetch": replaced by "Could not reach the server. Check your connection and try again." on the Finder (lookups, calculate, export) and Planner.
3. Access-denied redirect: already correct. user/middleware.py queues "You do not have permission to access that page." and redirects home; a test (follow=True) now proves the message is on the home page. The earlier screenshot was taken after the toast had faded. No change made (the module is unrelated).
4. Deleted-route number reuse: see below.
5. "Nearest": now means the closest farm whose position checked out. If a shorter figure belongs to a position that needs checking, it is flagged "Check position" and the stats card says how many closer farms need checking. If every farm needs checking the badge reads "Nearest (unverified)". The server summary is unchanged.

## Route numbers (item 4): investigated, not changed

FarmRoute numbers are "RT-YYYYMMDD-NNNN", built as the highest number existing for that date plus one (the same pattern as supervisor trip numbers, with retry on a race). A number is reused only when the highest number of a day is deleted, and routes that a trip has driven cannot be deleted. Keeping every number unique forever needs a persistent counter, which means a new table and a migration. That is a database change, so it was not made here. If it is wanted later: a small per-day counter row, incremented under lock when a route is created. Impact today: a deleted last-of-the-day route number may appear again on the next route made that day; no two live routes ever share a number.

## Known limits

* The dashboard widget's own map fit (farm_distance_widget.js) is not changed.
* Planner save and template POSTs do not carry the header (their 5xx wording is the save message, which is correct for a save).
* On Android Chrome a refused site and a device with Location off both read as "denied", so the message cannot name one cause; it names both. A desktop-style "granted but refused" case names the device.
