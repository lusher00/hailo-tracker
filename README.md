# Hailo Tracker

Real-time object detection and tracking on a Raspberry Pi 5 with a Hailo-8L NPU. Streams annotated video from one or both CSI cameras to any browser over HTTP.

Labels every object it sees — all 80 COCO classes, each with its own colour, a confidence score, and a track ID that stays with the object as it moves. Narrow it to just cats, or just people, from the web UI without restarting anything.

![architecture](docs/pipeline.svg)

## Documentation

| I want to… | Read |
| --- | --- |
| Get HailoRT, the driver and cameras working on a fresh Pi | [Setup](docs/setup.md) |
| Install, verify or uninstall the tracker service | [Installation](docs/install.md) |
| Open the HUD, from home or away | `http://rp5-ubuntu.local:8080` · [Remote access (Tailscale)](docs/remote-access.md) |
| Change cameras, tracking, following, lidar or ROI settings | [Configuration](docs/configuration.md) |
| Call an endpoint, read the event log or webhook payload | [HTTP API and events](docs/api.md) |
| Edit on the Mac, sync, run by hand, run tests | [Development](docs/development.md) |
| Understand the pipeline and which file does what | [Architecture](docs/architecture.md) |
| Start, stop or check the service; performance numbers | [Operations](docs/operations.md) |
| Fix something that's broken | [Troubleshooting](docs/troubleshooting.md) |
| Avoid something that's bitten before | [Findings and gotchas](docs/gotchas.md) |

The robot it rides on is documented in [balance_bot](https://github.com/lusher00/balance_bot).

---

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
- `/snapshot`, `/api/record`, `/recordings`, `/stats`, `/tracks`, `/events`, `/metrics`, `/healthz`

**Recording**

- Record button in the HUD (header **● rec**, or Overview → Recording): saves every running camera's annotated video — boxes, labels, Follow arrow, lidar dots, HUD — to a `.mov` on the Pi, live on/off, and lists the files to play, download or delete. It writes the JPEGs the stream already encodes, so it adds no encode work on the Pi; frames keep their real timing; a crash mid-recording is finished at the next start
- SQLite event log — one row per visit, with duration and peak confidence
- Auto-snapshot on new detection, with retention limits
- Webhook POST on detection, for Home Assistant / Node-RED / whatever
- CSV export

**SLAM map**

- A **map** panel beside the cameras and the lidar plot: the live slam_toolbox map, the robot's pose and trail, and the current scan drawn on top in orange so a wall that disagrees with the map stands out. Its **SLAM on/off** button and **reset** are live; wheel to zoom, double-click to fit, **follow** to keep the robot centred. Lidar tab → SLAM has the same switch plus track_mm, max_tilt_deg, lidar_x_mm and Save map. Overview → Lidar shows the SLAM state
- The map comes from the SLAM bridge in [lds006-lidar-utils](https://github.com/lusher00/lds006-lidar-utils) (`slam/`, port 8082, its own `slam` service), so this page only reads it; `slam` is in the services list for start/stop/restart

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
clone -- see [Development](docs/development.md#developing-from-the-mac).

If HailoRT isn't installed yet, work through [Setup](docs/setup.md) first — about 90 minutes on a fresh system, mostly compile time.

## Roadmap

- [ ] Line-crossing and dwell-time rules
- [ ] Per-class confidence thresholds
- [x] Multi-camera support
- [ ] Send detection position to a robot controller (BeagleBone Blue)

## License

Copyright (c) 2025 Ryan Lush. Free for personal, educational, and open-source use. Commercial use requires written permission — ryan.lush@gmail.com

## Acknowledgments

Hailo for the accelerator and HailoRT SDK, Ultralytics for YOLOv8, and the Raspberry Pi Foundation.
