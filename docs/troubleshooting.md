# Troubleshooting

[← back to README](../README.md)

Install-time problems are in [Installation → Troubleshooting](install.md#troubleshooting).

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

**Video panels freeze or go blank until you refresh** — fixed 2026-12-04. The
panels used to be plain `<img src="/video/N">` tags, and a browser never
reopens one of those after its connection ends: a Wi-Fi or Tailscale blip, a
service restart or a deploy left the panel frozen for good. The web UI now
reads each stream with `fetch()`, sees every frame arrive, and reconnects on
its own (backoff 0.5 s up to 5 s) when the stream ends or has been silent for
6 s. The server resends the last frame every 2 s when there is no new one
(camera reconfiguring or switched off), so a quiet feed is never mistaken for
a dead one. A hidden panel or a background tab closes its stream, which also
keeps clear of Chrome's limit of 6 connections per host: once that is used up,
new streams and even the page itself just wait. If a panel still will not come
back, look for other tabs open on the same Pi.

**Video is minutes behind reality** — you're on a build from before the stale-frame fix. The capture loop now discards all but the newest buffered frame. Confirm `dropped` in `/stats` is climbing while `fps` stays steady; that's correct behaviour. See [Architecture](architecture.md#architecture).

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

More detail in [Installation](install.md) and [Setup](setup.md).
