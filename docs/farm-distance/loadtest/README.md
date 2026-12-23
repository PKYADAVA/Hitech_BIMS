# Load test and OSRM check tools (Phase 2)

Development tools only. They talk to this machine only, never to a paid provider, a public
routing server or production.

- fake_osrm.py: a stand-in routing server. It makes up distances (1.3 x the straight line)
  after a fixed delay and counts requests. It is not a road network.
- pool_server.py: a WSGI server with a fixed pool of request threads, standing in for one
  gunicorn worker (gunicorn cannot run on Windows).
- perfmw.py, fd_perf_settings.py: count database queries and time per request.
- seed.py: fills a scratch database with 40 farms and 30 logins with ready sessions.
- load.py: starts the stand-in provider and N workers, runs U virtual users and writes a JSON
  result. results/ holds the results quoted in 05_TEST_AND_CI_REPORT.md.
- osrm_validate.py, trips.csv: the 20-trip check for a LOCAL OSRM. reference_km is empty on
  purpose: it must come from a person who measured the trip.

Paths inside the scripts point at the scratch folder used for the run; edit them to reuse.
Create a scratch database first (never a real one) and set FD_DB to its name.

## Against a real OSRM (Phase 4)

`load.py --real-osrm http://127.0.0.1:5000` does not start the stand-in server. It asks the
real, local OSRM, moves the start points onto real roads first (a field is refused by a real
router, as it should be), counts provider calls from the database, and records the CPU and
peak memory of `osrm-routed`. `real_farms.py <url>` moves the scratch database's farms onto
real roads the same way; it only works on a database whose name starts with `fd_perf`.
The address must be local: nothing here is pointed at a public or paid service.
Results: `results/real_u10.json`, `real_u20.json`, `real_u30.json`.
