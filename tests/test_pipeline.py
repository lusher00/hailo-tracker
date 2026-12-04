#!/usr/bin/env python3
"""End-to-end test with fake cameras and a fake NPU.

Everything between them is the real code: camera enumeration, JPEG demux,
letterbox, detection parsing, the tracker, annotation, the frame publisher, the
event log, and the whole Flask surface.

Two cameras are started (the fake answers --list-cameras with an imx708 on port
0 and an imx477 on port 1), so the per-camera split is under test and not just
the single-camera path.

Run from the project root:  python3 tests/test_pipeline.py
"""

import os
import sys
import json
import time
import shutil
import tempfile
import subprocess
import urllib.request
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PORT = int(os.environ.get("TEST_PORT", "8099"))
BASE = f"http://127.0.0.1:{PORT}"

PASS, FAIL = [], []


def check(name, condition, detail=""):
    (PASS if condition else FAIL).append(name)
    mark = "PASS" if condition else "FAIL"
    line = f"  [{mark}] {name}"
    if detail:
        line += f"  ({detail})"
    print(line, flush=True)
    return condition


def get(path, timeout=10):
    with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
        return r.status, r.read(), r.headers


def get_json(path, timeout=10):
    status, body, _ = get(path, timeout)
    return status, json.loads(body.decode())


def status_of(path, timeout=10):
    """Status code only, without raising on 4xx."""
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def post_json(path, payload, timeout=10):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode())


LEGACY_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id    INTEGER NOT NULL,
    class       TEXT    NOT NULL,
    started_at  REAL    NOT NULL,
    ended_at    REAL,
    duration_s  REAL,
    max_conf    REAL,
    frames      INTEGER,
    snapshot    TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_started ON events(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_class   ON events(class, started_at DESC);
"""

LEGACY_TRACK_ID = 424242


def _seed_legacy_db(path):
    """Write a database in the schema that shipped before per-camera events."""
    import sqlite3
    conn = sqlite3.connect(path)
    try:
        conn.executescript(LEGACY_SCHEMA)
        conn.execute(
            "INSERT INTO events (track_id, class, started_at, ended_at, "
            "duration_s, max_conf, frames) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (LEGACY_TRACK_ID, "cat", time.time() - 90, time.time() - 85,
             5.0, 0.91, 40))
        conn.commit()
    finally:
        conn.close()


def main():
    workdir = tempfile.mkdtemp(prefix="hailo-test-")
    bindir = os.path.join(workdir, "bin")
    os.makedirs(bindir)

    # Shim the camera tools onto PATH. All three, not just rpicam-vid:
    # detect_cameras() asks rpicam-hello first, and on a real Pi that is the
    # real one -- the test would enumerate the physical cameras (whatever is on
    # each port) instead of the fake pair, and fail on hardware it never uses.
    for tool in ("rpicam-vid", "rpicam-hello", "libcamera-hello"):
        shim = os.path.join(bindir, tool)
        with open(shim, "w") as fh:
            fh.write("#!/bin/sh\nexec %s %s \"$@\"\n"
                     % (sys.executable, os.path.join(HERE, "fake_rpicam_vid.py")))
        os.chmod(shim, 0o755)

    # Shim hailo_platform onto PYTHONPATH
    shutil.copy(os.path.join(HERE, "fake_hailo_platform.py"),
                os.path.join(workdir, "hailo_platform.py"))

    # A .hef only has to exist; the fake never reads it
    hef = os.path.join(workdir, "yolov8s.hef")
    open(hef, "wb").write(b"\x00")

    # Stand-in for robot-linkd's local socket: collect every drive command the
    # follower publishes, so the whole tracks -> drive path is under test.
    import socket as _socket
    import threading as _threading
    link_path = os.path.join(workdir, "pi.sock")
    link_srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
    link_srv.bind(link_path)
    link_srv.listen(4)
    drive_cmds = []

    def _link_conn(conn):
        buf = b""
        try:
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    msg = json.loads(line)
                    if msg.get("op") == "status":
                        # Answer like robot-linkd with a live Bone session.
                        conn.sendall(b'{"ok":true,"connected":true,"voltage":11.8,"drive":null}\n')
                    else:
                        drive_cmds.append(msg)
        except OSError:
            pass
        finally:
            conn.close()

    def _link_serve():
        # One thread per connection, like robot-linkd: the follower keeps its
        # drive connection open and queries status on a second one.
        while True:
            try:
                conn, _ = link_srv.accept()
            except OSError:
                return
            _threading.Thread(target=_link_conn, args=(conn,), daemon=True).start()
    _threading.Thread(target=_link_serve, daemon=True).start()

    # Stand-in for the LDS-006 daemon: one return dead ahead at 1.5 m. Counts
    # requests, so the test can see the overlay only polls while it is on.
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    lidar_hits = []

    class _LidarHandler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            lidar_hits.append(time.monotonic())
            d = [0] * 360
            d[0] = 1500
            body = json.dumps({"dist": d, "dist_med": d}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    lidar_srv = ThreadingHTTPServer(("127.0.0.1", 0), _LidarHandler)
    _threading.Thread(target=lidar_srv.serve_forever, daemon=True).start()

    env = dict(os.environ)
    env["PATH"] = bindir + os.pathsep + env["PATH"]
    env["PYTHONPATH"] = workdir + os.pathsep + ROOT + os.pathsep + env.get("PYTHONPATH", "")
    env.update({
        "HTTP_PORT": str(PORT),
        "HEF_PATH": hef,
        "EVENT_DB": os.path.join(workdir, "events.db"),
        "SNAPSHOT_DIR": os.path.join(workdir, "snapshots"),
        "RECORD_DIR": os.path.join(workdir, "recordings"),
        "SNAPSHOT_ON_DETECT": "true",
        "SNAPSHOT_COOLDOWN": "0",
        "TRACK_MIN_HITS": "2",
        "CAM_WIDTH": "1280",
        "CAM_HEIGHT": "720",
        # CAMERAS is deliberately left unset so the auto-enumeration path runs.
        # CAM1_* must reach camera 1 and nothing else.
        "CAM1_FRAMERATE": "15",
        "DETECTION_LOG": "true",
        "PYTHONUNBUFFERED": "1",
        "FOLLOW_ENABLED": "1",
        "FOLLOW_CLASSES": "person",
        "FOLLOW_CAMERA": "0",
        "ROBOT_LINK_SOCKET": link_path,
        "FOLLOW_STATE_FILE": os.path.join(workdir, "follow.json"),
        # Per-camera settings saved from the UI. Default is the project root,
        # which on the Pi is the live cameras.json -- keep the test out of it.
        "CAMERAS_STATE": os.path.join(workdir, "cameras.json"),
        "LIDAR_URL": f"http://127.0.0.1:{lidar_srv.server_address[1]}/scan",
        "LIDAR_POLL_HZ": "10",
    })

    # Seed the event database with the pre-multi-camera schema and a row.
    # A fresh database exercises CREATE TABLE and nothing else, so the ALTER
    # migration only gets tested if there is something to migrate. Getting this
    # wrong bricks the service on exactly the machines that have history worth
    # keeping.
    legacy_db = os.path.join(workdir, "events.db")
    _seed_legacy_db(legacy_db)

    print(f"\nWorkdir: {workdir}")
    print(f"Starting hailo_tracker.py on port {PORT} ...\n")

    log_path = os.path.join(workdir, "server.log")
    log = open(log_path, "w")
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "hailo_tracker.py")],
        cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)

    try:
        # ---- wait for it to come up ----
        up = False
        for _ in range(60):
            if proc.poll() is not None:
                break
            try:
                get("/healthz", timeout=2)
                up = True
                break
            except Exception:
                time.sleep(0.5)

        if not up:
            print("Server never came up. Log:\n")
            print(open(log_path).read())
            return 1

        print("Server up. Waiting for frames to flow...\n")
        time.sleep(6)

        # ---------------- HTTP surface ----------------
        print("HTTP surface")
        status, body, _ = get("/")
        check("GET / returns the UI", status == 200 and b"Hailo Tracker" in body)
        check("UI inlines the COCO list", b'"toothbrush"' in body)
        check("UI inlines the camera list", b'"imx477"' in body and b'"imx708"' in body)

        status, st = get_json("/stats")
        check("GET /stats", status == 200)
        check("frames are being processed", st["frames"] > 10, f"frames={st['frames']}")
        check("pipeline reports healthy", st["healthy"] is True)
        check("fps is plausible", 1.0 < st["fps"] < 120.0, f"fps={st['fps']:.1f}")
        check("no camera restarts", st["capture_errors"] == 0,
              f"errors={st['capture_errors']}")

        # ---------------- cameras ----------------
        print("\nCamera enumeration")
        status, cams = get_json("/cameras")
        check("GET /cameras", status == 200)
        check("both CSI cameras were auto-detected", len(cams) == 2,
              f"{len(cams)} found")

        by_index = {c["index"]: c for c in cams}
        check("camera 0 is the imx708",
              by_index.get(0, {}).get("sensor") == "imx708",
              str(by_index.get(0, {}).get("sensor")))
        check("camera 1 is the imx477",
              by_index.get(1, {}).get("sensor") == "imx477",
              str(by_index.get(1, {}).get("sensor")))
        check("CAM1_* reaches camera 1 and leaves camera 0 alone",
              by_index[1]["framerate"] == 15 and by_index[0]["framerate"] == 30,
              f"cam0={by_index[0]['framerate']}fps cam1={by_index[1]['framerate']}fps")
        check("camera 1 comes up as stream only",
              by_index[0]["detect"] is True and by_index[1]["detect"] is False)

        status, st1 = get_json("/stats/1")
        check("GET /stats/1", status == 200)
        check("camera 1 is producing frames", st1["frames"] > 10,
              f"frames={st1['frames']}")
        check("camera 1 runs no inference while detection is off",
              st1["inference_ms"] == 0.0, f"{st1['inference_ms']} ms")

        check("unknown camera index 404s", status_of("/stats/7") == 404)

        status, jpeg1, _ = get("/snapshot/1")
        check("GET /snapshot/1 returns a JPEG",
              status == 200 and jpeg1[:2] == b"\xff\xd8", f"{len(jpeg1)} bytes")
        _, jpeg0, _ = get("/snapshot/0")
        check("the two cameras publish different frames", jpeg0 != jpeg1,
              f"cam0={len(jpeg0)}B cam1={len(jpeg1)}B")

        counts1 = _count_frames_two_clients(BASE + "/video/1", seconds=3.0)
        check("camera 1 streams over /video/1", min(counts1) > 5, str(counts1))

        check("sensor modes are enumerated",
              len(by_index[0].get("modes") or []) >= 3,
              str(by_index[0].get("modes")))
        check("modes are parsed as real sizes",
              {"width": 1280, "height": 720} in (by_index[0].get("modes") or []),
              str(by_index[0].get("modes")))

        # ---------------- live reconfiguration ----------------
        print("\nLive camera reconfiguration")
        _, before = get_json("/stats/1")

        status, res = post_json("/api/config",
                                {"cameras": {"1": {"effect": "gray"}}})
        check("software effect accepted",
              status == 200 and "cam1.effect" in res["changed"],
              str(res.get("changed")))
        time.sleep(1.5)
        _, cams_now = get_json("/cameras")
        check("effect is reflected in the camera config",
              {c["index"]: c for c in cams_now}[1]["effect"] == "gray")
        _, mid = get_json("/stats/1")
        check("an effect does not restart capture",
              mid["capture_errors"] == before["capture_errors"] and mid["fps"] > 1,
              f"fps={mid['fps']} errors={mid['capture_errors']}")

        status, res = post_json("/api/config",
                                {"cameras": {"1": {"width": 640, "height": 480}}})
        check("resolution change accepted",
              status == 200 and "cam1.width" in res["changed"], str(res.get("changed")))
        time.sleep(7)

        _, cams_now = get_json("/cameras")
        cam1 = {c["index"]: c for c in cams_now}[1]
        check("new resolution is live", cam1["width"] == 640 and cam1["height"] == 480,
              f"{cam1['width']}x{cam1['height']}")

        _, after = get_json("/stats/1")
        check("camera streams again after reconfiguring",
              after["healthy"] and after["fps"] > 1.0, f"fps={after['fps']}")
        # The whole point of request_reconfigure(): an intentional relaunch is
        # not a fault, so it must not inflate the restart counter operators
        # watch for real camera trouble.
        check("a reconfigure is not counted as a capture error",
              after["capture_errors"] == before["capture_errors"],
              f"{before['capture_errors']} -> {after['capture_errors']}")

        _, st0 = get_json("/stats/0")
        check("the other camera was undisturbed",
              st0["healthy"] and st0["capture_errors"] == 0, f"fps={st0['fps']}")

        post_json("/api/config", {"cameras": {"1": {"width": 1280, "height": 720,
                                                   "effect": "none"}}})
        time.sleep(7)

        status, res = post_json("/api/config", {"cameras": {"1": {"effect": "nope"}}})
        _, cams_now = get_json("/cameras")
        check("an unknown effect is rejected, not applied",
              {c["index"]: c for c in cams_now}[1]["effect"] == "none")

        # ---------------- lidar overlay ----------------
        print("\nLidar overlay")
        by = {c["index"]: c for c in cams_now}
        check("lidar_overlay is off by default", not by[0]["lidar_overlay"]
              and not by[1]["lidar_overlay"])
        check("cam1 defaults to lidar_yaw 180 (rear), cam0 to 0",
              by[1]["lidar_yaw"] == 180.0 and by[0]["lidar_yaw"] == 0.0,
              f"{by[0]['lidar_yaw']} / {by[1]['lidar_yaw']}")
        n0 = len(lidar_hits)
        time.sleep(1.0)
        check("lidar daemon is not polled while every overlay is off",
              len(lidar_hits) == n0, f"{len(lidar_hits) - n0} requests")

        _, before0 = get_json("/stats/0")
        status, res = post_json("/api/config", {"cameras": {"0": {
            "lidar_overlay": True, "hfov": 90, "lidar_up_mm": 0}}})
        check("POST lidar_overlay + geometry accepted",
              {"cam0.lidar_overlay", "cam0.hfov"} <= set(res["changed"]), str(res["changed"]))
        time.sleep(1.5)
        check("lidar daemon is polled once an overlay is on", len(lidar_hits) > n0 + 3,
              f"{len(lidar_hits) - n0} requests")
        _, after0 = get_json("/stats/0")
        check("capture was not restarted for a lidar setting",
              after0["capture_errors"] == before0["capture_errors"] and after0["healthy"])

        status, res = post_json("/api/config", {"cameras": {"0": {"hfov": 500}}})
        _, cfg = get_json("/api/config")
        c0 = {c["index"]: c for c in cfg["cameras"]}[0]
        check("an impossible hfov is rejected", c0["hfov"] == 90.0, str(c0["hfov"]))
        status, res = post_json("/api/config", {"lidar_src": "dist", "lidar_max_mm": 3000})
        check("lidar_src / lidar_max_mm accepted",
              res["config"]["lidar_src"] == "dist" and res["config"]["lidar_max_mm"] == 3000)
        status, res = post_json("/api/config", {"lidar_src": "bogus", "lidar_max_mm": 5})
        check("bad lidar_src / lidar_max_mm rejected",
              res["config"]["lidar_src"] == "dist" and res["config"]["lidar_max_mm"] == 3000)

        post_json("/api/config", {"cameras": {"0": {"lidar_overlay": False, "hfov": 66}},
                                  "lidar_src": "dist_med", "lidar_max_mm": 5000})
        time.sleep(1.5)
        n1 = len(lidar_hits)
        time.sleep(1.0)
        check("polling stops when the overlay is turned off", len(lidar_hits) == n1,
              f"{len(lidar_hits) - n1} requests")

        # ---------------- detection + tracking ----------------
        print("\nDetection and tracking")
        status, tracks = get_json("/tracks")
        check("GET /tracks", status == 200)
        check("both synthetic objects are tracked", len(tracks) >= 2,
              f"got {len(tracks)}")

        names = {t["class"] for t in tracks}
        check("red block classified as cat", "cat" in names, str(sorted(names)))
        check("blue block classified as person", "person" in names, str(sorted(names)))
        check("tracks carry stable IDs", all(t["id"] > 0 for t in tracks))
        check("tracks are confirmed", all(t["confirmed"] for t in tracks))

        # Geometry: the stationary blue block is drawn at (120,90)-(260,400)
        # in a 1280x720 frame. If the letterbox round trip is right, the
        # reported box should land within a few px of that.
        person = next((t for t in tracks if t["class"] == "person"), None)
        if person:
            x1, y1, x2, y2 = person["box"]
            tol = 18
            ok = (abs(x1 - 120) < tol and abs(y1 - 90) < tol and
                  abs(x2 - 260) < tol and abs(y2 - 400) < tol)
            check("letterbox round trip puts the box back where it belongs",
                  ok, f"got {person['box']}, expected ~[120, 90, 260, 400]")
        else:
            check("letterbox round trip puts the box back where it belongs", False,
                  "no person track")

        # ---------------- following ----------------
        # The person block sits left of centre and smaller than the default
        # target size, so the follower must steer left and drive forward.
        print("\nFollowing")
        time.sleep(1.0)
        status, follow = get_json("/api/follow")
        check("GET /api/follow", status == 200)
        tgt = follow.get("target") or {}
        check("follower locked on the person", tgt.get("class") == "person", str(tgt))
        bone = follow.get("bone") or {}
        check("follower sees the Bone link and voltage",
              bone.get("link_up") is True and bone.get("voltage") == 11.8, str(bone))
        check("follower reports it is driving", follow.get("sending") is True, str(follow.get("sending")))
        live = [c for c in drive_cmds if c.get("op") == "drive" and (c["x"] or c["y"])]
        check("drive commands reach the robot-link socket", len(live) > 3,
              f"{len(drive_cmds)} received")
        if live:
            last = live[-1]
            check("steers toward the target (left)", last["x"] < 0, str(last))
            check("drives toward a small target (forward)", last["y"] > 0, str(last))
            check("commands carry a ttl", 50 <= last["ttl_ms"] <= 1000, str(last))
        status, res = post_json("/api/follow", {"enabled": False})
        check("POST /api/follow can disable following",
              status == 200 and res["follow"]["enabled"] is False)
        time.sleep(0.5)
        n = len(drive_cmds)
        time.sleep(0.5)
        check("disabled follower goes quiet after one stop",
              len(drive_cmds) == n and drive_cmds and drive_cmds[-1]["x"] == 0
              and drive_cmds[-1]["y"] == 0, f"{len(drive_cmds) - n} more, last {drive_cmds[-1:]}")

        # Choosing a Follow camera that is stream-only turns its detection on.
        status, res = post_json("/api/follow", {"camera": 1, "enabled": True})
        time.sleep(0.3)
        status, st1 = get_json("/stats/1")
        check("picking cam1 as the Follow camera turns its detection on",
              st1.get("detect") is True, str(st1.get("detect")))
        post_json("/api/follow", {"camera": 0, "enabled": False})
        post_json("/api/config", {"cameras": {"1": {"detect": False}}})
        time.sleep(0.5)

        # IDs must survive across frames, not churn every frame
        ids_before = {t["class"]: t["id"] for t in tracks}
        time.sleep(3)
        _, tracks2 = get_json("/tracks")
        ids_after = {t["class"]: t["id"] for t in tracks2}
        stable = all(ids_before.get(k) == v for k, v in ids_after.items()
                     if k in ids_before)
        check("track IDs persist across frames", stable,
              f"{ids_before} -> {ids_after}")

        # ---------------- live config ----------------
        print("\nLive reconfiguration")
        status, res = post_json("/api/config", {"tracked_classes": ["cat"]})
        check("POST /api/config accepted", status == 200 and res["ok"])
        time.sleep(2.5)
        _, tracks3 = get_json("/tracks")
        only_cats = tracks3 and all(t["class"] == "cat" for t in tracks3)
        check("class filter applies without restart", only_cats,
              str(sorted({t["class"] for t in tracks3})))

        status, res = post_json("/api/config", {"conf_thresh": 0.99})
        time.sleep(2.5)
        _, tracks4 = get_json("/tracks")
        check("raising confidence to 0.99 drops everything", len(tracks4) == 0,
              f"{len(tracks4)} tracks remain")

        post_json("/api/config", {"conf_thresh": 0.40, "tracked_classes": []})
        time.sleep(2.5)
        _, tracks5 = get_json("/tracks")
        check("restoring config brings detections back", len(tracks5) >= 2,
              f"{len(tracks5)} tracks")

        status, res = post_json("/api/config", {"conf_thresh": 5.0})
        _, cfg = get_json("/api/config")
        check("out-of-range config is rejected", cfg["conf_thresh"] <= 1.0,
              f"conf={cfg['conf_thresh']}")

        # ---------------- detection on the second camera ----------------
        print("\nDetection on camera 1")
        status, res = post_json("/api/config", {"cameras": {"1": {"detect": True}}})
        check("POST /api/config turns camera 1's NPU on",
              status == 200 and "cam1.detect" in res["changed"],
              str(res.get("changed")))
        time.sleep(5)

        _, st1b = get_json("/stats/1")
        check("camera 1 is now running inference", st1b["inference_ms"] > 0,
              f"{st1b['inference_ms']} ms")
        _, st0b = get_json("/stats/0")
        check("camera 0 keeps running while camera 1 infers",
              st0b["healthy"] and st0b["fps"] > 1.0, f"fps={st0b['fps']}")

        _, st = get_json("/stats")
        npu = st.get("npu") or {}
        check("/stats reports the NPU split", npu.get("mode") in ("scan", "focus")
              and set(npu.get("shares", {})) == {"0", "1"}, str(npu))
        check("a ranked class in view puts the NPU in focus mode",
              npu.get("mode") == "focus" and npu.get("target") is not None
              and npu["shares"].get(str(npu["focus_camera"])) == 0.8,
              str(npu.get("target")))
        check("both detecting cameras get inferences",
              st0b["detect_fps"] > 0 and st1b["detect_fps"] > 0,
              f"cam0={st0b['detect_fps']} cam1={st1b['detect_fps']} det/s")

        _, all_tracks = get_json("/tracks")
        seen = sorted({t.get("camera") for t in all_tracks})
        check("tracks now arrive from both cameras", seen == [0, 1], str(seen))

        _, t1 = get_json("/tracks/1")
        check("camera 1 tracks its moving block",
              any(t["class"] == "cat" for t in t1),
              str(sorted({t["class"] for t in t1})))
        check("camera 1 does not inherit camera 0's scene",
              not any(t["class"] == "person" for t in t1),
              str(sorted({t["class"] for t in t1})))

        _, t0 = get_json("/tracks/0")
        check("per-camera track IDs stay independent",
              bool(t0) and bool(t1), f"cam0={len(t0)} cam1={len(t1)}")

        status, res = post_json("/api/config", {"cameras": {"1": {"detect": False}}})
        time.sleep(3)
        _, t1_off = get_json("/tracks/1")
        check("turning camera 1 back off clears its boxes", len(t1_off) == 0,
              f"{len(t1_off)} tracks remain")
        post_json("/api/config", {"cameras": {"1": {"detect": True}}})
        time.sleep(3)

        # ---------------- images ----------------
        print("\nImage output")
        status, jpeg, headers = get("/snapshot")
        check("GET /snapshot returns JPEG", status == 200 and jpeg[:2] == b"\xff\xd8",
              f"{len(jpeg)} bytes")
        check("snapshot content-type", headers["Content-Type"] == "image/jpeg")

        out_jpg = os.path.join(ROOT, "tests", "output_sample.jpg")
        with open(out_jpg, "wb") as fh:
            fh.write(jpeg)
        print(f"       wrote {out_jpg} for visual inspection")

        # ---------------- MJPEG multi-client ----------------
        print("\nMJPEG stream (two simultaneous clients)")
        counts = _count_frames_two_clients(BASE + "/video", seconds=4.0)
        check("client A received frames", counts[0] > 10, f"{counts[0]} frames")
        check("client B received frames", counts[1] > 10, f"{counts[1]} frames")
        ratio = min(counts) / max(counts) if max(counts) else 0
        check("both clients got the same stream (no frame stealing)", ratio > 0.75,
              f"A={counts[0]} B={counts[1]} ratio={ratio:.2f}")

        # ---------------- events ----------------
        print("\nEvent log")
        status, events = get_json("/events?limit=50")
        check("GET /events", status == 200)
        check("events were recorded", len(events) >= 2, f"{len(events)} rows")
        if events:
            e = events[0]
            check("event rows are well formed",
                  all(k in e for k in ("class", "started_at", "max_conf", "started_iso")),
                  str(sorted(e.keys()))[:90])

        legacy = [e for e in events if e["track_id"] == LEGACY_TRACK_ID]
        check("a pre-multi-camera database still opens", bool(legacy),
              "the legacy row is missing — did the migration run?")
        check("migrated rows are attributed to camera 0",
              bool(legacy) and legacy[0]["camera"] == 0,
              str(legacy[0].get("camera")) if legacy else "no row")

        check("events record which camera saw the object",
              all("camera" in e for e in events),
              str(sorted({e.get("camera") for e in events})))
        _, ev1 = get_json("/events?camera=1")
        check("events can be filtered by camera",
              bool(ev1) and all(e["camera"] == 1 for e in ev1),
              f"{len(ev1)} rows from cam1")

        status, summary = get_json("/events/summary")
        check("GET /events/summary", status == 200 and isinstance(summary, dict),
              str(list(summary.keys())))

        status, csv_body, headers = get("/events.csv")
        check("GET /events.csv", status == 200 and b"track_id,class" in csv_body)
        check("CSV is an attachment",
              "attachment" in headers.get("Content-Disposition", ""))

        status, snaps = get_json("/snapshots")
        check("snapshots were saved on detection", len(snaps) >= 1,
              f"{len(snaps)} files")
        check("snapshot filenames are camera-tagged",
              any("_cam1_" in f for f in snaps) and any("_cam0_" in f for f in snaps),
              str(sorted(snaps)[:3]))

        # ---------------- latency + camera on/off ----------------
        print("\nLatency and camera on/off")
        _, st0 = get_json("/stats/0")
        lat = st0.get("latency_ms") or {}
        check("per-stage latency is reported",
              set(lat) >= {"to_npu", "infer", "to_track", "total"} and lat.get("total", 0) > 0,
              str(lat))

        status, body = post_json("/api/config", {"cameras": {"1": {"enabled": False}}})
        check("camera 1 can be switched off live",
              status == 200 and "cam1.enabled" in (body or {}).get("changed", []), str(body))
        time.sleep(3)
        _, st = get_json("/stats")
        cams = {c["index"]: c for c in st.get("cameras", [])}
        check("an off camera reports off and still counts as healthy",
              cams[1]["enabled"] is False and cams[1]["healthy"] and cams[0]["fps"] > 0,
              f"cam1={cams[1].get('enabled')} fps0={cams[0]['fps']}")
        f1 = cams[1]["frames"]
        time.sleep(1.5)
        _, st = get_json("/stats")
        cams = {c["index"]: c for c in st.get("cameras", [])}
        check("an off camera produces no frames", cams[1]["frames"] == f1,
              f"{f1} -> {cams[1]['frames']}")
        status, _ = get_json("/healthz")
        check("/healthz is ok with a camera off", status == 200)

        status, body = post_json("/api/config", {"cameras": {"1": {"enabled": True}}})
        time.sleep(4)
        _, st = get_json("/stats")
        cams = {c["index"]: c for c in st.get("cameras", [])}
        check("camera 1 comes back when switched on",
              cams[1]["enabled"] is True and cams[1]["frames"] > f1,
              f"{f1} -> {cams[1]['frames']}")

        # ---------------- metrics + health ----------------
        print("\nMonitoring endpoints")
        status, metrics, headers = get("/metrics")
        check("GET /metrics", status == 200 and b"hailo_fps" in metrics)
        check("metrics include per-class counters",
              b"hailo_detections_total{class=" in metrics)
        check("metrics carry a camera label",
              b'hailo_fps{camera="0"}' in metrics and b'hailo_fps{camera="1"}' in metrics)
        check("detection counters are per camera",
              b'hailo_detections_total{class="cat",camera="1"}' in metrics)
        check("metrics are Prometheus text",
              headers["Content-Type"].startswith("text/plain"))

        status, health = get_json("/healthz")
        check("GET /healthz reports ok", status == 200 and health["ok"])

        # ---------------- recording ----------------
        print("\nRecording")
        status, rec = get_json("/api/record")
        check("recording is off at start", status == 200 and rec["recording"] is False)
        status, rec = post_json("/api/record", {"on": True})
        check("POST /api/record starts recording", status == 200 and rec["recording"])
        time.sleep(2.5)
        status, rec = get_json("/api/record")
        check("recording writes frames for both cameras",
              rec["bytes"] > 0 and {f["camera"] for f in rec["files"]} == {0, 1},
              str(rec["files"]))
        status, rec = post_json("/api/record", {"on": False})
        check("POST /api/record stops recording", status == 200 and not rec["recording"])
        files = []
        for _ in range(20):
            status, files = get_json("/recordings")
            if len(files) >= 2:
                break
            time.sleep(0.25)
        check("GET /recordings lists one .mov per camera",
              len(files) == 2 and all(f["name"].endswith(".mov") for f in files),
              str(files))
        if files:
            status, body, headers = get("/recordings/" + files[0]["name"])
            check("a recording downloads as a finished QuickTime file",
                  status == 200 and body[4:8] == b"ftyp" and b"moov" in body[-4096:]
                  and headers["Content-Type"].startswith("video/quicktime"))
            check("no .part files are left behind",
                  not any(n.endswith(".part") for n in
                          os.listdir(os.path.join(workdir, "recordings"))))
            req = urllib.request.Request(BASE + "/recordings/" + files[-1]["name"],
                                         method="DELETE")
            with urllib.request.urlopen(req, timeout=10) as r:
                check("DELETE /recordings/<name> removes it",
                      json.loads(r.read())["deleted"] is True)
        check("a path outside the recordings folder is refused",
              status_of("/recordings/..%2Fevents.db") in (400, 404))

        # ---------------- shutdown ----------------
        print("\nShutdown")
        proc.terminate()
        try:
            proc.wait(timeout=12)
            clean = proc.returncode in (0, -15, 143)
        except subprocess.TimeoutExpired:
            proc.kill()
            clean = False
        check("terminates cleanly on SIGTERM", clean, f"rc={proc.returncode}")

        log.close()
        log_text = open(log_path).read()
        check("no tracebacks in the log", "Traceback" not in log_text)
        check("detections were logged to stdout", "[detect]" in log_text)
        check("detections are attributed to a camera", "[detect] cam1 " in log_text)

        cam0_cmd = next((l for l in log_text.splitlines()
                         if l.startswith("[cam0] rpicam-vid")), "")
        cam1_cmd = next((l for l in log_text.splitlines()
                         if l.startswith("[cam1] rpicam-vid")), "")
        check("each camera is started with its own --camera index",
              "--camera 0" in cam0_cmd and "--camera 1" in cam1_cmd)
        check("autofocus is kept for the imx708",
              "--autofocus-mode" in cam0_cmd, cam0_cmd[:110])
        check("autofocus flags are dropped for the imx477",
              "--autofocus-mode" not in cam1_cmd, cam1_cmd[:110])
        check("camera 1 honours its own framerate",
              "--framerate 15" in cam1_cmd and "--framerate 30" in cam0_cmd)

        # ---- summary ----
        print("\n" + "=" * 58)
        print(f"  {len(PASS)} passed, {len(FAIL)} failed")
        if FAIL:
            for f in FAIL:
                print(f"    FAILED: {f}")
            print("\n  Server log tail:")
            print("    " + "\n    ".join(log_text.strip().splitlines()[-25:]))
        print("=" * 58 + "\n")
        return 1 if FAIL else 0

    finally:
        if proc.poll() is None:
            proc.kill()
        try:
            log.close()
        except Exception:
            pass


def _count_frames_two_clients(url, seconds=4.0):
    """Open two MJPEG readers at once and count boundaries each receives."""
    import threading

    results = [0, 0]

    def reader(idx):
        try:
            with urllib.request.urlopen(url, timeout=seconds + 5) as r:
                deadline = time.time() + seconds
                buf = b""
                while time.time() < deadline:
                    chunk = r.read(16384)
                    if not chunk:
                        break
                    buf += chunk
                    results[idx] += buf.count(b"--frame")
                    buf = buf[-16:]
        except Exception:
            pass

    threads = [threading.Thread(target=reader, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=seconds + 8)
    return results


if __name__ == "__main__":
    sys.exit(main())
