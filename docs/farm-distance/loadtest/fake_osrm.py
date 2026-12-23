"""A stand-in routing server for load tests. It is NOT a road network.

It answers the OSRM URLs the ERP uses with figures made up from the straight line
(distance = straight * 1.3), after a fixed delay, and counts every request so a test
can say exactly how many times the "provider" was asked. Listens on this machine only.

  python fake_osrm.py PORT LATENCY_SECONDS [FAIL_PERCENT]
Extra URLs:  GET /__stats  (counts)   POST /__reset
"""
import json
import math
import random
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit as urlparse

PORT = int(sys.argv[1])
LATENCY = float(sys.argv[2])
FAIL = float(sys.argv[3]) if len(sys.argv) > 3 else 0.0
LOCK = threading.Lock()
STATS = {"requests": 0, "route": 0, "table": 0, "active": 0, "peak_active": 0, "failed": 0}


def metres(a, b):
    r = math.pi / 180
    h = math.sin((b[0] - a[0]) * r / 2) ** 2 + math.cos(a[0] * r) * math.cos(b[0] * r) * math.sin((b[1] - a[1]) * r / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h)) * 1.3


def points(path):
    raw = path.rstrip("/").split("/")[-1]
    return [tuple(float(x) for x in p.split(",")[::-1]) for p in raw.split(";")]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path == "/__reset":
            with LOCK:
                for k in STATS:
                    STATS[k] = 0
            return self._send(200, {"ok": True})
        self._send(404, {})

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/__stats":
            with LOCK:
                return self._send(200, dict(STATS))
        with LOCK:
            STATS["requests"] += 1
            STATS["active"] += 1
            STATS["peak_active"] = max(STATS["peak_active"], STATS["active"])
        try:
            time.sleep(LATENCY)
            if FAIL and random.random() * 100 < FAIL:
                with LOCK:
                    STATS["failed"] += 1
                return self._send(503, {"code": "Error"})
            pts = points(url.path)
            if "/route/" in url.path:
                with LOCK:
                    STATS["route"] += 1
                legs = []
                for a, b in zip(pts, pts[1:]):
                    d = metres(a, b)
                    legs.append({"distance": d, "duration": d / 11.0, "summary": "Mock Road"})
                return self._send(200, {"code": "Ok", "routes": [{"legs": legs, "geometry": "_p~iF~ps|U_ulLnnqC"}]})
            if "/table/" in url.path:
                with LOCK:
                    STATS["table"] += 1
                q = parse_qs(url.query)
                src = [int(i) for i in q.get("sources", [""])[0].split(";") if i != ""] or list(range(len(pts)))
                dst = [int(i) for i in q.get("destinations", [""])[0].split(";") if i != ""] or list(range(len(pts)))
                dist = [[metres(pts[i], pts[j]) for j in dst] for i in src]
                dur = [[d / 11.0 for d in row] for row in dist]
                return self._send(200, {"code": "Ok", "distances": dist, "durations": dur})
            self._send(400, {"code": "InvalidUrl"})
        finally:
            with LOCK:
                STATS["active"] -= 1


ThreadingHTTPServer.daemon_threads = True
ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
