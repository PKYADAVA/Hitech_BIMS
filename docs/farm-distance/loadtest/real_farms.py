"""Move the scratch load-test farms onto real roads of a local OSRM (scratch database only).

  python real_farms.py http://127.0.0.1:5000

The seeded farms sit at random points, most of them in fields, which a real router
(rightly) refuses to measure to. This puts each one on the road nearest its position, so
the load test measures routing and not rejected positions. It only ever touches the
database named in FD_DB (default fd_perf) and refuses any other name.
"""
import os, sys
import psycopg, requests
from dotenv import load_dotenv

base = sys.argv[1].rstrip("/")
assert "127.0.0.1" in base or "localhost" in base, "local OSRM only"
db = os.environ.get("FD_DB", "fd_perf")
assert db.startswith("fd_perf"), "scratch load-test database only"
load_dotenv(os.environ.get("FD_ENV_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".env")))
c = psycopg.connect(host=os.getenv("DB_HOST", "localhost"), port=os.getenv("DB_PORT", "5432"), user=os.getenv("DB_USER"),
                    password=os.getenv("DB_PASSWORD"), dbname=db, autocommit=True)
rows = c.execute("select id, farm_latitude, farm_longitude from broiler_broilerfarm "
                 "where farm_latitude is not null").fetchall()
moved = 0
for farm_id, lat, lng in rows:
    near = requests.get(f"{base}/nearest/v1/driving/{float(lng):.6f},{float(lat):.6f}", timeout=20).json()
    lng2, lat2 = near["waypoints"][0]["location"]
    c.execute("update broiler_broilerfarm set farm_latitude=%s, farm_longitude=%s where id=%s", (round(lat2, 7), round(lng2, 7), farm_id))
    moved += 1
print(f"{moved} scratch farms placed on real roads in {db}")
