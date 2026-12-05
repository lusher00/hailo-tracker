# Architecture

[← back to README](../README.md)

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
| `recorder.py` | Records the annotated stream to `.mov` files (Motion-JPEG, no re-encode) |
| `lidar_overlay.py` | Lidar scan projected into a camera picture, and the poller for the lidar daemon |
| (in `webui.py`) | SLAM map panel: reads the SLAM bridge on :8082 (`lds006-lidar-utils/slam`) from the browser; the tracker process has no SLAM code |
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
| `recordings/` | Recorded video — device-owned, gitignored, not rsynced |
| `tests/` | Off-device test harness |
| `doc/` | Diagrams |
