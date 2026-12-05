# HTTP API and events

[← back to README](../README.md)

## Endpoints

| Path | Returns |
|------|---------|
| `/` | Web UI — every camera plus the control panel |
| `/api/services` | GET: the Pi's daemons (state, enabled, cgroup CPU and memory, uptime) plus `board` — cores, cpu, load, memory, SoC temp, `vcgencmd get_throttled` decoded (including under-voltage *since boot*), wifi and RNDIS addresses, and robot-link's state read from its status file. POST `{"unit","action"}`: start/stop/restart one of hailo-tracker, robot-linkd, lidar, slam. CORS-open — the bot dashboard that shows it is served from the Bone |
| `/video` | MJPEG stream from camera 0. Drop into Home Assistant, VLC, or an `<img>` tag |
| `/video/<n>` | MJPEG stream from camera `n` . While no new frame arrives, the last one is resent every 2 s, so the connection never goes silent |
| `/snapshot` | Latest annotated frame from camera 0, single JPEG |
| `/snapshot/<n>` | Latest annotated frame from camera `n` |
| `/cameras` | Every per-camera setting, plus the sensor's available modes and the valid effect and white-balance values |
| `/tracks` | What's in frame right now across every camera, with IDs and boxes |
| `/tracks/<n>` | The same for camera `n` only |
| `/stats` | Totals for the whole rig, plus a `cameras` array with per-camera detail |
| `/stats/<n>` | Just camera `n` |
| `/events` | Recent detection events. `?limit=`, `?class=`, `?since=`, `?camera=` |
| `/events/summary` | Per-class visit counts and total time in frame. `?camera=` |
| `/events.csv` | Full event log as CSV. `?camera=` |
| `/snapshots` | Saved snapshot filenames |
| `/snapshots/<name>` | A specific saved snapshot |
| `/metrics` | Prometheus exposition format — every series carries a `camera` label |
| `/healthz` | 200 if a frame arrived in the last 10s, else 503 |
| `/api/config` | GET current settings; POST to change them live, globally or per camera |
| `/api/follow` | GET follow target, command and counters; POST to enable/disable or change follow settings |
| `/api/snapshot` | POST to save the current frame to disk on demand |
| `/api/record` | GET recording state (`recording`, `seconds`, `bytes`, open `files`, `dropped`, `stopped_why`, `free_mb`); POST `{"on": true}` / `{"on": false}` to start or stop recording every running camera. 507 if the disk is below `RECORD_MIN_FREE_MB` |
| `/recordings` | Saved recordings, newest first: `name`, `bytes`, `mtime` |
| `/recordings/<name>` | GET the `.mov` (`?dl=1` to download); DELETE removes it |

```bash
curl -s http://<pi-ip>:8080/stats | python3 -m json.tool
curl -s http://<pi-ip>:8080/events/summary | python3 -m json.tool
curl -o cat.jpg http://<pi-ip>:8080/snapshot

# Record a run, then fetch the newest file
curl -X POST http://<pi-ip>:8080/api/record -H 'Content-Type: application/json' -d '{"on": true}'
curl -X POST http://<pi-ip>:8080/api/record -H 'Content-Type: application/json' -d '{"on": false}'
curl -s http://<pi-ip>:8080/recordings | python3 -m json.tool

# Switch to cats-only without restarting
curl -X POST http://<pi-ip>:8080/api/config \
     -H 'Content-Type: application/json' \
     -d '{"tracked_classes": ["cat"], "conf_thresh": 0.5}'

# Start running the NPU on the second camera
curl -X POST http://<pi-ip>:8080/api/config \
     -H 'Content-Type: application/json' \
     -d '{"cameras": {"1": {"detect": true}}}'

# Re-resolution camera 0 and give it a false-colour view
curl -X POST http://<pi-ip>:8080/api/config \
     -H 'Content-Type: application/json' \
     -d '{"cameras": {"0": {"width": 1332, "height": 990, "effect": "heat"}}}'

# What modes does each sensor actually have?
curl -s http://<pi-ip>:8080/cameras | python3 -m json.tool
```

### Webhook payload

```json
{
  "event": "detection",
  "timestamp": 1754238401.22,
  "iso": "2026-08-03T16:26:41",
  "camera": 1,
  "track": {
    "id": 7, "class": "cat", "class_id": 15,
    "box": [822, 440, 1000, 558],
    "conf": 0.93, "max_conf": 0.94,
    "hits": 12, "duration_s": 0.4, "confirmed": true
  }
}
```

Fired once when a track is confirmed, not per frame. Delivery is fire-and-forget on a background thread — a dead endpoint can't stall the video.

## Event log

One row per track, not per frame:

```bash
sqlite3 events.db \
  "SELECT camera, class, COUNT(*), ROUND(SUM(duration_s)/60,1) AS minutes
   FROM events GROUP BY camera, class ORDER BY 3 DESC;"
```

```
cat|47|182.4
person|12|31.7
dog|3|4.2
```

Rows older than `EVENT_RETENTION_DAYS` (default 30) are pruned hourly.

## COCO Classes

Full list via `python3 hailo_tracker.py --list-classes`. Common ones:

| Class | ID | Class | ID |
|-------|----|-------|----|
| person | 0 | cat | 15 |
| bicycle | 1 | dog | 16 |
| car | 2 | horse | 17 |
| bird | 14 | bottle | 39 |
