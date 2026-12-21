# Shift tracking: test summary

Scope: background sync of queued location points, the ongoing shift notification,
and location freshness on the supervisor dashboard.
Physical tests used one Android 13 phone against an isolated test server with
test data. Results do not cover other phones or Android versions.

## Automated tests (merged code)
- Server tests (tracking, lifting, selected access modules): 502 passed
- Web script tests: 67 passed
- Mobile app tests: 875 passed; type check passed

## Device tests: recording service
| Test | Result |
|---|---|
| Punch in, minimise, other app, swipe from Recents, reopen | Pass |
| Screen locked 30 minutes | Service survival: pass. Movement points: inconclusive |
| Swiped away and locked about 10 hours | Service survival: pass. Movement points: untested |
| Battery saver, locked about 2 hours | Service survival: pass. Movement points: untested |
| Server unreachable (before background sync) | Points and times kept, no duplicates. Sync was delayed until the next position |

## Device tests: background sync and notification
| Test | Result |
|---|---|
| Sync after server returns, app not reopened | Sync: pass. 6-minute target: FAIL (8 min 26 s) |
| Still phone with queued points | Pass |
| Empty queue sends nothing | Pass |
| Server returning errors | Inconclusive. One point was kept and retried; background recovery not tested |
| Punch out stops all background work | Pass (app process alive; not tested after swipe-away) |
| Shift notification cannot be swiped away | Pass (lock-screen swipe not independently verified) |

## Device and browser tests: dashboard freshness (overall: partial)
- Pass: polling, location age, pin shading, fresh point on a newly opened page,
  no points accepted or requests made after punch out
- Pass (simulated in the browser only): connection warning and recovery
- Partial: end-of-shift notification
- Untested: automatic update of an already open map, movement points,
  late-point rejection, real server outage

## Known limitations
- The background wake-up is designed for about 5 minutes; in device sleep it was
  observed at up to 8 minutes 45 seconds.
- A punched-in phone that does not move sends no new position, so the dashboard
  can show it as Offline.
- Not tested: reboot, force stop, system kill, other phone makers.
- Background sync needs a new app build; an over-the-air update is not enough.
