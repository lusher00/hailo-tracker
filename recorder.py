#!/usr/bin/env python3

# Copyright (c) 2025 Ryan Lush <ryan.lush@gmail.com>
#
# Free for personal, educational, and open-source use.
# Commercial use requires written permission from the author.
# Contact: ryan.lush@gmail.com
"""
recorder.py — record the annotated stream (boxes, labels, Follow, lidar, HUD)
to a .mov file you can open in QuickTime or VLC.

It costs almost nothing on the Pi: the draw thread already JPEG-encodes every
annotated frame for /video, and those same bytes are what gets written. No
decode, no re-encode, no ffmpeg. The file is Motion-JPEG in a QuickTime
container, with each frame's real timestamp, so playback runs at the speed
things happened even when the frame rate wandered.

Writing happens on a thread of its own behind a short queue, so a slow SD card
can never hold up the draw thread; if the queue is full the frame is dropped
from the recording (and counted), never from the stream.

While recording, the frames go to NAME.mov.part and their offsets, sizes and
times to NAME.mov.idx. Stop writes the QuickTime index and renames the file to
NAME.mov. If the tracker dies mid-recording, the next start finishes any
leftover .part file from its .idx, so a crash loses at most the last second.
"""

import os
import queue
import shutil
import struct
import threading
import time
from datetime import datetime

# Media timescale: ticks per second for sample durations.
TIMESCALE = 1000
# Unity transform matrix, as QuickTime writes it.
_MATRIX = struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
_FTYP = struct.pack(">I4s4sI4s", 20, b"ftyp", b"qt  ", 0x20050300, b"qt  ")


def _atom(kind, *payload):
    body = b"".join(payload)
    return struct.pack(">I4s", 8 + len(body), kind) + body


def _full(kind, version, flags, *payload):
    return _atom(kind, struct.pack(">I", (version << 24) | flags), *payload)


def _durations(times_ms):
    """Per-frame durations from capture times; the last frame gets the mean."""
    n = len(times_ms)
    if n == 0:
        return []
    if n == 1:
        return [100]
    d = [max(1, int(round(times_ms[i + 1] - times_ms[i]))) for i in range(n - 1)]
    d.append(max(1, int(round(sum(d) / len(d)))))
    return d


def _run_length(values):
    runs = []
    for v in values:
        if runs and runs[-1][1] == v:
            runs[-1][0] += 1
        else:
            runs.append([1, v])
    return runs


def build_moov(width, height, offsets, sizes, times_ms):
    """The QuickTime index for len(sizes) Motion-JPEG frames."""
    durs = _durations(times_ms)
    total = sum(durs)
    n = len(sizes)

    mvhd = _full(b"mvhd", 0, 0, struct.pack(
        ">IIII I H 10x", 0, 0, TIMESCALE, total, 0x00010000, 0x0100),
        _MATRIX, b"\0" * 24, struct.pack(">I", 2))
    tkhd = _full(b"tkhd", 0, 0x0f, struct.pack(
        ">IIIII 8x HHH 2x", 0, 0, 1, 0, total, 0, 0, 0),
        _MATRIX, struct.pack(">II", width << 16, height << 16))
    mdhd = _full(b"mdhd", 0, 0, struct.pack(">IIIIHH", 0, 0, TIMESCALE, total, 0x55c4, 0))
    name = b"Hailo tracker"
    hdlr = _full(b"hdlr", 0, 0, b"mhlr", b"vide", b"\0" * 12, bytes([len(name)]) + name)
    vmhd = _full(b"vmhd", 0, 1, b"\0" * 8)
    dhlr = _full(b"hdlr", 0, 0, b"dhlr", b"alis", b"\0" * 12, b"\0")
    dinf = _atom(b"dinf", _full(b"dref", 0, 0, struct.pack(">I", 1),
                                _full(b"alis", 0, 1)))
    comp = b"Photo - JPEG"
    desc = (struct.pack(">6xH HH 4s II HH II I H", 1, 0, 0, b"appl", 0, 512,
                        width, height, 72 << 16, 72 << 16, 0, 1)
            + bytes([len(comp)]) + comp.ljust(31, b"\0")
            + struct.pack(">hh", 24, -1))
    stsd = _full(b"stsd", 0, 0, struct.pack(">I", 1), _atom(b"jpeg", desc))
    runs = _run_length(durs)
    stts = _full(b"stts", 0, 0, struct.pack(">I", len(runs)),
                 b"".join(struct.pack(">II", c, v) for c, v in runs))
    stsc = _full(b"stsc", 0, 0, struct.pack(">IIII", 1, 1, 1, 1))
    stsz = _full(b"stsz", 0, 0, struct.pack(">II", 0, n),
                 struct.pack(f">{n}I", *sizes))
    co64 = _full(b"co64", 0, 0, struct.pack(">I", n),
                 struct.pack(f">{n}Q", *offsets))
    stbl = _atom(b"stbl", stsd, stts, stsc, stsz, co64)
    minf = _atom(b"minf", vmhd, dhlr, dinf, stbl)
    mdia = _atom(b"mdia", mdhd, hdlr, minf)
    trak = _atom(b"trak", tkhd, mdia)
    return _atom(b"moov", mvhd, trak)


def _jpeg_size(data):
    """(width, height) from a JPEG's SOF marker, or None."""
    i = 2
    n = len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        if marker == 0xD8 or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            i += 2
            continue
        seg = struct.unpack(">H", data[i + 2:i + 4])[0]
        i += 2 + seg
    return None


def finalize(part_path, idx_path, final_path, size=None):
    """Write the index for a .part file and rename it. Returns frame count.

    `size` is (w, h); read from the first frame when not given (crash case).
    """
    offsets, sizes, times = [], [], []
    try:
        with open(idx_path) as fh:
            for line in fh:
                bits = line.split()
                if len(bits) == 3:
                    offsets.append(int(bits[0]))
                    sizes.append(int(bits[1]))
                    times.append(float(bits[2]))
    except FileNotFoundError:
        pass
    with open(part_path, "r+b") as fh:
        end = fh.seek(0, os.SEEK_END)
        # Drop index entries whose bytes never reached the disk.
        while sizes and offsets[-1] + sizes[-1] > end:
            offsets.pop(); sizes.pop(); times.pop()
        if not sizes:
            fh.close()
            os.remove(part_path)
            if os.path.exists(idx_path):
                os.remove(idx_path)
            return 0
        if size is None:
            fh.seek(offsets[0])
            size = _jpeg_size(fh.read(min(sizes[0], 65536))) or (640, 480)
        data_end = offsets[-1] + sizes[-1]
        fh.truncate(data_end)
        # mdat header: 64-bit size at bytes 20..35 (after the 20-byte ftyp).
        fh.seek(len(_FTYP) + 8)
        fh.write(struct.pack(">Q", data_end - len(_FTYP)))
        fh.seek(data_end)
        fh.write(build_moov(size[0], size[1], offsets, sizes, times))
    os.replace(part_path, final_path)
    if os.path.exists(idx_path):
        os.remove(idx_path)
    return len(sizes)


class _Session:
    """One open file for one camera."""

    def __init__(self, directory, camera, size):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        base = f"{stamp}_cam{int(camera)}"
        n = 1
        while os.path.exists(os.path.join(directory, base + ".mov")):
            n += 1
            base = f"{stamp}_cam{int(camera)}_{n}"
        self.name = base + ".mov"
        self.final = os.path.join(directory, self.name)
        self.part = self.final + ".part"
        self.idx_path = self.final + ".idx"
        self.size = size
        self.camera = camera
        self.fh = open(self.part, "wb")
        self.fh.write(_FTYP)
        # 64-bit mdat header; the size is patched in by finalize().
        self.fh.write(struct.pack(">I4sQ", 1, b"mdat", 0))
        self.pos = self.fh.tell()
        self.idx = open(self.idx_path, "w")
        self.t0 = None
        self.frames = 0
        self.bytes = 0
        self.started = time.time()
        self.last_flush = time.monotonic()

    def write(self, jpeg, t):
        if self.t0 is None:
            self.t0 = t
        self.fh.write(jpeg)
        self.idx.write(f"{self.pos} {len(jpeg)} {(t - self.t0) * 1000.0:.1f}\n")
        self.pos += len(jpeg)
        self.frames += 1
        self.bytes += len(jpeg)
        now = time.monotonic()
        if now - self.last_flush > 1.0:     # so a crash loses at most ~1 s
            self.last_flush = now
            self.fh.flush()
            self.idx.flush()

    def close(self):
        self.fh.close()
        self.idx.close()
        return finalize(self.part, self.idx_path, self.final, self.size)


class Recorder:
    """Live on/off recording of every camera's annotated stream."""

    def __init__(self, directory, min_free_mb=300, queue_len=30, log=print):
        self.dir = directory
        self.min_free_mb = min_free_mb
        self.log = log
        self._q = queue.Queue(maxsize=queue_len)
        self._lock = threading.Lock()
        self._on = False
        self._sessions = {}             # camera -> _Session (writer thread only)
        self._done = []                 # names finished this run
        self.dropped = 0
        self.started = None
        self.stopped_why = None
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="recorder")
        self._thread.start()

    # -------- control (web thread) --------

    @property
    def on(self):
        return self._on

    def start(self):
        with self._lock:
            if self._on:
                return True
            os.makedirs(self.dir, exist_ok=True)
            if self._free_mb() < self.min_free_mb:
                self.stopped_why = f"less than {self.min_free_mb} MB free"
                return False
            self.dropped = 0
            self.started = time.time()
            self.stopped_why = None
            self._on = True
        self.log("[record] started")
        return True

    def stop(self, why=None):
        with self._lock:
            if not self._on:
                return
            self._on = False
            self.stopped_why = why
        self._q.put(("stop", None, None, None))
        self.log(f"[record] stopped{': ' + why if why else ''}")

    def close(self, timeout=5.0):
        """Shutdown: finish any open file before the process exits."""
        self.stop()
        self._q.put(("quit", None, None, None))
        self._thread.join(timeout)

    # -------- frames (draw threads) --------

    def frame(self, camera, jpeg, size):
        """Called with every annotated JPEG. Never blocks."""
        if not self._on:
            return
        try:
            self._q.put_nowait(("frame", camera, jpeg, (size, time.monotonic())))
        except queue.Full:
            self.dropped += 1

    # -------- writer thread --------

    def _loop(self):
        checked = 0.0
        while True:
            kind, camera, jpeg, extra = self._q.get()
            if kind == "quit":
                self._close_all()
                return
            if kind == "stop":
                self._close_all()
                continue
            if not self._on:
                continue
            size, t = extra
            try:
                s = self._sessions.get(camera)
                if s is not None and s.size != size:
                    # Resolution or rotation changed: start a new file rather
                    # than write frames the index says are the wrong size.
                    self._close(camera)
                    s = None
                if s is None:
                    s = self._sessions[camera] = _Session(self.dir, camera, size)
                    self.log(f"[record] writing {s.name}")
                s.write(jpeg, t)
            except OSError as e:
                self.log(f"[record] write failed: {e}")
                self._close_all()
                self.stop(f"write failed: {e}")
                continue
            now = time.monotonic()
            if now - checked > 5.0:
                checked = now
                if self._free_mb() < self.min_free_mb:
                    self.stop(f"less than {self.min_free_mb} MB free")

    def _close(self, camera):
        s = self._sessions.pop(camera, None)
        if s is None:
            return
        try:
            n = s.close()
            if n:
                self._done.append(s.name)
                self.log(f"[record] saved {s.name} ({n} frames, "
                         f"{s.bytes / 1e6:.1f} MB)")
        except OSError as e:
            self.log(f"[record] finish {s.name} failed: {e}")

    def _close_all(self):
        for cam in list(self._sessions):
            self._close(cam)

    # -------- status / files --------

    def _free_mb(self):
        try:
            return shutil.disk_usage(self.dir).free / 1e6
        except OSError:
            return float("inf")

    def status(self):
        sessions = list(self._sessions.values())
        return {
            "recording": self._on,
            "seconds": round(time.time() - self.started, 1) if self._on and self.started else 0,
            "files": [{"name": s.name, "camera": s.camera, "frames": s.frames,
                       "bytes": s.bytes} for s in sessions],
            "bytes": sum(s.bytes for s in sessions),
            "dropped": self.dropped,
            "stopped_why": self.stopped_why,
            "free_mb": round(self._free_mb()) if os.path.isdir(self.dir) else None,
        }

    def list(self):
        try:
            names = [f for f in os.listdir(self.dir) if f.endswith(".mov")]
        except OSError:
            return []
        out = []
        for f in names:
            p = os.path.join(self.dir, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"name": f, "bytes": st.st_size, "mtime": st.st_mtime})
        out.sort(key=lambda r: r["mtime"], reverse=True)
        return out

    def delete(self, name):
        if os.path.basename(name) != name or not name.endswith(".mov"):
            return False
        try:
            os.remove(os.path.join(self.dir, name))
            return True
        except OSError:
            return False

    def recover(self):
        """Finish any .part file a crash left behind. Call once at startup."""
        try:
            parts = [f for f in os.listdir(self.dir) if f.endswith(".mov.part")]
        except OSError:
            return []
        done = []
        for f in parts:
            part = os.path.join(self.dir, f)
            final = part[:-len(".part")]
            try:
                n = finalize(part, final + ".idx", final)
                if n:
                    done.append(os.path.basename(final))
                    self.log(f"[record] recovered {os.path.basename(final)} ({n} frames)")
            except (OSError, struct.error, ValueError) as e:
                self.log(f"[record] could not recover {f}: {e}")
        return done
