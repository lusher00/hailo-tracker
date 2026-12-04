# Findings and gotchas

[← back to README](../README.md)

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
