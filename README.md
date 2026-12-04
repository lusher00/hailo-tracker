# Hailo Tracker

Real-time object detection and tracking on a Raspberry Pi 5 with a Hailo-8L NPU. Streams annotated video from one or both CSI cameras to any browser over HTTP.

Labels every object it sees — all 80 COCO classes, each with its own colour, a confidence score, and a track ID that stays with the object as it moves. Narrow it to just cats, or just people, from the web UI without restarting anything.

![architecture](doc/pipeline.svg)

## Hardware

- Raspberry Pi 5 (4GB+)
- Hailo-8L AI Kit — M.2 HAT+ or AI HAT+ (13 TOPS)
- One or two Raspberry Pi camera modules, one per CSI port (tested with an IMX708 / Camera Module 3 on port 0 and an IMX477 / HQ Camera on port 1)

## Features

**Detection**

- ~30 FPS real-time inference on the Hailo-8L
- All 80 COCO classes, per-class colours, cats in green
- Persistent track IDs — "cat #3 was here for 90 seconds", not 2,700 unrelated frames
- Motion trails, confidence thresholding, minimum box size filter
- Region of interest — ignore everything outside a polygon you define

**Cameras**

- Both CSI ports at once — each camera gets its own capture thread, tracker, stats and stream
- Cameras are auto-detected at startup; sensor-specific quirks handled (no autofocus flags sent to an IMX477)
- Detection is per camera and switchable live, so a second camera can be plain video until you want the NPU on it
- Per-camera capture settings — resolution, framerate, rotation and exposure are independent
- Resolution, exposure, white balance and image controls changed live from the browser, one camera at a time
- Software effects — grayscale, invert, edge detect, heat map, sharpen — applied after inference, so what the model sees is never altered
- A camera that stops delivering frames says so on its own panel instead of disappearing

**Interface**

- Live MJPEG stream, no app required
- Control panel: typed confidence value, class picker, display toggles — all applied live (no sliders anywhere)
- One encode shared by every connected client, so a second browser tab costs nothing
- `/snapshot`, `/stats`, `/tracks`, `/events`, `/metrics`, `/healthz`

**Recording**

- SQLite event log — one row per visit, with duration and peak confidence
- Auto-snapshot on new detection, with retention limits
- Webhook POST on detection, for Home Assistant / Node-RED / whatever
- CSV export

**Operations**

- Self-healing capture loop — a camera hiccup restarts the pipeline with backoff instead of freezing the stream
- Configuration by env file, CLI flag, or the web UI; no need to edit Python
- Prometheus metrics endpoint
- `systemd` service with clean SIGTERM shutdown
- Off-device test harness so you can check changes on a laptop

## Quick Start

```bash
git clone https://github.com/lusher00/hailo-tracker
cd hailo-tracker
./download_model.sh      # fetches yolov8s.hef (~23MB)
./install.sh
```

Open `http://<pi-ip>:8080`.

On the robot, git stays on the Mac and the Pi gets an rsynced copy instead of a
clone -- see *Developing from the Mac* below.

If HailoRT isn't installed yet, work through [SETUP.md](SETUP.md) first — about 90 minutes on a fresh system, mostly compile time.

## Developing from the Mac

Git lives on the Mac; the Pi (`pi5-0` in `~/.ssh/config`) gets an rsynced copy
in `~/hailo-tracker`. Open `hailo-tracker.code-workspace` in VS Code and install
the shortcuts once with `./tools/install_keybindings.py --apply` (dry run
without `--apply`). The main ones, all ⌃⌘ (balance_bot uses ⌃⌥, robot-link ⌃⌥⌘):

| Chord | Task |
| --- | --- |
| ⌃⌘B | sync and restart the service |
| ⌃⌘S | sync only, service untouched |
| ⌃⌘⇧B | clean sync (drop stale bytecode on the Pi) and restart |
| ⌃⌘R | terminal: stop the service and run in the foreground |
| ⌃⌘G / ⌃⌘J | terminal: shell on the Pi / follow the journal |
| ⌃⌘I / ⌃⌘X | restart / stop the service |
| ⌃⌘⇧U | status: unit plus `/stats` |
| ⌃⌘T / ⌃⌘⇧T | tests on the Mac / on the Pi |
| ⌃⌘W | open the web UI |

The rsync never touches the Pi's own files: `hailo-tracker.env`, `follow.json`,
`cameras.json`, `events.db*`, `snapshots/`, `*.hef`.

Shell aliases on the Pi (`config/tracker_aliases.sh`, listed by `bhelp`) cover
the service (`hts`/`sht`/`rht`, `htlog`, `htenv`), the endpoints (`htstats`,
`httracks`, `htfollow`, `htfon`/`htfoff`) and robot-link (`links`, `lstat`,
`ldrive`, `lzero`, `linkfg`; see robot-link's README).

## Running by hand

```bash
python3 hailo_tracker.py                          # every camera found, all classes
python3 hailo_tracker.py --classes cat,dog        # pets only
python3 hailo_tracker.py --conf 0.6 --rotate 90
python3 hailo_tracker.py --cameras 0,1            # force both CSI ports
python3 hailo_tracker.py --detect-cameras 0,1     # run the NPU on both
python3 hailo_tracker.py --cameras 0              # single camera, ignore port 1
python3 hailo_tracker.py --snapshots --webhook http://ha.local/api/webhook/cat
python3 hailo_tracker.py --list-cameras
python3 hailo_tracker.py --list-classes
```

Full flag list:

| Flag | Effect |
|------|--------|
| `--port N` | HTTP port |
| `--cameras 0,1` | Which CSI cameras to run (`auto` by default) |
| `--detect-cameras 0,1` | Which cameras run the NPU (camera 0 only by default) |
| `--classes a,b` | Class filter |
| `--conf 0.6` | Confidence threshold |
| `--model path.hef` | Use a specific model |
| `--rotate 0\|90\|180\|270` | Camera rotation |
| `--width` / `--height` / `--fps` | Camera capture settings |
| `--no-track` | Per-frame detection only, no IDs |
| `--no-events` | Don't write to the event log |
| `--snapshots` | Save a JPEG per new detection |
| `--webhook URL` | POST detections to URL |
| `--list-classes` | Print all 80 classes with IDs and exit |
| `--list-cameras` | Print what libcamera can see and exit |

`--width`, `--height`, `--fps` and `--rotate` apply to camera 0. Use the `CAM1_*` variables below for the second camera.

## Configuration

Three ways in, highest priority first: **CLI flag → environment variable → default in `hailo_tracker.py`**.

`install.sh` writes `hailo-tracker.env` next to the script and points the systemd unit at it. Edit that file for anything persistent:

```bash
nano hailo-tracker.env
sudo systemctl restart hailo-tracker
```

```bash
TRACKED_CLASSES=cat,dog,person   # empty = all 80 classes
CONF_THRESH=0.40

CAMERAS=auto                     # auto | 0 | 0,1

CAM_WIDTH=1280
CAM_HEIGHT=720
CAM_FRAMERATE=30
CAM_AUTOFOCUS=continuous
CAM_SHUTTER=20000                # microseconds; blank = auto exposure
CAM_GAIN=2
CAM_ROTATE=0                     # 0, 90, 180, 270

CAM_BRIGHTNESS=                  # -1.0..1.0   blank = leave it to the ISP
CAM_CONTRAST=                    # 1.0 is normal
CAM_SATURATION=                  # 0.0 is mono, 1.0 is normal
CAM_SHARPNESS=                   # 1.0 is normal
CAM_AWB=                         # auto|incandescent|tungsten|fluorescent|indoor|daylight|cloudy
CAM_EFFECT=none                  # none|gray|invert|edges|heat|sharpen

CAM1_FRAMERATE=15                # camera 1 inherits camera 0 unless told otherwise
CAM1_ROTATE=180
CAM1_DETECT=true                 # run the NPU on camera 1 as well

SNAPSHOT_ON_DETECT=true
WEBHOOK_URL=http://homeassistant.local:8123/api/webhook/hailo
```

The file installed by `install.sh` lists every available setting with comments. Confidence, the class filter, the display toggles and every per-camera setting can also be changed live from the web UI. Confidence, class filter and display toggles reset to the file's values on restart. Per-camera settings (resolution, framerate, exposure, flips, effect, detect on/off) are saved to `cameras.json` next to the script whenever they are changed from the UI, and are reapplied on the next start on top of the env file's values; delete `cameras.json` to go back to the env values.

### Multiple cameras

Plug a second module into the other CSI port and it is picked up on the next restart — `CAMERAS` defaults to `auto`, which asks libcamera what is present. `--list-cameras` shows what it found:

```
$ python3 hailo_tracker.py --list-cameras
  0  imx708
  1  imx477
```

Camera 0 reads the unprefixed variables (`CAM_WIDTH`, `CAM_FRAMERATE`, …). Every other camera reads a `CAMN_` prefix and **falls back to whatever camera 0 resolved to**, so you only set what differs:

```bash
CAM_FRAMERATE=30                 # both cameras, unless overridden
CAM1_FRAMERATE=15                # ...except camera 1
CAM1_ROTATE=180                  # mounted upside down
```

Every per-camera setting works this way: `CAM1_WIDTH`, `CAM1_HEIGHT`, `CAM1_FRAMERATE`, `CAM1_ROTATE`, `CAM1_SHUTTER`, `CAM1_GAIN`, `CAM1_EV`, `CAM1_DENOISE`, `CAM1_AUTOFOCUS`, `CAM1_LENS_POSITION`, `CAM1_HFLIP`, `CAM1_VFLIP`, `CAM1_EXTRA_ARGS`, `CAM1_INFER_EVERY_N`, `CAM1_DETECT`, `CAM1_BRIGHTNESS`, `CAM1_CONTRAST`, `CAM1_SATURATION`, `CAM1_SHARPNESS`, `CAM1_AWB`, `CAM1_EFFECT`.

**Detection is opt-in per camera.** Camera 0 runs the NPU; any additional camera comes up as plain video, because two cameras sharing one accelerator halve the inference rate each one gets. Turn it on from the Cameras panel in the web UI, or pin it:

```bash
CAM1_DETECT=true
```

```bash
curl -X POST http://<pi-ip>:8080/api/config \
     -H 'Content-Type: application/json' \
     -d '{"cameras": {"1": {"detect": true}}}'
```

The class filter, confidence threshold and display toggles are global — one NPU, one set of rules. What is per camera: capture settings, track IDs, stats, and whether inference runs at all. Track IDs restart at 1 for each camera, so an event is identified by the `(camera, track_id)` pair; the event log, the CSV export and the webhook payload all carry the camera index.

### NPU sharing

With more than one camera detecting, one NPU thread decides which camera's newest frame to run next (`scheduler.py`):

- **Scan** — nothing detected: the detecting cameras get equal shares, 50/50 with two.
- **Focus** — a camera holds a confirmed track of a class in the Follow ranking (`FOLLOW_CLASSES`, default cat, dog, animal): that camera gets `NPU_FOCUS_SHARE` (default `0.8`) and the others split the remainder, so they are still being scanned. The best-ranked class wins across cameras; between equal ranks the camera already in focus keeps it, then the larger box. An empty Follow class list makes any confirmed track a hit; a class outside a non-empty list never is.
- Focus lasts as long as the track does, including the inferences it coasts through after its last detection, then drops back to scan.

The split only matters when the NPU is the bottleneck. A camera with no new frame waiting never holds the NPU up — the other camera is served instead — and a camera that sat out is not owed a burst afterwards. `CAMN_INFER_EVERY_N` still applies on top: a camera is not eligible until that many new frames have arrived since its last inference.

```bash
NPU_FOCUS_SHARE=0.8     # focus camera's share once a ranked target is seen (0..1)
```

`/stats` carries an `npu` block (`mode`, `focus_camera`, `target`, `shares`, `served`) and a per-camera `detect_fps`; the HUD marks the focus camera with `[focus]` and shows `det/s`. Focus is independent of which camera Follow drives from: Follow still steers from `FOLLOW_CAMERA`.

If a sensor has no focus actuator (IMX477, IMX219, OV5647) the autofocus flags are dropped automatically rather than handed to `rpicam-vid`, which would otherwise refuse to start and show up as a camera that restarts forever.

### Live camera controls

Each camera has its own block in the **Cameras** panel of the web UI. Expand it for resolution, framerate, rotation, flips, shutter, gain, EV, brightness, contrast, saturation, sharpness and white balance.

The **Resolution** dropdown lists the modes that sensor actually has, read from `rpicam-hello --list-cameras` at startup. Anything else is marked *(scaled)*, because the ISP has to crop and resize into it — which matters on a 4:3 sensor like the IMX477, whose smallest native mode is 1332x990 and which has no 720p mode at all.

Two different things happen when you change something:

| Setting | Effect |
|---------|--------|
| Resolution, framerate, rotation, flips, exposure, image controls, white balance | Staged until you press **Apply**, then that camera's `rpicam-vid` is relaunched — about a second of black. The other camera keeps streaming. |
| Effect, and the detect checkbox | Applied on the very next frame. No restart. |
| The **on** checkbox (Overview table and the camera's tab) | Off kills that camera's `rpicam-vid` and stops all its decode, draw and NPU work, so its CPU goes to the others; open video panels show "camN off". On starts it again in about a second. Saved in `cameras.json` (key `enabled`), so it survives a restart. Turning Follow on switches its camera back on. |

`rpicam-vid` reads its settings once at launch and offers no runtime control channel, which is why the first group needs a relaunch. An intentional relaunch is deliberately *not* counted as a capture error and skips the restart backoff, so `capture_errors` in `/stats` still means real camera trouble.

**Effects run after inference**, on the finished frame in the render loop. Detection always sees clean video — running YOLO on an inverted or edge-detected image would wreck it. They cost CPU per frame per camera, and `edges` and `heat` are the expensive ones at 720p30.

Everything here is also settable from the env file (`CAM_EFFECT`, `CAM_AWB`, …) and over HTTP:

```bash
curl -X POST http://<pi-ip>:8080/api/config \
     -H 'Content-Type: application/json' \
     -d '{"cameras": {"0": {"width": 1332, "height": 990, "effect": "heat"}}}'
```

### Camera notes

The defaults come from a build that was pointed at an actual moving cat:

- **1280x720 rather than 1080p.** The network downsamples to 640x640 regardless, so extra pixels only cost JPEG decode and encode time. Raise it if you want a prettier stream and have CPU to spare.
- **`CAM_SHUTTER=20000`** (1/50s) with **`CAM_GAIN=2`** pins exposure. Auto-exposure hunts when a subject crosses the frame, and the resulting motion blur costs real detections.
- **`CAM_AUTOFOCUS=continuous`.** If you set `manual`, you must also set `CAM_LENS_POSITION` (dioptres — `0` is infinity, `2.0` is roughly 50cm). Manual AF with no lens position leaves the lens wherever it was parked, which usually means everything is soft.
- **`CAM_DENOISE=off`** — it adds latency and the network doesn't care.

Outdoors, where light varies a lot, leave `CAM_SHUTTER` and `CAM_GAIN` blank and let the ISP handle it.

### Tracking

The tracker associates detections across frames by IoU overlap, with constant-velocity prediction to ride out brief occlusions.

| Setting | Default | Meaning |
|---------|---------|---------|
| `TRACK_MIN_HITS` | 3 | Frames an object must appear before it counts. Filters the single-frame false positives YOLO throws on textured backgrounds — rugs and blankets love to be "cat". |
| `TRACK_MAX_MISSES` | 15 | Frames to coast a lost object before dropping it. At 30fps that's half a second, enough to survive a chair leg. |
| `TRACK_IOU` | 0.30 | Overlap needed to call two boxes the same object. Lower it for fast movers. |

Set `TRACK_ENABLED=false` (or `--no-track`) for plain per-frame detection with no IDs.

### Following

With robot-link running, the tracker can steer the robot toward a target. Set
it up from the **Follow** card in the web UI (typed values, no sliders) or
`POST /api/follow`.

**What it follows.** A ranked class list, default `cat, dog, animal`
(`animal` = any COCO animal). A higher-ranked class takes over from a lower
one as soon as it appears -- a cat walking in pulls it off the dog. Within a
rank it keeps the locked track ID while it lasts; a new lock goes to the
largest (nearest) box.

**What it sends.** `x` from the target's horizontal offset (positive turns
right), `y` from the box's linear size against the target size (positive is
forward, negative backs off when too close), with drive reduced while the
target is off centre. About 10 commands a second go to robot-linkd's local
socket (`ROBOT_LINK_SOCKET`).

**Which camera.** The Follow card's Camera dropdown lists each camera with its
sensor (`cam0 imx477`, `cam1 imx708`). Picking one -- or turning Follow on --
switches detection on for that camera if it was stream-only (and switches the
camera on if it was off). It does not turn detection off anywhere else.

**When commands go out.** A drive command is sent the moment a detection
produces it, not on a timer. `FOLLOW_RATE_HZ` (default 10) is only a keepalive:
if nothing has gone out for that long, the current command is sent again, and
once detections are older than `FOLLOW_LOST_S` that command is a stop. The
robot-link status query runs on its own thread so it never delays a command.
`latency_ms` in `/api/follow` is the average time from a JPEG leaving
`rpicam-vid` to its drive command being written to robot-linkd.

**The Bone.** Once a second the follower asks robot-linkd for its status. While
the link is down nothing is sent at all. The Follow card shows:

| Line | Shows |
| --- | --- |
| Bone link | `up`, `down`, or `robot-linkd not running` |
| Bone battery | the Bone's pack voltage, forwarded by robot-link |
| Bone control | balance_bot's own verdict: `obeying Pi`, `gate open, waiting for commands`, `stick has control`, `gate closed (dashboard Pi Drive)`, `disarmed`, `balance_bot not running`; `unknown` if the Bone has not said so in 3 s |
| Target | the locked track, or `searching:` and why -- no detections from that camera, none confirmed yet, or what it sees that is not in the class list |
| Command | the `x`/`y` being sent, or why nothing is |

The Pi only proposes: balance_bot keeps balancing, applies Pi commands only
while armed with its dashboard **Pi Drive** gate on and the SBUS stick centred
(the transmitter is not needed), shuts the gate on disarm and e-stop, and
treats an expired command (`FOLLOW_TTL_MS`) as a centred stick. Drive up to
something by hand, let go, and the tracker carries on.

**On the video.** The locked target is ringed, and a gauge at the bottom shows
the command: steer arrow, drive bar, the numbers, and the state -- `PI
DRIVING`, `NO BONE`, or `NOT SENDING`.

**Settings persist** in `follow.json` next to the script (device-owned:
git-ignored and excluded from rsync, so a deploy with `--delete` cannot wipe
it), Follow on/off and Announce included. A restart with Follow on does not
move the robot by itself: the Bone only applies Pi drive when armed, with the
Pi-drive gate open and the stick centred. Saved values win over the env file's
`FOLLOW_*` settings.

```bash
curl -s -X POST localhost:8080/api/follow -H 'Content-Type: application/json' \
     -d '{"enabled": true, "classes": "cat, dog, animal", "max_drive": 0.2}'
curl -s localhost:8080/api/follow       # target, why, command, Bone state, config
```

On the Pi the aliases `htfollow`, `htfon` and `htfoff` do the same.

When disabled it sends one explicit stop and then nothing. If detections stop
arriving for `lost_s` it sends zeros (hold still) until they return.

### Lidar

The **Lidar** card shows the scan from the LDS-006 on this Pi: a polar plot,
the nearest return straight ahead, and the health numbers that say whether the
scanner is actually spinning (revolutions a second, packets a second, checksum
errors, how many of the 360 bins are fresh). Range is a typed field in mm, and
the two buttons spin the motor up and down.

It does **not** read the serial port — the `lds006-lidar-utils` repo's
`lidar_server.py`
does, as its own service on port 8081, and this card polls that daemon. So
they restart independently, and the card says "daemon not reachable on :8081"
if it is not running rather than taking the tracker down with it. The lidar is
display-only for now: nothing here changes what the follower sends.

#### Lidar on the camera picture

Each camera has a `lidar_overlay` checkbox in the Lidar card. Ticked, the
tracker itself fetches the scan from the daemon (`LIDAR_URL`, default
`http://127.0.0.1:8081/scan`) and draws every return that falls inside that
camera's view into the picture: red near, blue at `lidar_max_mm`, the nearest
one in view labelled in metres. It is drawn into the frame before encoding, so
it is in the stream, full screen and snapshots, and it sits under the
detection boxes. The daemon is polled (`LIDAR_POLL_HZ`, 5) only while some
camera has the overlay on; with none on, the tracker makes no lidar requests.

The scan is a horizontal plane; a pinhole model puts each return on the image
from where the scanner sits relative to the camera. Those are per-camera keys,
typed into the camera's block under Cameras, applied on the next frame (no
capture restart), and saved in `cameras.json` with the rest:

| Key | Default | Meaning |
|---|---|---|
| `lidar_overlay` | off | draw the scan on this camera |
| `hfov` | 66 | horizontal field of view of the streamed frame, degrees. 66 is the standard IMX708 module; the IMX477 depends on its lens, and a cropped sensor mode narrows it |
| `lidar_yaw` | 0 (cam0), 180 (others) | scan angle that lies along this camera's axis. Rear camera = 180 |
| `lidar_fwd_mm` | 0 | scanner centre ahead of the lens |
| `lidar_right_mm` | 0 | scanner centre right of the lens |
| `lidar_up_mm` | 0 | scan plane above the lens (negative = below) |
| `cam_tilt` | 0 | camera pitched down relative to the scan plane, degrees |

Global: `lidar_src` — `dist_med` (median of the last few revolutions; steady,
about half a second behind a moving object) or `dist` (the newest revolution,
raw) — and `lidar_max_mm`, returns farther than this are not drawn. Env
defaults `LIDAR_SRC`, `LIDAR_MAX_MM`; per-camera env `CAM_LIDAR_YAW`,
`CAM1_HFOV`, ... as for any other camera key.

Scan angles are the daemon's, after `LIDAR_ANGLE_OFFSET`/`LIDAR_ANGLE_FLIP`:
0 = forward, increasing clockwise seen from above — the same as the polar
plot. Get the polar plot right first; the overlay inherits it.

Setting it up, one key at a time:

1. `lidar_yaw` — a narrow upright object (a table leg, a box edge) dead ahead
   of the camera. Adjust until its dots sit on it left-to-right at the centre.
2. `hfov` — move the object near the left or right edge of the picture. Dots
   outside the object toward the edge: `hfov` too small; inside: too large.
3. `lidar_up_mm` / `cam_tilt` — measure `lidar_up_mm` with a ruler. If the dot
   row is then still above or below the height of the scan plane on objects
   at every distance, it is `cam_tilt`; if near and far objects disagree, it
   is `lidar_up_mm`.
4. `lidar_fwd_mm` / `lidar_right_mm` — measured, not tuned. They only matter
   for objects within a metre or so.

No lens distortion is modelled, so on a wide lens the dots drift off straight
walls near the picture's edges.

### Region of interest

Ignore everything outside a polygon — a food bowl, a doorway, your own garden but not the pavement:

```bash
ROI_POLYGON=[[0.05,0.4],[0.6,0.35],[0.65,0.95],[0.1,0.95]]
SHOW_ROI=true
```

Coordinates are normalised 0–1, so they survive a resolution change. A detection counts only if its centre falls inside.

## Endpoints

| Path | Returns |
|------|---------|
| `/` | Web UI — every camera plus the control panel |
| `/api/services` | GET: the Pi's daemons (state, enabled, cgroup CPU and memory, uptime) plus `board` — cores, cpu, load, memory, SoC temp, `vcgencmd get_throttled` decoded (including under-voltage *since boot*), wifi and RNDIS addresses, and robot-link's state read from its status file. POST `{"unit","action"}`: start/stop/restart one of hailo-tracker, robot-linkd, lidar. CORS-open — the bot dashboard that shows it is served from the Bone |
| `/video` | MJPEG stream from camera 0. Drop into Home Assistant, VLC, or an `<img>` tag |
| `/video/<n>` | MJPEG stream from camera `n` |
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

```bash
curl -s http://<pi-ip>:8080/stats | python3 -m json.tool
curl -s http://<pi-ip>:8080/events/summary | python3 -m json.tool
curl -o cat.jpg http://<pi-ip>:8080/snapshot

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

## Architecture

One `CameraPipeline` per camera, all the way from `rpicam-vid` to the published JPEG. The NPU is the only shared stage, and one thread owns it:

```
cam0 (IMX708)                         cam1 (IMX477)
    ↓ rpicam-vid --camera 0               ↓ rpicam-vid --camera 1
capture thread: pipe → newest JPEG    capture thread: pipe → newest JPEG
    ↓ (one slot)                          ↓ (one slot)
decode thread: decode → rotate        decode thread: decode → rotate
    │   └─ newest frame ─┐    ┌─ newest frame ─┘   │
    │ (one slot)         ↓    ↓          (one slot) │
    │            NPU thread (scheduler.py)         │
    │            pick camera → letterbox → Hailo   │
    │          ┌─ detections ┘    └ detections ─┐  │
    │          ↓                                ↓  │
    │  track thread:                 track thread: │
    │  parse → ROI → tracker         parse → ROI → tracker
    │  → Follow (sent at once)       → Follow (sent at once)
    ↓                                              ↓
draw thread: annotate → encode        draw thread: annotate → encode
    ↓                                     ↓
FramePublisher ──┬── browser 1        FramePublisher ── browser
                 └── Home Assistant
```

Each camera has its own capture, decode, track and draw threads, tracker, stats and publisher, so a hiccup on one camera — a restart, a slow encode, a stalled client — cannot drop frames on the other. What they share is the NPU, the event log and the detection settings.

**The capture thread only reads.** It drains `rpicam-vid`'s pipe as fast as data arrives and keeps the newest complete JPEG in a one-frame slot. Decode, inference and drawing happen elsewhere, so the pipe never backs up. (Before this split, decode and inference ran inline in the capture thread. On a detecting camera every inference was time the pipe was not being read; the 64 KB pipe filled, `rpicam-vid` blocked on its write, and frames queued up inside `rpicam-vid` where nothing could discard them. That was the extra latency cam0 had over the stream-only cam1.)

**Video does not wait for the NPU, and the NPU does not wait for video.** The decode thread only decodes: each new JPEG goes straight to the NPU's slot for that camera and to the draw thread's slot. The draw thread annotates with the boxes from the most recent inference and encodes for the browser. Results go to the track thread, which runs the tracker and then the Follow update (which sends the drive command) the moment each one lands, then logs events. Until 2026-12-04 one render thread did all three, so a new frame and a finished inference both waited behind the previous frame's JPEG encode, and the camera managed only 15–22 of its 30 fps. The tracker is only ever updated on a fresh inference — never with the same detections twice — so `TRACK_MAX_MISSES` counts inferences, not video frames.

**Latency is bounded, throughput is not.** `rpicam-vid` never stops producing. Every hand-off is a one-frame slot that the newer frame overwrites: capture → render holds the newest JPEG, render → NPU the newest decoded frame. If decode and encode can't keep up with the camera, or the NPU can't keep up with the frames offered to it, the older frame is discarded rather than queued. Falling behind therefore costs you frames, never delay. The alternative (processing every frame in order) means a backlog that grows without limit: at 30fps captured and 20fps processed you accumulate ten frames a second, and after two minutes you're watching twenty-second-old video.

`dropped` in `/stats` counts these. A steady non-zero number is normal and healthy; it means the camera is outrunning decode, or decode is outrunning draw + encode, and you're seeing live video rather than a queue. Frames the NPU skips are not counted here; compare `detect_fps` with `fps` for that. Set `CAM_FRAMERATE` to whatever you actually sustain if you'd rather not waste the encode.

## Files

| File | Purpose |
|------|---------|
| `hailo_tracker.py` | Entry point — config, camera, NPU, Flask |
| `tracker.py` | IoU tracker with velocity prediction |
| `events.py` | SQLite event log, snapshot store, webhooks |
| `webui.py` | The browser UI (single self-contained page) |
| `follow.py` | Target following: class ranking, drive command, robot-linkd client |
| `scheduler.py` | NPU scheduling across cameras: 50/50 scan, focus on the best-ranked target |
| `lidar_overlay.py` | Lidar scan projected into a camera picture, and the poller for the lidar daemon |
| `install.sh` / `uninstall.sh` | systemd service, udev rule, env file |
| `download_model.sh` | Fetches the `.hef` |
| `hailo-tracker.env` | Your settings — created by `install.sh`, gitignored |
| `events.db` | SQLite event log — created on first run, gitignored |
| `follow.json` | Follow settings saved from the UI — device-owned, gitignored, not rsynced |
| `cameras.json` | Per-camera settings saved from the UI — device-owned, gitignored, not rsynced |
| `bashrc.pi`, `config/` | The Pi's shell setup and the tracker/robot-link aliases |
| `tools/pisvc.py` | Pi service console — status and restart for every daemon on the board |
| `tools/install_keybindings.py` | Installs the VS Code shortcuts and terminal profiles |
| `snapshots/` | Saved detection frames, if enabled |
| `tests/` | Off-device test harness |
| `doc/` | Diagrams |

## Testing

The harness fakes the camera and the NPU and runs everything else for real, so you can check changes on a laptop before deploying:

```bash
pip install flask opencv-python numpy
./tests/run_tests.sh
```

It starts **two** fake cameras — the stand-in answers `--list-cameras` with an IMX708 on port 0 and an IMX477 on port 1, each advertising sensor modes — so camera enumeration, mode parsing, per-camera config, live reconfiguration and switching detection on and off at runtime are all covered. It also seeds a pre-multi-camera `events.db` so the schema migration is exercised, and checks that changing a camera's resolution restarts only that camera and is not counted as a capture error. It verifies the letterbox round trip, track ID stability, live reconfiguration, multi-client streaming, the event log, and clean shutdown. It writes `tests/output_sample.jpg` so you can eyeball the annotation.

Following is covered twice: `tests/test_follow.py` unit-tests the steering and
drive maths, the ranked class choice, locking, the Bone-down hold, persistence
and the "why" messages; the pipeline harness runs the real tracker against a
fake robot-linkd socket and checks that commands arrive, steer toward the
target, stop when disabled, and that picking a stream-only camera turns its
detection on.

The fake camera tool is put on `PATH` under all three names the tracker may
call -- `rpicam-vid`, `rpicam-hello`, `libcamera-hello` -- so on a real Pi the
harness still sees the fake pair, not the physical cameras.

The lidar overlay has `tests/test_lidar_overlay.py` for the projection maths
(centre, edges, rear camera, height, tilt, offsets), the poller (silent while
no camera wants it) and the drawing; the pipeline harness runs a fake lidar
daemon and checks the keys round-trip, bad values are refused, no capture
restart happens, and polling starts and stops with the checkbox. The harness
keeps its `cameras.json` in its temp directory, so running it on the Pi does
not overwrite the live one.

## Findings and gotchas

- **Hailo's NMS output is y-first.** Each box is `[y_min, x_min, y_max, x_max,
  score]`. Reading it x-first put confident boxes in the wrong place, and the
  tests passed anyway because the fake NPU emitted the same wrong order. The
  default is now `BOX_ORDER=yxyx` and the fake matches the real layout.
- **A test double that agrees with the bug proves nothing.** The same lesson,
  twice: the fake NPU above, and the camera shim, which only replaced
  `rpicam-vid` while enumeration asks `rpicam-hello` first -- on the Pi the
  harness read the real cameras and failed on hardware it never uses.
- **On this robot the HQ camera is on port 0** (`cam0 imx477`, fixed focus) and
  the Camera Module 3 on port 1 (`cam1 imx708`, autofocus) -- the reverse of the
  examples in these docs. The tracker detects each port's sensor, so autofocus
  flags go to the right one either way; pick the Follow camera to match.
- **Following needs detection on the Follow camera.** Choosing cam1 while it was
  stream-only used to do nothing but say "searching"; now it switches detection
  on.
- **"obeying Pi" with x/y at 0 is not a link fault.** The whole path works; the
  follower has no target. Read the Target line.
- **Frames go to the NPU in BGR.** YOLO models are usually trained on RGB. Boxes
  land correctly either way; if class choice or confidence looks off for
  colour-dependent objects, that is the next thing to check.
- **The rsync deploy uses `--delete`.** Anything the Pi writes next to the code
  must be in the task's exclude list (and `.gitignore`), or the next deploy
  deletes it. `follow.json` was added to both.

## Service Management

The **bot dashboard's Pi box** (bottom-left, beside the Bone's) shows the same
units with start/stop/restart buttons, over `/api/services`. It talks to the Pi
directly rather than through robot-link, so it still answers when the link is
the thing that is broken. Control needs root, so `install.sh` writes
`/etc/sudoers.d/hailo-tracker-services` allowing exactly those three verbs on
exactly those three units with no password — `uninstall.sh` removes it. sshd is
shown and deliberately not controllable: stopping it from a web page strands
the board.

Over ssh, `psvc` (`tools/pisvc.py`) puts every daemon this Pi runs on one screen —
hailo-tracker, robot-linkd, lidar and sshd — with state, whether it is enabled,
CPU and memory from the unit's *cgroup* rather than its main PID (so a service
that forks is charged for its children), and how long it has been up. Keys:
`r` restart, `s` stop, `S` start, `e`/`d` enable and disable, `l` for the last
20 log lines, `f` to follow the log, `q` to quit. It drops the screen while a
command runs so sudo can own the terminal rather than having its password
prompt swallowed. `psvcs` prints the same table once, for a pipe or a log.
Units that are not installed are skipped, so the same list works on a Pi
running only some of them.

By hand:

```bash
sudo systemctl status hailo-tracker
sudo journalctl -u hailo-tracker -f    # live logs, including detection events
sudo systemctl restart hailo-tracker
./uninstall.sh
```

## Troubleshooting

**The Pi cannot resolve anything — `git`, `apt` and `pip` hang — but it is
online.** Symptoms that send you the wrong way: ping fails to everything,
*including the router*, while `curl -o /dev/null -w '%{http_code}' https://1.1.1.1`
returns a real status code. Two separate things are true at once — the router
drops ICMP, so every ping test is noise, and it also swallows port 53, so DNS
times out while routed traffic is fine. With a USB/RNDIS link to the Bone in
the picture it looks exactly like the USB interface stealing the default route,
which is why the first thing to check is what is actually broken:

```bash
resolvectl status | head -40        # which link holds DNS, and which server
getent hosts github.com             # nothing printed = the lookup failed
```

`Current Scopes: none` on the USB link clears it of suspicion. If wlan0's only
server is the router and queries to it hang, go around it on port 853:

```bash
nmcli -t -f NAME,DEVICE con show --active
sudo nmcli con mod "<wifi connection>" ipv4.ignore-auto-dns yes \
  ipv4.dns "1.1.1.1#cloudflare-dns.com 1.0.0.1#cloudflare-dns.com" \
  connection.dns-over-tls yes
sudo nmcli con up "<wifi connection>"
resolvectl status wlan0 | head -8   # wants +DNSOverTLS
```

DNS-over-TLS rides on 853, which consumer "DNS protection" features rarely
touch. The cost is that LAN hostnames the router resolved stop working from the
Pi — reach local machines by IP, or add them to `/etc/hosts`. The actual fault
is on the router and applies to every device on the network, the Bone included.

**Follow says `searching:`** — the rest of the line is the reason. *no detections
from camN* means that camera is not detecting (pick it again as the Follow
camera, or tick its detect box); *cam1 sees one -- switch Follow camera?* means
the target is on the other camera; *none confirmed yet* means the track has not
had enough hits; *sees X; none in ...* means the class is not in the list.

**Bone control says `gate closed (dashboard Pi Drive)`** — arm the robot and turn
Pi Drive on in the balance_bot dashboard. The gate shuts on every disarm.

**Bone control says `unknown`** — the Bone has not reported for 3 s: robot-link
on the Bone is older than the Pi's, or robot-link-boned cannot reach balance_bot.

**`HAILO_OUT_OF_PHYSICAL_DEVICES` (error 74)** — "not enough free devices, requested: 1, found: 0". The count is of *free* devices, not present ones, so this means one of two different things. Check which:

```bash
ls -l /dev/hailo0
```

*No such file* — the driver isn't loaded. Usually a kernel update outran the out-of-tree module; see the next entry.

*It exists* — something already has it open. Only one process can hold the NPU:

```bash
sudo fuser -v /dev/hailo0
systemctl is-active hailo-cat-tracker    # an older service of your own?
```

A crashed instance can keep the handle. Kill the PID `fuser` reports and restart. If you have a second Hailo project installed as a service, disable it — both will start at boot and whichever wins locks out the other, which presents as an intermittent failure.

Note that `sudo hailortcli fw-control identify` succeeding does **not** rule this out. It opens the device only briefly, so it works even when a long-lived process holds it.

**Driver missing after a kernel update** — the most common Ubuntu failure. The Hailo PCIe driver is out-of-tree, so a new kernel arrives without it:

```bash
uname -r
find /lib/modules -name 'hailo_pci*'
```

If those disagree, rebuild for the running kernel. The headers for that exact
kernel must be installed first -- a kernel update that arrives without them
leaves DKMS building only for the older kernels, and `/dev/hailo0` missing on
the new one even though `lspci` still shows the Hailo-8:

```bash
sudo apt install -y linux-headers-$(uname -r)
sudo dkms autoinstall -k $(uname -r)
sudo modprobe hailo_pci
```

`dkms status` should list `hailo_pci` for your current kernel. If it doesn't, the driver isn't registered with DKMS and this will break again on the next `apt upgrade` — reinstall it from `hailort-drivers/linux/pcie` so DKMS picks it up.

**`/dev/hailo0` permission denied**

```bash
sudo rmmod hailo_pci && sudo modprobe hailo_pci
```

`./install.sh` writes a udev rule that fixes this permanently. If the node is recreated by something else (a DKMS rebuild, for instance) the rule may not fire:

```bash
sudo udevadm control --reload-rules && sudo udevadm trigger
ls -l /dev/hailo0      # want crw-rw-rw-
```

**Video is minutes behind reality** — you're on a build from before the stale-frame fix. The capture loop now discards all but the newest buffered frame. Confirm `dropped` in `/stats` is climbing while `fps` stays steady; that's correct behaviour. See [Architecture](#architecture).

**`hailo_platform` not found** — use the system Python (`/usr/bin/python3`), not a venv. If you built HailoRT from source the bindings land in `/usr/lib/aarch64-linux-gnu/python3.*/site-packages`; the script adds that path automatically.

**Camera not found**

```bash
rpicam-vid --list-cameras
python3 hailo_tracker.py --list-cameras
```

**Second camera never appears** — if `--list-cameras` shows only one, the Pi isn't seeing the module: check the ribbon seating and orientation, and that no `dtoverlay` in `/boot/firmware/config.txt` is pinning a single sensor. `camera_auto_detect=0` with a single explicit `dtoverlay=imx708` will hide the second port. If `--list-cameras` shows both but only one streams, force it with `CAMERAS=0,1` and read the log for that camera's `rpicam-vid` line and exit code.

**One camera restarts in a loop** — read the `[cam1] error:` lines. `rpicam-vid exited 1` immediately after start is almost always an unsupported flag for that sensor. Autofocus is handled automatically for the sensors listed above; for anything else, set `CAM1_AUTOFOCUS=` (empty) to drop it.

**A camera panel says NO SIGNAL** — that camera is configured and `rpicam-vid` is running, but it has never delivered a frame. The tracker says so after 12 seconds and dumps the last 20 lines `rpicam-vid` wrote to stderr:

```bash
journalctl -u hailo-tracker -b | grep -A22 '\[cam0\]'
```

**`Camera frontend has timed out!` / `Dequeue timer ... has expired`** — the sensor is answering on I²C (it enumerated, its modes were read, the stream was configured) but no pixels are arriving on the CSI-2 lanes. Those are two different physical paths, and this failure means the slow one works and the fast one doesn't.

Reach for a **full power-down before anything else**:

```bash
sudo poweroff
```

then pull the power for 30 seconds. A warm `reboot` never drops the 3.3V rail on the camera connector, so a sensor or CSI PHY latched in a bad state survives every reboot you throw at it — and a camera that fails this way will keep failing across any number of restarts while looking, in software, exactly like a cable fault.

If a cold boot brings it back and it lapses again later, that is a marginal connection rather than a dead one: reseat both ends of the ribbon, and swap the good camera's cable onto the bad one to tell cable from module. No resolution, mode or framerate setting will help — nothing above the physical layer can conjure data that isn't on the wire. Changing the request only *looks* like it helps, because the fault is intermittent.

**No `.hef`** — run `./download_model.sh`, or set `HEF_PATH`.

**Boxes in the wrong place** — the model's input size doesn't match `NN_SIZE`. The startup log warns when it can detect this.

**Boxes mirrored across the diagonal** — the box order doesn't match your model. Hailo's NMS output is `[y1,x1,y2,x2]` (the default, `BOX_ORDER=yxyx`); a model that emits `[x1,y1,x2,y2]` needs `BOX_ORDER=xyxy`.

**Everything's blurry** — see the camera notes; `CAM_AUTOFOCUS=manual` without `CAM_LENS_POSITION` is the usual cause.

**Boxes flicker on and off** — raise `CONF_THRESH`, or raise `TRACK_MAX_MISSES` so the tracker coasts longer.

**False positives on rugs and blankets** — raise `TRACK_MIN_HITS` to 5, and/or `MIN_BOX_AREA_FRAC`.

**Stream stutters with several viewers** — set `STREAM_MAX_FPS=15`, or lower `JPEG_QUALITY`.

**Port 8080 in use** — set `HTTP_PORT`.

More detail in [INSTALL.md](INSTALL.md) and [SETUP.md](SETUP.md).

## Performance

- ~30ms inference per frame on Hailo-8L — this is the floor for yolov8s
- 20–30 FPS end to end at 720p, depending on scene complexity and JPEG size
- ~50–100ms latency, camera to browser
- ~3W NPU power draw
- Tracker overhead is well under 1ms for typical object counts

Where the time goes, in rough order: NPU inference (~30ms, fixed), JPEG decode on the CPU (scales with capture resolution), annotation (scales with object count), JPEG encode (scales with `JPEG_QUALITY`). `/stats` reports `inference_ms` and `encode_ms` separately; whatever's left over between them and your frame time is decode.

**Measuring latency.** `/stats/<n>` has `latency_ms` for each detecting camera, averaged over the last 90 inferences and timed from the moment a JPEG is complete off the `rpicam-vid` pipe:

| Stage | Covers |
| --- | --- |
| `to_npu` | decode, plus waiting for the NPU to take the frame (the other camera's inference, the scheduler) |
| `infer` | letterbox and Hailo inference |
| `to_track` | NPU done until the tracker and Follow have it |
| `total` | pipe until tracker and Follow updated |

`/api/follow` adds `latency_ms`, from the pipe to the drive command written to robot-linkd. None of these include the time inside the camera and `rpicam-vid` (exposure, ISP, MJPEG encode, roughly one to two frame times), the USB link to the Bone, or how fast balance_bot turns once it has the command. Switching off a camera you don't need (the **on** box) frees the most CPU and NPU time.

To buy frames back: lower `CAM_WIDTH`/`CAM_HEIGHT` first (decode dominates above 720p), then `JPEG_QUALITY`, then `INFER_EVERY_N` as a last resort — the tracker coasts between inferences, so 2 or 3 is usually invisible for slow-moving subjects.

**With detection on two cameras** the ~30ms of inference is shared by the scheduler (see [NPU sharing](#npu-sharing)): 50/50 while scanning, 80/20 toward the camera holding the best target. Both keep streaming video at full framerate either way. `detect_fps` in `/stats` shows the inference rate each camera is actually getting.

## Roadmap

- [ ] Line-crossing and dwell-time rules
- [ ] Per-class confidence thresholds
- [x] Multi-camera support
- [ ] Send detection position to a robot controller (BeagleBone Blue)

## License

Copyright (c) 2025 Ryan Lush. Free for personal, educational, and open-source use. Commercial use requires written permission — ryan.lush@gmail.com

## Acknowledgments

Hailo for the accelerator and HailoRT SDK, Ultralytics for YOLOv8, and the Raspberry Pi Foundation.
