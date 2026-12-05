# Remote access (Tailscale)

[← back to README](../README.md)

The HUD can be opened from the phone anywhere through [Tailscale](https://tailscale.com).
Nothing is port-forwarded on the router, on purpose: the pages can drive the
robot. Set up 2026-12-04.

The full write-up, covering both the Pi and the BeagleBone, the subnet route,
the bot dashboard's *Pi 5 host* setting and troubleshooting, lives in
balance_bot: [docs/remote-access.md](https://github.com/lusher00/balance_bot/blob/main/docs/remote-access.md).

## This Pi

| | |
| --- | --- |
| Tailscale name | `rp5-ubuntu` (`rp5-ubuntu.<tailnet>.ts.net`) |
| Tailscale IP | `tailscale ip -4` on the Pi (a 100.x address) |
| LAN IP | `192.168.1.126` (`rp5-ubuntu.local`) |
| Subnet route | advertises `192.168.1.0/24`, approved in the admin console |
| HUD | `http://<pi-tailscale-ip>:8080/` |
| Lidar | port 8081 (the HUD finds it on the host it was opened from) |
| SLAM bridge | port 8082 (same; map panel and Lidar tab → SLAM) |

IP forwarding for the subnet route is set in `/etc/sysctl.d/99-tailscale.conf`.

```bash
tailscale status
sudo tailscale up --advertise-routes=192.168.1.0/24 --hostname=rp5-ubuntu   # re-apply
```
