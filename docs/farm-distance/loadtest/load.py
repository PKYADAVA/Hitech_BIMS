"""Load driver for the Farm Distance routing endpoints. Talks to localhost only.

Starts the fake routing server and N one-thread-pool "workers" (separate processes
sharing the scratch PostgreSQL), runs U virtual users for S seconds, and writes a JSON
result. Nothing here reaches the internet, a paid provider, or production.

  python load.py --label x --workers 3 --threads 2 --users 20 --seconds 45 --latency 0.15
       --origins 12 --fail 0 --rpm 10000 --daily 1000000 --max-concurrent 1
"""
import argparse, json, os, random, statistics, subprocess, sys, threading, time
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
# Overridable, so nothing here depends on one person's folders.
PY = os.environ.get("FD_PYTHON", sys.executable)
WORK = os.environ.get("FD_REPO", os.path.abspath(os.path.join(HERE, "..", "..", "..")))
ENV_FILE = os.environ.get("FD_ENV_FILE", os.path.join(WORK, ".env"))
SP = os.path.dirname(HERE)

ap = argparse.ArgumentParser()
ap.add_argument("--label", required=True)
ap.add_argument("--workers", type=int, default=3)
ap.add_argument("--threads", type=int, default=2)
ap.add_argument("--users", type=int, default=10)
ap.add_argument("--seconds", type=int, default=40)
ap.add_argument("--latency", type=float, default=0.15)
ap.add_argument("--origins", type=int, default=12, help="distinct start points; fewer = more cache hits")
ap.add_argument("--fail", type=float, default=0.0)
ap.add_argument("--rpm", type=int, default=100000, help="per-user requests per minute allowed")
ap.add_argument("--daily", type=int, default=1000000)
ap.add_argument("--user-share", type=int, default=100)
ap.add_argument("--max-concurrent", type=int, default=0, help="0 = settings default (threads-1)")
ap.add_argument("--timeout", type=float, default=8)
ap.add_argument("--think", type=float, default=0.5)
ap.add_argument("--kill-at", type=float, default=0, help="stop worker 1 at this second, start it again 8 s later")
ap.add_argument("--greedy", action="store_true", help="user 0 sends as fast as it can")
ap.add_argument("--out", default=None)
ap.add_argument("--real-osrm", default="", help="URL of a real, local OSRM (e.g. http://127.0.0.1:5000). "
                "The stand-in server is not started; start points are moved onto real roads first.")
a = ap.parse_args()

seed = json.load(open(os.path.join(HERE, "seed.json")))
users = seed["users"][: a.users]
farms = seed["farms"]
random.seed(11)
origins = [(26.0 + random.random() * 1.2, 82.0 + random.random() * 1.2) for _ in range(a.origins)]
if a.real_osrm:
    if "127.0.0.1" not in a.real_osrm and "localhost" not in a.real_osrm:
        sys.exit("--real-osrm must be a local address")
    snapped = []
    for lat, lng in origins:       # a start point on a real road, so no run is refused for snapping
        near = requests.get(f"{a.real_osrm}/nearest/v1/driving/{lng:.6f},{lat:.6f}", timeout=20).json()
        lng2, lat2 = near["waypoints"][0]["location"]
        snapped.append((lat2, lng2))
    origins = snapped
FAKE = 5099
ports = [8771 + i for i in range(a.workers)]


def env():
    e = dict(os.environ)
    e.update({
        "PYTHONPATH": f"{HERE};{SP}/fdcfg;{WORK}", "PYTHONWARNINGS": "ignore", "FD_DB": "fd_perf",
        "DJANGO_SETTINGS_MODULE": "fd_perf_settings",
        "ROUTING_PROVIDER": "osrm", "ROUTING_BASE_URL": a.real_osrm or f"http://127.0.0.1:{FAKE}",
        "ROUTING_ALLOW_PUBLIC_SERVICE": "True", "ROUTING_DAILY_LIMIT": str(a.daily),
        "ROUTING_USER_REQUESTS_PER_MINUTE": str(a.rpm), "ROUTING_USER_MINUTE_UNITS": "1000000",
        "ROUTING_USER_DAILY_UNITS": "1000000", "ROUTING_USER_MAX_SHARE_PERCENT": str(a.user_share),
        "ROUTING_TIMEOUT": str(a.timeout), "GUNICORN_THREADS": str(a.threads),
    })
    if a.max_concurrent:
        e["ROUTING_MAX_CONCURRENT"] = str(a.max_concurrent)
    return e


def start_worker(port):
    return subprocess.Popen([PY, os.path.join(HERE, "pool_server.py"), str(port), str(a.threads)],
                            cwd=WORK, env=env(), stdout=subprocess.DEVNULL, stderr=open(os.path.join(HERE, f"worker_{port}.log"), "w"))


def kill_port(port):
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*pool_server.py {port} *' }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"])


def wait_up(port, limit=90):
    end = time.time() + limit
    while time.time() < end:
        try:
            requests.get(f"http://127.0.0.1:{port}/login/", timeout=3)
            return True
        except Exception:
            time.sleep(0.5)
    return False


def pg_stats():
    import psycopg
    from dotenv import load_dotenv
    load_dotenv(ENV_FILE)
    c = psycopg.connect(host=os.getenv("DB_HOST", "localhost"), port=os.getenv("DB_PORT", "5432"), user=os.getenv("DB_USER"),
                        password=os.getenv("DB_PASSWORD"), dbname="fd_perf", autocommit=True)
    row = c.execute("select xact_commit, xact_rollback, deadlocks, tup_updated, tup_inserted from pg_stat_database where datname='fd_perf'").fetchone()
    usage = c.execute("select coalesce(sum(units),0), coalesce(sum(calls),0), coalesce(sum(denied),0), coalesce(sum(refunded_units),0) from broiler_routingusage").fetchone()
    c.execute("delete from broiler_routingcacheentry")
    c.close()
    return {"xact_commit": row[0], "xact_rollback": row[1], "deadlocks": row[2], "tup_updated": row[3], "tup_inserted": row[4],
            "units": int(usage[0]), "calls": int(usage[1]), "denied": int(usage[2]), "refunded": int(usage[3])}


def reset_state():
    import psycopg
    from dotenv import load_dotenv
    load_dotenv(ENV_FILE)
    c = psycopg.connect(host=os.getenv("DB_HOST", "localhost"), port=os.getenv("DB_PORT", "5432"), user=os.getenv("DB_USER"),
                        password=os.getenv("DB_PASSWORD"), dbname="fd_perf", autocommit=True)
    for t in ("broiler_routingcacheentry", "broiler_routinguserusage", "broiler_routingusage"):
        c.execute(f"delete from {t}")
    c.close()


def cpu_seconds(procs):
    """CPU seconds used by every python process running pool_server.py (the venv launcher has a child)."""
    cmd = ("$ids = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*pool_server.py*' } | "
           "ForEach-Object { $_.ProcessId }; if ($ids) { (Get-Process -Id $ids -ErrorAction SilentlyContinue | "
           "ForEach-Object { $_.TotalProcessorTime.TotalSeconds } | Measure-Object -Sum).Sum } else { 0 }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def osrm_sample():
    """CPU seconds and working set (MB) of the real osrm-routed, or None."""
    cmd = ("$p = Get-Process -Name osrm-routed -ErrorAction SilentlyContinue | Select-Object -First 1; "
           "if ($p) { '{0} {1}' -f $p.TotalProcessorTime.TotalSeconds, [int]($p.WorkingSet64/1MB) }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.split()
    return (float(out[0]), int(out[1])) if len(out) == 2 else None


osrm_peak = {"mb": 0, "samples": 0}


def watch_osrm():
    while not stop.is_set():
        sample = osrm_sample()
        if sample:
            osrm_peak["mb"] = max(osrm_peak["mb"], sample[1])
            osrm_peak["samples"] += 1
        time.sleep(2)


results, lock = [], threading.Lock()
probe_lat = []
stop = threading.Event()


def session_for(u):
    s = requests.Session()
    s.cookies.set("sessionid", u["session"])
    s.cookies.set("csrftoken", "x" * 64)
    s.headers.update({"X-CSRFToken": "x" * 64, "Content-Type": "application/json", "Referer": "http://127.0.0.1/"})
    return s


def record(kind, port, started, response, error=None, user=None):
    row = {"user": user, "kind": kind, "ms": round((time.perf_counter() - started) * 1000, 1), "t": time.time()}
    if response is not None:
        row["status"] = response.status_code
        row["queries"] = int(response.headers.get("X-DB-Queries", 0))
        row["server_ms"] = float(response.headers.get("X-Server-Ms", 0))
        try:
            data = response.json()
            row["basis"] = data.get("basis")
            if row["status"] >= 400:
                row["error"] = str(data.get("error"))[:90]
            if kind == "compare" and data.get("basis") == "straight":
                row["estimate_reason"] = data.get("estimate_reason")
            if kind == "calculate" and data.get("basis") == "straight":
                row["estimate_reason"] = data.get("estimate_reason")
        except Exception:
            pass
    else:
        row["status"] = 0
        row["error"] = error
    with lock:
        results.append(row)


def virtual_user(index, u):
    s = session_for(u)
    rnd = random.Random(index * 7919 + threading.get_ident())
    n = 0
    while not stop.is_set():
        port = ports[(index + n) % len(ports)]
        n += 1
        base = f"http://127.0.0.1:{port}/farm-distance-finder/"
        o = origins[rnd.randrange(len(origins))]
        pick = rnd.random()
        started = time.perf_counter()
        try:
            if pick < 0.55:
                f = farms[rnd.randrange(len(farms))]
                kind = "calculate"
                r = s.post(base + "calculate/", data=json.dumps({"origin": {"latitude": o[0], "longitude": o[1], "label": "Start"}, "farm_id": f[0]}), timeout=40)
            elif pick < 0.85:
                kind = "compare"
                ids = sorted(rnd.sample([f[0] for f in farms], 8)) if a.origins > 1 else [f[0] for f in farms[:8]]
                r = s.post(base + "compare/", data=json.dumps({"origin": {"latitude": o[0], "longitude": o[1], "label": "Start"}, "farm_ids": ids}), timeout=40)
            else:
                kind = "farms"
                r = s.get(base + "farms/", timeout=40)
            record(kind, port, started, r, user=index)
        except Exception as exc:
            record("calculate", port, started, None, type(exc).__name__, user=index)
        time.sleep(0.01 if (a.greedy and index == 0) else rnd.uniform(a.think * 0.5, a.think * 1.5))


def probe():
    """The rest of the ERP while routing is busy: a plain page, asked for twice a second."""
    s = session_for(users[0])
    n = 0
    while not stop.is_set():
        port = ports[n % len(ports)]
        n += 1
        t = time.perf_counter()
        try:
            r = s.get(f"http://127.0.0.1:{port}/farm-distance-finder/farms/", timeout=40)
            probe_lat.append(((time.perf_counter() - t) * 1000, r.status_code))
        except Exception:
            probe_lat.append(((time.perf_counter() - t) * 1000, 0))
        time.sleep(0.5)


def pct(values, p):
    if not values:
        return None
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * p / 100))], 1)


def main():
    fake = (None if a.real_osrm else
            subprocess.Popen([PY, os.path.join(HERE, "fake_osrm.py"), str(FAKE), str(a.latency), str(a.fail)], stdout=subprocess.DEVNULL))
    workers = [start_worker(p) for p in ports]
    try:
        if not all(wait_up(p) for p in ports):
            print("workers did not start; see worker_*.log"); return 1
        reset_state()
        if not a.real_osrm:
            requests.post(f"http://127.0.0.1:{FAKE}/__reset")
        before = pg_stats()
        osrm0 = osrm_sample() if a.real_osrm else None
        if a.real_osrm:
            threading.Thread(target=watch_osrm, daemon=True).start()
        cpu0 = cpu_seconds(workers)
        threads = [threading.Thread(target=virtual_user, args=(i, u), daemon=True) for i, u in enumerate(users)]
        pr = threading.Thread(target=probe, daemon=True)
        t0 = time.time()
        if a.greedy:   # user 0 sends from six connections at once
            threads += [threading.Thread(target=virtual_user, args=(0, users[0]), daemon=True) for _ in range(5)]
        for t in threads:
            t.start()
        pr.start()
        recovery = None
        if a.kill_at:
            time.sleep(a.kill_at)
            kill_port(ports[1]); killed = time.time()
            time.sleep(8)
            workers[1] = start_worker(ports[1])
            up = wait_up(ports[1]); recovery = {"worker_down_s": round(time.time() - killed, 1), "back_up": up}
            time.sleep(max(0, a.seconds - a.kill_at - (time.time() - killed)))
        else:
            time.sleep(a.seconds)
        stop.set()
        for t in threads:
            t.join(timeout=45)
        elapsed = time.time() - t0
        cpu1 = cpu_seconds(workers)
        osrm1 = osrm_sample() if a.real_osrm else None
        after = pg_stats()
        stats = ({"requests": after["calls"] - before["calls"], "peak_active": None} if a.real_osrm
                 else requests.get(f"http://127.0.0.1:{FAKE}/__stats").json())
    finally:
        for w in workers:
            w.kill()
        if fake:
            fake.kill()
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*pool_server.py*' -or $_.CommandLine -like '*fake_osrm.py 5099*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"])

    out = {"label": a.label, "config": vars(a), "elapsed_s": round(elapsed, 1)}
    by = {}
    for r in results:
        by.setdefault(r["kind"], []).append(r)
    out["requests_total"] = len(results)
    out["throughput_rps"] = round(len(results) / elapsed, 2)
    out["by_kind"] = {}
    for kind, rows in by.items():
        good = [r for r in rows if r["status"] == 200]
        out["by_kind"][kind] = {
            "n": len(rows), "ok": len(good), "p50_ms": pct([r["ms"] for r in rows], 50), "p95_ms": pct([r["ms"] for r in rows], 95),
            "max_ms": max(r["ms"] for r in rows), "avg_queries": round(statistics.mean(r.get("queries", 0) for r in rows), 1),
            "road": sum(1 for r in good if r.get("basis") == "road"), "estimate": sum(1 for r in good if r.get("basis") == "straight"),
        }
    statuses = {}
    for r in results:
        statuses[str(r["status"])] = statuses.get(str(r["status"]), 0) + 1
    out["statuses"] = statuses
    out["error_rate_pct"] = round(100 * sum(1 for r in results if r["status"] not in (200, 429)) / max(1, len(results)), 2)
    out["throttled_429"] = statuses.get("429", 0)
    mine = [r for r in results if r["user"] == 0]
    others = [r for r in results if r["user"] != 0]
    def split(rows):
        return {"requests": len(rows), "ok": sum(1 for r in rows if r["status"] == 200), "throttled_429": sum(1 for r in rows if r["status"] == 429),
                "road": sum(1 for r in rows if r.get("basis") == "road"), "estimate": sum(1 for r in rows if r.get("basis") == "straight")}
    out["user0"] = split(mine)
    out["other_users"] = split(others)
    out["errors"] = {}
    for r in results:
        if r.get("error"):
            out["errors"][r["error"]] = out["errors"].get(r["error"], 0) + 1
    reasons = {}
    for r in results:
        if r.get("estimate_reason"):
            reasons[r["estimate_reason"][:80]] = reasons.get(r["estimate_reason"][:80], 0) + 1
    out["estimate_reasons"] = reasons
    routing_asked = sum(1 for r in results if r["kind"] in ("calculate", "compare") and r["status"] == 200)
    out["routing_answers"] = routing_asked
    out["provider_calls"] = stats["requests"]
    out["provider_peak_concurrent"] = stats["peak_active"]
    out["provider_calls_per_answer"] = round(stats["requests"] / max(1, routing_asked), 3)
    out["cache_hit_rate_pct"] = round(100 * max(0, routing_asked - stats["requests"]) / max(1, routing_asked), 1)
    out["probe_non_routing"] = {"n": len(probe_lat), "p50_ms": pct([p[0] for p in probe_lat], 50), "p95_ms": pct([p[0] for p in probe_lat], 95),
                                "max_ms": round(max((p[0] for p in probe_lat), default=0), 1), "failed": sum(1 for p in probe_lat if p[1] != 200)}
    out["db"] = {k: after[k] - before[k] for k in before}
    if a.real_osrm and osrm0 and osrm1:
        out["osrm"] = {"cpu_seconds": round(osrm1[0] - osrm0[0], 1),
                       "cpu_pct_of_one_core": round(100 * (osrm1[0] - osrm0[0]) / elapsed, 1),
                       "peak_working_set_mb": osrm_peak["mb"]}
    out["cpu_seconds"] = round(cpu1 - cpu0, 1)
    out["worker_utilisation_pct"] = round(100 * (cpu1 - cpu0) / elapsed / a.workers, 1)
    if recovery:
        out["recovery"] = recovery
        late = [r for r in results if r["t"] > t0 + a.kill_at + 8]
        out["recovery"]["errors_after_restart"] = sum(1 for r in late if r["status"] not in (200, 429))
        down = [r for r in results if t0 + a.kill_at <= r["t"] <= t0 + a.kill_at + 8]
        out["recovery"]["errors_while_down"] = sum(1 for r in down if r["status"] not in (200, 429))
    path = a.out or os.path.join(HERE, f"result_{a.label}.json")
    json.dump(out, open(path, "w"), indent=1)
    print(json.dumps(out, indent=1))
    return 0


sys.exit(main())
