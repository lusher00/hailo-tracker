# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2025-2026 Ryan Lush <ryan.lush@gmail.com>
#
# This file is part of hailo-tracker, licensed under the PolyForm
# Noncommercial License 1.0.0. Commercial use requires a separate license
# from the author -- ryan.lush@gmail.com.

"""The Pi's daemons: what state they are in, and the two verbs that change it.

Shared by the web UI's service box and by tools/pisvc.py, because the question
"is it all up?" should not have two answers depending on where you ask it.

The Pi runs daemons from three separate repos. A unit that is not installed is
skipped rather than reported broken, so the same list works on a board that has
only some of them.

CONTROL NEEDS ROOT. The tracker runs as an ordinary user, so start/stop/restart
go through sudo, which only works because install.sh drops a sudoers rule
allowing exactly these verbs on exactly these units with no password. That rule
is why UNITS below is an allowlist and not a parameter: whatever a caller asks
for is checked against it before a command is built, so a request cannot reach
systemctl with a unit name of its own choosing.
"""

import glob
import json
import os
import re
import socket
import subprocess
import time

# unit -> what it is, for anyone reading the box who did not write it.
UNITS = {
    "hailo-tracker": "camera + NPU tracker",
    "robot-linkd": "link to the Bone",
    "lidar": "LDS-006 scanner",
    "slam": "SLAM bridge + slam_toolbox",
    "ssh": "remote shell",
}

# ssh is listed so its state is visible; it is deliberately NOT controllable
# from a web page, since stopping it strands the board.
CONTROLLABLE = {"hailo-tracker", "robot-linkd", "lidar", "slam"}
ACTIONS = ("start", "stop", "restart")

_SHOW = ("ActiveState", "SubState", "UnitFileState", "MainPID",
         "ExecMainStartTimestampMonotonic", "LoadState", "Description")

_prev_cpu = {}          # unit -> (monotonic, cpu_seconds)


def _props(unit):
    r = subprocess.run(
        ["systemctl", "show", unit, "--no-pager",
         "--property=" + ",".join(_SHOW)],
        capture_output=True, text=True)
    out = {}
    for line in r.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def _cgroup(unit):
    """CPU seconds and memory for the unit's whole cgroup.

    Not the main PID: a service that forks, or a shell wrapping a python,
    charges its children's time somewhere a PID-based reading never sees.
    """
    base = f"/sys/fs/cgroup/system.slice/{unit}.service"
    cpu = mem = None
    try:
        with open(f"{base}/cpu.stat") as f:
            for line in f:
                if line.startswith("usage_usec"):
                    cpu = int(line.split()[1]) / 1e6
                    break
    except OSError:
        pass
    try:
        with open(f"{base}/memory.current") as f:
            mem = int(f.read().strip())
    except OSError:
        pass
    return cpu, mem


def _uptime_s(props):
    try:
        started = int(props.get("ExecMainStartTimestampMonotonic", "0")) / 1e6
    except ValueError:
        return None
    if started <= 0:
        return None
    try:
        with open("/proc/uptime") as f:
            now = float(f.read().split()[0])
    except OSError:
        return None
    return max(0, int(now - started))


def status(units=None):
    """One row per installed unit. CPU% is against the previous call."""
    now = time.monotonic()
    rows = []
    for unit in (units or UNITS):
        p = _props(unit)
        if p.get("LoadState") in ("not-found", "masked", ""):
            continue
        cpu_s, mem = _cgroup(unit)
        pct = None
        if cpu_s is not None:
            was = _prev_cpu.get(unit)
            if was and now > was[0]:
                pct = round(100.0 * (cpu_s - was[1]) / (now - was[0]), 1)
            _prev_cpu[unit] = (now, cpu_s)
        rows.append({
            "unit": unit,
            "what": UNITS.get(unit, ""),
            "active": p.get("ActiveState", "?"),
            "sub": p.get("SubState", "?"),
            "enabled": p.get("UnitFileState", "?"),
            "pid": int(p.get("MainPID", "0") or 0),
            "cpu": pct,
            "mem": mem,
            "uptime_s": _uptime_s(p),
            "controllable": unit in CONTROLLABLE,
            "description": p.get("Description", ""),
        })
    return rows


def control(unit, action):
    """start / stop / restart one allowlisted unit. Returns (ok, message).

    Restarting hailo-tracker from hailo-tracker's own web page works — systemd
    replaces the process, the browser's next poll fails, and the one after it
    succeeds — but nothing can be reported back about it, because the reporter
    is what is being restarted. Say so rather than appearing to hang.
    """
    if unit not in CONTROLLABLE:
        return False, f"{unit} is not controllable from here"
    if action not in ACTIONS:
        return False, f"{action} is not one of {', '.join(ACTIONS)}"
    r = subprocess.run(["sudo", "-n", "systemctl", action, unit],
                       capture_output=True, text=True, timeout=30)
    if r.returncode == 0:
        return True, f"{action} {unit}"
    err = (r.stderr or r.stdout or "").strip().splitlines()
    msg = err[-1] if err else f"exit {r.returncode}"
    if "password" in msg.lower() or "sudo:" in msg:
        msg = "sudo refused — rerun ./install.sh to install the sudoers rule"
    return False, msg


# ── the board itself ────────────────────────────────────────────────────
#
# The bot dashboard shows the same shape of numbers for the Bone, read from
# balance_bot's telemetry. These are the Pi's, read from /proc and /sys, so
# one glance covers both boards.

_prev_cpu_total = None          # (idle, total) from the last call


def _cpu_percent():
    """Whole-board busy, iowait counted as busy — the Bone's reading counts it
    that way, and two boards with different definitions is worse than none."""
    global _prev_cpu_total
    try:
        with open("/proc/stat") as f:
            parts = [int(x) for x in f.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)   # idle + iowait
    total = sum(parts)
    was, _prev_cpu_total = _prev_cpu_total, (idle, total)
    if not was:
        return None
    d_idle, d_total = idle - was[0], total - was[1]
    if d_total <= 0:
        return None
    return round(100.0 * (d_total - d_idle) / d_total, 1)


def _temp_c():
    """The SoC's own sensor. Globbed rather than hard-coded: the zone that is
    the CPU moves between kernels, and a wrong zone reads a different chip."""
    for pat in ("/sys/class/thermal/thermal_zone*/temp",
                "/sys/class/hwmon/hwmon*/temp1_input"):
        for path in sorted(glob.glob(pat)):
            try:
                with open(path) as f:
                    v = int(f.read().strip())
            except (OSError, ValueError):
                continue
            c = v / 1000.0 if v > 1000 else float(v)
            if 5.0 < c < 150.0:
                return round(c, 1)
    return None


def _throttled():
    """The Pi's own verdict on its power supply, which nothing else reveals.

    Bit 0 is under-voltage NOW, bit 16 is under-voltage SINCE BOOT. On a robot
    sharing a pack with two motors, a brown-out that already happened is the
    single most useful thing this board can tell you — it explains crashes,
    dropped USB and corrupted cards, and it leaves no other trace.
    """
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"],
                             capture_output=True, text=True, timeout=2).stdout
        bits = int(out.strip().split("=")[1], 16)
    except Exception:                                   # noqa: BLE001
        return None
    return {
        "raw": bits,
        "undervolt_now": bool(bits & 0x1),
        "undervolt_since_boot": bool(bits & 0x10000),
        "throttled_now": bool(bits & 0x4),
        "throttled_since_boot": bool(bits & 0x40000),
    }


def _addr(prefixes=("usb", "enx", "eth")):
    """The RNDIS address, by whatever name this kernel gave the interface.

    It is `usb0` on some boots and `enxf45eab4ef91f` on others — the name is
    derived from the gadget's MAC — so the interface is found by its 192.168.7
    address rather than by a name that changes.
    """
    out = {}
    try:
        txt = subprocess.run(["ip", "-4", "-o", "addr"], capture_output=True,
                             text=True, timeout=2).stdout
    except Exception:                                   # noqa: BLE001
        return out
    for line in txt.splitlines():
        m = re.match(r"\d+:\s+(\S+)\s+inet\s+(\S+)", line)
        if not m:
            continue
        name, cidr = m.group(1), m.group(2)
        if name.startswith("lo"):
            continue
        ip = cidr.split("/")[0]
        if ip.startswith("192.168.7.") or name.startswith(prefixes):
            out.setdefault("rndis", {"iface": name, "ip": ip})
        elif name.startswith("wl"):
            out.setdefault("wifi", {"iface": name, "ip": ip})
    return out


def _wifi_signal():
    """dBm on the wireless interface, from /proc/net/wireless."""
    try:
        with open("/proc/net/wireless") as f:
            for line in f.readlines()[2:]:
                parts = line.split()
                if len(parts) > 3:
                    return int(float(parts[3].rstrip(".")))
    except (OSError, ValueError, IndexError):
        pass
    return None


def _robot_link():
    """What the Pi's robot-link daemon says about the link to the Bone.

    Read from its status file rather than its socket: this runs on every poll
    of the dashboard, and a file read cannot block on a daemon that is wedged.
    """
    path = os.environ.get("ROBOT_LINK_STATUS_FILE", "/run/robot-link/status.json")
    try:
        with open(path) as f:
            st = json.load(f)
    except (OSError, ValueError):
        return {"up": False, "reason": "no status file"}
    age = time.time() - float(st.get("updated", 0) or 0)
    return {
        "up": bool(st.get("connected")) and age < 15,
        "age_s": round(age, 1),
        "bone_host": st.get("bone_host"),
        "voltage": st.get("voltage"),
        "stale": age >= 15,
    }


def board():
    """Everything the dashboard shows for a board, Pi edition."""
    try:
        load1 = os.getloadavg()[0]
    except OSError:
        load1 = None
    mem_total = mem_avail = None
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_total = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1])
                    break
    except (OSError, ValueError):
        pass
    addrs = _addr()
    return {
        "host": socket.gethostname(),
        "cores": os.cpu_count() or 1,
        "cpu": _cpu_percent(),
        "load1": round(load1, 2) if load1 is not None else None,
        "mem_total_kb": mem_total,
        "mem_avail_kb": mem_avail,
        "temp_c": _temp_c(),
        "throttled": _throttled(),
        "uptime_s": _uptime_seconds(),
        "wifi": dict(addrs.get("wifi") or {}, signal=_wifi_signal()),
        "rndis": addrs.get("rndis"),
        "robot_link": _robot_link(),
    }


def _uptime_seconds():
    try:
        with open("/proc/uptime") as f:
            return int(float(f.read().split()[0]))
    except (OSError, ValueError):
        return None
