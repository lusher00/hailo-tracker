# Operations

[← back to README](../README.md)

To reach the HUD away from home, see [Remote access](remote-access.md).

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
hailo-tracker, robot-linkd, lidar, slam and sshd — with state, whether it is enabled,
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

**With detection on two cameras** the ~30ms of inference is shared by the scheduler (see [NPU sharing](configuration.md#npu-sharing)): 50/50 while scanning, 80/20 toward the camera holding the best target. Both keep streaming video at full framerate either way. `detect_fps` in `/stats` shows the inference rate each camera is actually getting.
