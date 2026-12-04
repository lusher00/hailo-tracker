# Development

[← back to README](../README.md)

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
