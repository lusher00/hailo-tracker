#!/usr/bin/env python3
# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
# Copyright (c) 2025-2026 Ryan Lush <ryan.lush@gmail.com>
#
# This file is part of hailo-tracker, licensed under the PolyForm
# Noncommercial License 1.0.0. You may use, study, modify, and share
# it for any noncommercial purpose. Commercial use requires a separate
# license from the author -- contact ryan.lush@gmail.com.

"""pisvc — the Pi 5's services on one screen, with the keys to bounce them.

The Pi runs three daemons from three different repos, and answering "is it all
up?" meant three systemctl invocations and reading three walls of status. This
is that question answered in one screen, refreshed once a second, with restart
on a keypress.

    tools/pisvc.py            the console
    tools/pisvc.py --once     one plain-text table, for a pipe or a log
    tools/pisvc.py --units lidar,hailo-tracker    just these

Keys:  up/down  select        r  restart      s  stop        S  start
       l        last 20 log lines             e  enable      d  disable
       q        quit                          f  follow the log (q to come back)

Anything that changes a unit needs root, and sudo needs the terminal, so the
screen is dropped for the moment the command runs and restored afterwards —
rather than a password prompt being swallowed by curses and the tool appearing
to hang.

CPU and memory come from the unit's cgroup, not from its main PID: a service
that forks (or is a shell wrapping a python) charges its children's time
somewhere the PID never sees.
"""

import argparse
import curses
import os
import shutil
import subprocess
import sys
import time

# The unit list and its descriptions live in services.py, shared with the web
# UI's service box: "is it all up?" should not have two answers depending on
# where you ask it.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import services  # noqa: E402

DEFAULT_UNITS = list(services.UNITS)

SHOW_PROPS = ("ActiveState", "SubState", "UnitFileState", "MainPID",
              "ExecMainStartTimestampMonotonic", "LoadState", "Description")


def systemctl(*args, root=False):
    cmd = (["sudo"] if root else []) + ["systemctl"] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True)


def unit_props(unit):
    """One systemctl call per unit. Missing units come back LoadState=not-found."""
    r = systemctl("show", unit, "--no-pager",
                  "--property=" + ",".join(SHOW_PROPS))
    props = {}
    for line in r.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k] = v
    return props


def cgroup_usage(unit):
    """(cpu_seconds_total, mem_bytes) for the unit's whole cgroup, or None.

    cgroup v2 only, which is every Ubuntu this Pi will run. Falls back to None
    rather than guessing from a PID, because a wrong number here is worse than
    a blank.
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


def uptime_str(props):
    mono = props.get("ExecMainStartTimestampMonotonic", "0")
    try:
        started = int(mono) / 1e6
    except ValueError:
        return "—"
    if started <= 0:
        return "—"
    try:
        with open("/proc/uptime") as f:
            now = float(f.read().split()[0])
    except OSError:
        return "—"
    s = int(now - started)
    if s < 0:
        return "—"
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d}d{h:02d}h"
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


class Sampler:
    """Holds the previous CPU reading so a percentage can be worked out."""

    def __init__(self, units):
        self.units = units
        self.prev = {}          # unit -> (wall_time, cpu_seconds)
        self.present = None     # units that exist here, decided on first pass

    def sample(self):
        now = time.monotonic()
        rows = []
        for unit in self.units:
            p = unit_props(unit)
            # A unit that is not installed is not a fault: the same list is
            # meant to work on a Pi that runs only some of these.
            if p.get("LoadState") in ("not-found", "masked"):
                continue
            cpu_s, mem = cgroup_usage(unit)
            pct = None
            if cpu_s is not None:
                was = self.prev.get(unit)
                if was and now > was[0]:
                    pct = 100.0 * (cpu_s - was[1]) / (now - was[0])
                self.prev[unit] = (now, cpu_s)
            rows.append({
                "unit": unit,
                "active": p.get("ActiveState", "?"),
                "sub": p.get("SubState", "?"),
                "enabled": p.get("UnitFileState", "?"),
                "pid": p.get("MainPID", "0"),
                "cpu": pct,
                "mem": mem,
                "up": uptime_str(p),
                "desc": p.get("Description", ""),
            })
        if self.present is None:
            self.present = {r["unit"] for r in rows}
        return rows


def fmt_mem(n):
    if not n:
        return "—"
    for unit, div in (("G", 1 << 30), ("M", 1 << 20), ("K", 1 << 10)):
        if n >= div:
            return f"{n / div:.0f}{unit}"
    return str(n)


def plain(rows):
    print(f"{'UNIT':<16}{'STATE':<16}{'ENABLED':<10}{'CPU':>6}{'MEM':>7}{'UP':>8}")
    for r in rows:
        cpu = "—" if r["cpu"] is None else f"{r['cpu']:.0f}%"
        print(f"{r['unit']:<16}{r['active'] + '/' + r['sub']:<16}"
              f"{r['enabled']:<10}{cpu:>6}{fmt_mem(r['mem']):>7}{r['up']:>8}")


# ── curses ──────────────────────────────────────────────────────────────
def run_shell(cmd, pause=True):
    """Leave curses so sudo can own the terminal, run, come back."""
    curses.endwin()
    print("\n$ " + " ".join(cmd))
    subprocess.run(cmd)
    if pause:
        print("\n-- press Enter --")
        try:
            input()
        except EOFError:
            pass


def draw(stdscr, rows, sel, msg, units_arg):
    h, w = stdscr.getmaxyx()
    stdscr.erase()

    def put(y, x, text, attr=0):
        if 0 <= y < h and 0 <= x < w:
            try:
                stdscr.addstr(y, x, text[:max(0, w - x - 1)], attr)
            except curses.error:
                pass

    green = curses.color_pair(1)
    bold = green | curses.A_BOLD
    red = curses.color_pair(2) | curses.A_BOLD
    amber = curses.color_pair(3)

    put(0, 0, f"PI 5 SERVICES   {time.strftime('%H:%M:%S')}", bold)
    put(1, 0, "-" * (w - 1), green)
    put(2, 0, f"{'UNIT':<16}{'STATE':<16}{'ENABLED':<10}{'CPU':>6}{'MEM':>7}{'UP':>9}  DESCRIPTION", bold)

    for i, r in enumerate(rows):
        y = 3 + i
        state = f"{r['active']}/{r['sub']}"
        cpu = "—" if r["cpu"] is None else f"{r['cpu']:.0f}%"
        line = (f"{r['unit']:<16}{state:<16}{r['enabled']:<10}{cpu:>6}"
                f"{fmt_mem(r['mem']):>7}{r['up']:>9}  {r['desc']}")
        # Colour says one thing only: is this unit doing what it should be.
        if r["active"] == "active":
            attr = green
        elif r["active"] in ("failed",):
            attr = red
        else:
            attr = amber
        if i == sel:
            attr |= curses.A_REVERSE
        put(y, 0, line.ljust(w - 1), attr)

    foot = 3 + len(rows) + 1
    put(foot, 0, "-" * (w - 1), green)
    put(foot + 1, 0, "up/down select   r restart   s stop   S start   "
                     "e enable   d disable", green)
    put(foot + 2, 0, "l last 20 log lines   f follow log   q quit", green)
    if msg:
        put(foot + 4, 0, msg, amber | curses.A_BOLD)
    if units_arg:
        put(foot + 3, 0, f"units: {units_arg}", green | curses.A_DIM)
    stdscr.refresh()


def tui(stdscr, sampler, units_arg):
    curses.curs_set(0)
    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_GREEN, -1)
    curses.init_pair(2, curses.COLOR_RED, -1)
    curses.init_pair(3, curses.COLOR_YELLOW, -1)
    stdscr.nodelay(True)

    rows = sampler.sample()
    sel = 0
    msg = ""
    last = 0.0

    while True:
        now = time.monotonic()
        if now - last >= 1.0:
            rows = sampler.sample()
            last = now
            if sel >= len(rows):
                sel = max(0, len(rows) - 1)
        draw(stdscr, rows, sel, msg, units_arg)

        ch = stdscr.getch()
        if ch == -1:
            time.sleep(0.05)
            continue
        if ch in (ord("q"), ord("Q")):
            return
        if ch in (curses.KEY_DOWN, ord("j")):
            sel = min(sel + 1, len(rows) - 1)
            msg = ""
            continue
        if ch in (curses.KEY_UP, ord("k")):
            sel = max(sel - 1, 0)
            msg = ""
            continue
        if not rows:
            continue
        unit = rows[sel]["unit"]

        # Everything below changes something or shows a log, and both want the
        # real terminal back.
        action = {ord("r"): "restart", ord("s"): "stop", ord("S"): "start",
                  ord("e"): "enable", ord("d"): "disable"}.get(ch)
        if action:
            run_shell(["sudo", "systemctl", action, unit], pause=False)
            stdscr.clear()
            curses.doupdate()
            msg = f"{action} {unit}"
            last = 0.0
            continue
        if ch == ord("l"):
            run_shell(["journalctl", "-u", unit, "-n", "20", "--no-pager"])
            stdscr.clear()
            curses.doupdate()
            continue
        if ch == ord("f"):
            run_shell(["journalctl", "-u", unit, "-f"], pause=False)
            stdscr.clear()
            curses.doupdate()
            continue


def main():
    ap = argparse.ArgumentParser(description="Pi 5 service console")
    ap.add_argument("--once", action="store_true",
                    help="print one plain table and exit")
    ap.add_argument("--units", default="",
                    help="comma-separated unit names, overriding the defaults")
    a = ap.parse_args()

    if not shutil.which("systemctl"):
        print("no systemctl here — this is for the Pi, not the Mac",
              file=sys.stderr)
        return 2

    units = [u.strip() for u in a.units.split(",") if u.strip()] or DEFAULT_UNITS
    sampler = Sampler(units)

    if a.once:
        sampler.sample()          # seed, so CPU has a delta to work from
        time.sleep(1.0)
        plain(sampler.sample())
        return 0

    if not os.isatty(sys.stdout.fileno()):
        print("not a terminal — use --once", file=sys.stderr)
        return 2
    curses.wrapper(tui, sampler, a.units)
    return 0


if __name__ == "__main__":
    sys.exit(main())
