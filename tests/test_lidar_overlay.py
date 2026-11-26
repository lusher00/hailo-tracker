#!/usr/bin/env python3
"""lidar_overlay.py: projection geometry, the poller, and the drawing.

No camera, no NPU, no Flask: a fake lidar daemon on a local port and
synthetic frames. Run from the project root:  python3 tests/test_lidar_overlay.py
"""

import os
import sys
import json
import math
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import lidar_overlay as lo  # noqa: E402

PASS, FAIL = [], []


def check(name, condition, detail=""):
    (PASS if condition else FAIL).append(name)
    line = f"  [{'PASS' if condition else 'FAIL'}] {name}"
    if detail:
        line += f"  ({detail})"
    print(line, flush=True)
    return condition


GEO0 = {"hfov": 90.0, "lidar_yaw": 0.0, "lidar_fwd_mm": 0.0,
        "lidar_right_mm": 0.0, "lidar_up_mm": 0.0, "cam_tilt": 0.0}
W, H = 1280, 720
F90 = (W / 2) / math.tan(math.radians(45))      # 640 px


def one_point(angle, mm):
    d = np.full(360, np.nan, dtype=np.float32)
    d[angle] = mm
    return d


def proj(angle, mm, **geo):
    g = dict(GEO0, **geo)
    u, v, d = lo.project(one_point(angle, mm), W, H, g, 10000)
    return (float(u[0]), float(v[0])) if u.size else None


print("\nProjection")
p = proj(0, 2000)
check("straight ahead lands on the centre", p and abs(p[0] - 640) < 0.5 and abs(p[1] - 360) < 0.5, str(p))

p = proj(30, 2000)
want = 640 + F90 * math.tan(math.radians(30))
check("+30 deg is right of centre by f*tan(30)", p and abs(p[0] - want) < 0.5,
      f"{p} want u={want:.1f}")

p = proj(330, 2000)
want = 640 - F90 * math.tan(math.radians(30))
check("330 deg is left of centre", p and abs(p[0] - want) < 0.5, f"{p}")

check("beyond the field of view is dropped", proj(50, 2000) is None)
check("behind the camera is dropped", proj(180, 2000) is None)

p = proj(180, 2000, lidar_yaw=180.0)
check("rear camera (lidar_yaw=180) sees 180 deg at centre", p and abs(p[0] - 640) < 0.5, str(p))
p = proj(190, 2000, lidar_yaw=180.0)
check("rear camera: 190 deg (robot's left-rear) is right of centre", p and p[0] > 640, str(p))

p = proj(0, 2000, lidar_up_mm=100.0)
want = 360 - F90 * 100 / 2000
check("scanner above the lens puts points above centre, by f*up/d",
      p and abs(p[1] - want) < 0.5, f"{p} want v={want:.1f}")
p_near = proj(0, 1000, lidar_up_mm=100.0)
check("nearer returns sit further from the centre row", p_near and p_near[1] < p[1],
      f"near v={p_near and p_near[1]:.1f} far v={p[1]:.1f}")

p = proj(0, 2000, cam_tilt=10.0)
want = 360 - F90 * math.tan(math.radians(10))
check("camera tilted down 10 deg puts the plane above centre",
      p and abs(p[1] - want) < 0.5, f"{p} want v={want:.1f}")

p = proj(0, 2000, lidar_right_mm=200.0)
want = 640 + F90 * 200 / 2000
check("scanner right of the lens shifts points right", p and abs(p[0] - want) < 0.5, f"{p}")

p_a = proj(30, 2000, lidar_fwd_mm=500.0)
p_b = proj(30, 2000)
check("scanner ahead of the lens pulls an off-axis point toward the centre",
      p_a and p_b and p_a[0] < p_b[0], f"{p_a} vs {p_b}")

d = np.full(360, np.nan, dtype=np.float32)
d[0], d[5] = 3000, 1000
u, v, dd = lo.project(d, W, H, GEO0, 10000)
check("nearest point is last (drawn on top)", dd.size == 2 and dd[-1] == 1000, str(dd))

u, v, dd = lo.project(one_point(0, 6000), W, H, GEO0, 5000)
check("returns beyond lidar_max_mm are not drawn", u.size == 0)

arr = lo.scan_array({"dist": [-1, 0, 50, 2000] + [0] * 356}, "dist_med")
check("scan_array: -1, 0 and sub-minimum read as no reading, falls back to dist",
      arr is not None and np.isnan(arr[:3]).all() and arr[3] == 2000)
check("scan_array: a short array is refused", lo.scan_array({"dist": [1, 2]}, "dist") is None)


print("\nFeed")
SCAN = {"dist": [0] * 360, "dist_med": [0] * 360}
SCAN["dist_med"][0] = 1500
SCAN["dist"][0] = 1400
hits = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        hits.append(time.monotonic())
        body = json.dumps(SCAN).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_address[1]}/scan"

feed = lo.LidarFeed(url, hz=10, log=lambda m: None)
feed.start()
time.sleep(0.6)
check("idle feed makes no requests", len(hits) == 0, f"{len(hits)} requests")
feed.want(True)
time.sleep(0.6)
scan, age, err = feed.latest()
check("wanted feed polls the daemon", len(hits) >= 3, f"{len(hits)} requests")
check("latest scan is fresh", scan is not None and age < 0.5 and not err, f"age={age}")
feed.want(False)
time.sleep(1.2)
n = len(hits)
time.sleep(0.6)
check("feed goes quiet again when no longer wanted", len(hits) == n)

print("\nDrawing")
feed.want(True)
time.sleep(0.4)
frame = np.zeros((H, W, 3), np.uint8)
n = lo.draw(frame, feed, GEO0, "dist_med", 5000)
check("draw() paints a point", n == 1 and frame.any())
c = frame[360, 640]
check("near point is drawn reddish (BGR, red channel dominant)", c[2] > c[0], str(c))

bad = lo.LidarFeed("http://127.0.0.1:1/scan", log=lambda m: None)
frame = np.zeros((H, W, 3), np.uint8)
check("no scan: nothing plotted, status written", lo.draw(frame, bad, GEO0, "dist", 5000) == 0
      and frame.any())

feed.stop()
srv.shutdown()

print("\n" + "=" * 58)
print(f"  {len(PASS)} passed, {len(FAIL)} failed")
print("=" * 58)
sys.exit(1 if FAIL else 0)
