# Copyright (c) 2025 Ryan Lush <ryan.lush@gmail.com>
#
# Free for personal, educational, and open-source use.
# Commercial use requires written permission from the author.
# Contact: ryan.lush@gmail.com
"""
lidar_overlay.py — the lidar scan drawn into a camera picture.

The LDS-006 daemon (lds006-lidar-utils, port 8081 on this Pi) owns the serial
port and serves one revolution as JSON. LidarFeed polls it in the background,
only while at least one camera has lidar_overlay on, and keeps the newest scan.
project() turns that scan into pixel positions for one camera, and draw()
paints them on the frame the render thread is about to encode, so the overlay
is in the MJPEG stream, full screen and snapshots alike.

Geometry. The scan is a horizontal plane. Every return is a point in that
plane at (bearing, distance); with the scanner's position relative to the
camera and the camera's field of view, a pinhole model puts it on the image:

    bearing b = scan angle - lidar_yaw        (+ = right of the camera axis)
    point     = lidar origin + d * (sin b, cos b)   in the plane
    camera    = right X, up Y, forward Z, tilted down by cam_tilt
    u = cx + f * X / Z      v = cy - f * Y / Z      f = (w/2) / tan(hfov/2)

The scan angle convention is the daemon's, after LIDAR_ANGLE_OFFSET and
LIDAR_ANGLE_FLIP: 0 = robot forward, increasing clockwise seen from above, the
same as the polar plot on this page. A camera looking backward has
lidar_yaw = 180. Points sit on one image row only when the scanner and the
camera are at the same height; otherwise near returns land further from the
centre row than far ones, which is the depth cue that makes the overlay
readable.

No lens distortion model: a wide lens bends straight walls near the edges of
the picture, and the dots will drift off them there. hfov should be the field
of view of the frame as streamed (after any rotate), not the sensor's spec
sheet figure, since a cropped sensor mode narrows it.

Per-camera keys (cameras.json, CAMn_* env): lidar_overlay, hfov, lidar_yaw,
lidar_fwd_mm, lidar_right_mm, lidar_up_mm, cam_tilt. Global (Settings, env):
lidar_src (dist_med | dist), lidar_max_mm.
"""

import json
import math
import threading
import time
import urllib.request

import cv2
import numpy as np

# Bins the daemon has not written for 1.5 s read -1, no-return reads 0.
# Anything under this is not a distance either: the LDS-006 cannot range
# closer than about 12 cm.
MIN_MM = 120

# A scan older than this is not drawn — a frozen overlay on a live picture is
# worse than none.
STALE_S = 1.5

# Points closer than this to the camera's image plane are behind it or
# beside the lens, and divide by nearly zero.
MIN_DEPTH_MM = 50.0


class LidarFeed:
    """Background poller for the lidar daemon's /scan.

    Idles (one cheap check a second) while nothing wants it, so a tracker with
    the overlay off makes no requests at all.
    """

    def __init__(self, url, hz=5.0, log=print):
        self.url = url
        self.period = 1.0 / max(0.5, float(hz))
        self.log = log
        self._lock = threading.Lock()
        self._scan = None          # dict from the daemon
        self._t = 0.0              # monotonic time it arrived
        self._error = ""
        self._want = threading.Event()
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name="lidar-feed")
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._want.set()

    def want(self, on):
        """Called by the render threads: is any camera drawing the overlay?"""
        if on:
            self._want.set()
        else:
            self._want.clear()

    def _run(self):
        failing = False
        while not self._stop.is_set():
            if not self._want.wait(timeout=1.0):
                continue
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(self.url, timeout=1.0) as r:
                    scan = json.loads(r.read().decode("utf-8"))
                with self._lock:
                    self._scan, self._t, self._error = scan, time.monotonic(), ""
                if failing:
                    self.log(f"[lidar] {self.url} reachable again")
                failing = False
            except Exception as e:          # noqa: BLE001 — any failure is "no data"
                with self._lock:
                    self._error = str(e) or e.__class__.__name__
                if not failing:
                    self.log(f"[lidar] {self.url}: {self._error}")
                failing = True
            # Back off while the daemon is missing: one request every few
            # seconds, not five a second.
            delay = 3.0 if failing else self.period
            self._stop.wait(max(0.0, delay - (time.monotonic() - t0)))

    def latest(self):
        """(scan or None, age seconds or None, error string)."""
        with self._lock:
            if self._scan is None:
                return None, None, self._error
            return self._scan, time.monotonic() - self._t, self._error


def scan_array(scan, src):
    """The chosen distance array as float32[360], invalid bins NaN."""
    d = scan.get(src) or scan.get("dist") or []
    a = np.asarray(d, dtype=np.float32)
    if a.size != 360:
        return None
    a[a < MIN_MM] = np.nan
    return a


def project(dist, w, h, geo, max_mm):
    """Scan -> image points for one camera.

    dist: float32[360] mm, NaN = no reading. geo: dict of the per-camera keys.
    Returns (u, v, d) float arrays of the points that land inside the frame,
    nearest last so they are drawn on top.
    """
    hfov = min(max(float(geo["hfov"]), 1.0), 179.0)
    f = (w / 2.0) / math.tan(math.radians(hfov) / 2.0)
    cx, cy = w / 2.0, h / 2.0

    ang = np.arange(360, dtype=np.float32)
    ok = np.isfinite(dist) & (dist <= max_mm)
    if not ok.any():
        return np.empty(0), np.empty(0), np.empty(0)
    d = dist[ok]
    b = np.radians(ang[ok] - float(geo["lidar_yaw"]))

    # Plane coordinates relative to the camera: right, forward; up is fixed.
    xr = d * np.sin(b) + float(geo["lidar_right_mm"])
    zf = d * np.cos(b) + float(geo["lidar_fwd_mm"])
    yu = np.full_like(d, float(geo["lidar_up_mm"]))

    # Camera tilted down by t: its forward axis is (cos t, -sin t) in the
    # (forward, up) plane, its up axis (sin t, cos t).
    t = math.radians(float(geo["cam_tilt"]))
    zc = zf * math.cos(t) - yu * math.sin(t)
    yc = zf * math.sin(t) + yu * math.cos(t)

    front = zc > MIN_DEPTH_MM
    if not front.any():
        return np.empty(0), np.empty(0), np.empty(0)
    xr, yc, zc, d = xr[front], yc[front], zc[front], d[front]
    u = cx + f * xr / zc
    v = cy - f * yc / zc
    inside = (u >= 0) & (u < w) & (v >= 0) & (v < h)
    u, v, d = u[inside], v[inside], d[inside]
    order = np.argsort(-d)
    return u[order], v[order], d[order]


def _colour(d, max_mm):
    """Near red, through yellow and green, to far blue. BGR."""
    x = np.clip(d / max(max_mm, 1.0), 0.0, 1.0)
    lut_in = (np.clip(x * 255.0, 0, 255)).astype(np.uint8).reshape(-1, 1)
    # COLORMAP_JET runs blue->red, so invert to get near = red.
    bgr = cv2.applyColorMap(255 - lut_in, cv2.COLORMAP_JET).reshape(-1, 3)
    return bgr


def draw(frame, feed, geo, src, max_mm):
    """Paint the newest scan onto frame (in place). Returns points drawn."""
    h, w = frame.shape[:2]
    scan, age, err = feed.latest()
    if scan is None or age is None or age > STALE_S:
        why = "no scan" if scan is None else f"scan {age:.1f}s old"
        _tag(frame, f"lidar: {why}" + (f" ({err})" if err else ""), (0, 0, 255))
        return 0
    dist = scan_array(scan, src)
    if dist is None:
        _tag(frame, "lidar: bad scan", (0, 0, 255))
        return 0

    u, v, d = project(dist, w, h, geo, max_mm)
    if u.size == 0:
        _tag(frame, "lidar: nothing in view", (0, 200, 255))
        return 0

    r = max(2, int(round(w / 320)))
    cols = _colour(d, max_mm)
    for x, y, c in zip(u.astype(int), v.astype(int), cols):
        cv2.circle(frame, (x, y), r + 1, (0, 0, 0), -1, cv2.LINE_AA)
        cv2.circle(frame, (x, y), r, (int(c[0]), int(c[1]), int(c[2])), -1,
                   cv2.LINE_AA)

    # The nearest return in view, labelled — drawn last of all, on top.
    x, y, near = int(u[-1]), int(v[-1]), float(d[-1])
    text = f"{near / 1000:.2f} m"
    scale = max(0.45, w / 2400)
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    tx = min(max(2, x - tw // 2), w - tw - 2)
    ty = max(th + 2, y - 3 * r)
    cv2.rectangle(frame, (tx - 3, ty - th - 3), (tx + tw + 3, ty + 4),
                  (0, 0, 0), -1)
    cv2.putText(frame, text, (tx, ty), cv2.FONT_HERSHEY_SIMPLEX, scale,
                (255, 255, 255), 1, cv2.LINE_AA)
    return int(u.size)


def _tag(frame, text, colour):
    """Status line bottom-left, out of the HUD's way."""
    h = frame.shape[0]
    cv2.putText(frame, text, (10, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(frame, text, (10, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                colour, 1, cv2.LINE_AA)
