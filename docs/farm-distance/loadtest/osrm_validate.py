"""Run the trip list against a LOCAL OSRM (127.0.0.1 only) and report what it says.

reference_km is left empty on purpose: it must come from a person who drove or
measured the trip. Rows without one are reported as "no reference", never guessed.
Usage: python osrm_validate.py trips.csv http://127.0.0.1:5000 out.json
"""
import csv, json, math, sys, time
import requests

trips_file, base, out = sys.argv[1], sys.argv[2].rstrip("/"), sys.argv[3]
assert "127.0.0.1" in base or "localhost" in base, "local OSRM only"


def straight_km(a, b):
    r = math.pi / 180
    h = math.sin((b[0]-a[0])*r/2)**2 + math.cos(a[0]*r)*math.cos(b[0]*r)*math.sin((b[1]-a[1])*r/2)**2
    return 2 * 6371.0088 * math.asin(math.sqrt(h))


def nearest(lat, lng):
    r = requests.get(f"{base}/nearest/v1/driving/{lng},{lat}", params={"number": 1}, timeout=10)
    if r.status_code != 200:
        return None
    d = r.json()
    if d.get("code") != "Ok":
        return None
    w = d["waypoints"][0]
    return {"snap_m": round(w["distance"], 1), "road": w.get("name") or ""}


rows = []
for t in csv.DictReader(open(trips_file, encoding="utf-8")):
    o = (float(t["origin_lat"]), float(t["origin_lng"]))
    d = (float(t["dest_lat"]), float(t["dest_lng"]))
    row = {"id": int(t["id"]), "name": t["name"], "kind": t["kind"], "straight_km": round(straight_km(o, d), 1)}
    started = time.perf_counter()
    r = requests.get(f"{base}/route/v1/driving/{o[1]},{o[0]};{d[1]},{d[0]}",
                     params={"overview": "false", "steps": "true", "annotations": "false"}, timeout=30)
    row["ms"] = round((time.perf_counter() - started) * 1000)
    data = r.json() if r.status_code == 200 else {"code": f"http {r.status_code}"}
    if data.get("code") == "Ok":
        route = data["routes"][0]
        row.update(osrm_km=round(route["distance"] / 1000, 1), osrm_min=round(route["duration"] / 60),
                   ratio=round(route["distance"] / 1000 / max(0.1, row["straight_km"]), 2),
                   start_snap_m=round(data["waypoints"][0]["distance"], 1), end_snap_m=round(data["waypoints"][1]["distance"], 1),
                   via=sorted({s.get("name") for leg in route["legs"] for s in leg["steps"] if s.get("name")}, key=lambda n: 0)[:0],
                   main_roads=[], found=True)
        roads = {}
        for leg in route["legs"]:
            for s in leg["steps"]:
                if s.get("name") or s.get("ref"):
                    key = s.get("ref") or s.get("name")
                    roads[key] = roads.get(key, 0) + s["distance"]
        row["main_roads"] = [f"{k} ({v/1000:.0f} km)" for k, v in sorted(roads.items(), key=lambda kv: -kv[1])[:4]]
    else:
        row.update(found=False, error=data.get("code") or data.get("message"))
    ref = (t.get("reference_km") or "").strip()
    if ref and row.get("found"):
        refv = float(ref)
        row.update(reference_km=refv, reference_source=t.get("reference_source", ""), diff_km=round(row["osrm_km"] - refv, 1),
                   diff_pct=round(100 * (row["osrm_km"] - refv) / refv, 1))
    else:
        row["reference_km"] = None
    rows.append(row)
json.dump(rows, open(out, "w"), indent=1)
for r in rows:
    print(r["id"], r["name"][:44].ljust(44), r.get("osrm_km"), r.get("osrm_min"), "snap", r.get("start_snap_m"), r.get("end_snap_m"), "ratio", r.get("ratio"), "ms", r["ms"])
