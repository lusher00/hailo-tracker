# Configuration

[← back to README](../README.md)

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

#### SLAM map

The **map** panel (beside the cameras and the lidar plot) and the **SLAM**
card on the Lidar tab show the live map from slam_toolbox. The SLAM itself
runs in `lds006-lidar-utils/slam/` as its own `slam` service on port 8082 (a
bridge: lidar scan + the Bone's wheel encoders into slam_toolbox on ROS 2
Jazzy), so this page only reads it and says "bridge not reachable on :8082"
when it is down. Install and settings: that repo's README, **SLAM**.

Everything is live:

| Control | Where | |
|---|---|---|
| SLAM on/off | map panel button, SLAM card checkbox | starts/stops slam_toolbox and the Bone connection |
| reset / Reset map | map panel, SLAM card | new map from where the bot is now |
| Save map | SLAM card | `~/.local/share/slam/maps/` on the Pi, `.pgm` + `.yaml` (nav2 format) + `.png` |
| track_mm | SLAM card | wheel separation, for heading from the encoders |
| max_tilt_deg | SLAM card | scans taken while the bot leans more than this are dropped |
| lidar_x_mm | SLAM card | scanner ahead of the wheel axle |
| follow / zoom | map panel | keep the robot centred; wheel zooms, double-click fits |

The map shows unknown as near-black, free space grey, walls bright, with the
robot's trail in blue, its pose as a green arrow and the live scan in orange
on top: a wall that does not line up with the map means the pose has slipped.
The Overview's Lidar card has one SLAM state line.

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

### Recording video

The **● rec** button in the HUD header, or the **Record** switch on
Overview → Recording, starts and stops recording live. Every running camera
gets its own file, `recordings/YYYYmmdd-HHMMSS_camN.mov`, and it holds exactly
what the video panel shows: boxes, labels, IDs, trails, the Follow arrow and
bar, lidar dots, ROI and the HUD line, at the stream's JPEG quality. The same
card lists the newest ten files to play, download or delete.

- **Cost**: the draw thread already encodes each annotated frame for
  `/video`; the recorder writes those bytes from its own thread, so there is no
  extra decode or encode, and a slow SD card drops frames from the file, never
  from the stream (the count shows as *dropped*).
- **Timing**: each frame keeps its real time, so playback runs at the speed
  things happened even when the frame rate wandered.
- **Size**: Motion-JPEG is big, roughly the stream's bandwidth — about
  2–3 MB/s (8–10 GB an hour) for one 1280×720 camera at 30 fps and the default
  quality 85. Lower `jpeg_quality` or the
  resolution for long runs.
- **Plays in** QuickTime and VLC. To shrink one for sharing, on the Mac:
  `ffmpeg -i in.mov -c:v libx264 -crf 23 -pix_fmt yuv420p out.mp4`.
- A resolution or rotation change mid-recording starts a new file.
- If the tracker dies mid-recording, the next start finishes the file
  (everything up to the last second).
- Recording is always off after a restart.

| Setting | Default | Meaning |
|---|---|---|
| `RECORD_DIR` | `recordings/` next to the script | where the files go. Excluded from the deploy rsync, so `--delete` never removes them |
| `RECORD_MIN_FREE_MB` | 300 | won't start, and stops by itself, below this much free disk |
