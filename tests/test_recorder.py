#!/usr/bin/env python3
"""recorder.py: timing, the QuickTime index, and recovery after a crash.

Uses ffprobe to read the files back when it is installed; the structural
checks run either way.
"""
import os
import sys
import time
import shutil
import struct
import tempfile
import subprocess

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import recorder  # noqa: E402

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail and not ok else ""))


def jpeg(i, w=320, h=240):
    img = np.zeros((h, w, 3), np.uint8)
    cv2.putText(img, str(i), (40, h // 2), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 255, 255), 3)
    return cv2.imencode(".jpg", img)[1].tobytes()


def atoms(data, start=0, end=None):
    end = len(data) if end is None else end
    out = {}
    i = start
    while i + 8 <= end:
        size, kind = struct.unpack(">I4s", data[i:i + 8])
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", data[i + 8:i + 16])[0]
            hdr = 16
        if size < hdr:
            break
        out[kind] = (i, i + hdr, i + size)
        i += size
    return out


def probe(path):
    if not shutil.which("ffprobe"):
        return None
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=codec_name,width,height,nb_read_frames,duration",
                        "-of", "default=nw=1", path], capture_output=True, text=True)
    return dict(l.split("=", 1) for l in r.stdout.split()) if r.returncode == 0 else {}


def main():
    d = tempfile.mkdtemp(prefix="rec-test-")
    logs = []
    r = recorder.Recorder(d, min_free_mb=0, log=logs.append)

    print("\nRecorder")
    r.frame(0, jpeg(0), (320, 240))
    check("frames are ignored while off", r.status()["bytes"] == 0 and not os.listdir(d))

    check("start", r.start())
    # 20 frames at ~30 fps, then 10 at ~10 fps: the file must keep real time.
    for i in range(30):
        r.frame(0, jpeg(i), (320, 240))
        time.sleep(0.033 if i < 20 else 0.1)
    st = r.status()
    check("status counts frames while recording",
          st["recording"] and st["files"] and st["files"][0]["frames"] == 30, str(st))
    r.stop()
    time.sleep(0.5)
    movs = [f for f in os.listdir(d) if f.endswith(".mov")]
    check("stop leaves exactly one .mov and nothing else",
          len(movs) == 1 and len(os.listdir(d)) == 1, str(os.listdir(d)))
    path = os.path.join(d, movs[0])
    data = open(path, "rb").read()
    top = atoms(data)
    check("file is ftyp + mdat + moov", list(top) == [b"ftyp", b"mdat", b"moov"], str(list(top)))
    mdat = top.get(b"mdat")
    check("mdat size covers every frame", mdat and mdat[2] == top[b"moov"][0])
    p = probe(path)
    if p is not None:
        check("ffprobe reads 30 mjpeg frames at 320x240",
              p.get("codec_name") == "mjpeg" and p.get("nb_read_frames") == "30"
              and p.get("width") == "320", str(p))
        dur = float(p.get("duration", 0))
        check("duration follows the real frame times (~1.7 s)", 1.4 < dur < 2.1, str(dur))

    print("\nResolution change")
    r.start()
    for i in range(5):
        r.frame(1, jpeg(i), (320, 240)); time.sleep(0.02)
    for i in range(5):
        r.frame(1, jpeg(i, 160, 120), (160, 120)); time.sleep(0.02)
    r.stop()
    time.sleep(0.5)
    cam1 = [f for f in os.listdir(d) if "_cam1" in f and f.endswith(".mov")]
    check("a size change starts a new file", len(cam1) == 2, str(cam1))

    print("\nCrash recovery")
    r.start()
    for i in range(15):
        r.frame(2, jpeg(i), (320, 240)); time.sleep(0.03)
    time.sleep(0.3)
    s = r._sessions[2]
    s.fh.flush(); s.idx.flush()
    # Pretend the process died: copy the half-written pair aside as cam7.
    part7 = s.part.replace("_cam2", "_cam7")
    shutil.copy(s.part, part7)
    shutil.copy(s.idx_path, s.idx_path.replace("_cam2", "_cam7"))
    with open(part7, "ab") as fh:
        fh.write(b"\xff\xd8 half a frame")      # a write cut off mid-frame
    r.close()
    r2 = recorder.Recorder(d, min_free_mb=0, log=logs.append)
    got = r2.recover()
    check("recover() finishes the orphaned .part", len(got) == 1 and "_cam7" in got[0], str(got))
    check("no .part or .idx left", not [f for f in os.listdir(d) if f.endswith((".part", ".idx"))])
    p = probe(os.path.join(d, got[0])) if got else None
    if p is not None:
        check("recovered file plays: 15 frames", p.get("nb_read_frames") == "15", str(p))

    print("\nFiles")
    lst = r2.list()
    check("list() is newest first", [f["mtime"] for f in lst] == sorted((f["mtime"] for f in lst), reverse=True))
    check("delete refuses paths", not r2.delete("../x.mov") and not r2.delete("a.txt"))
    check("delete removes a recording", r2.delete(lst[0]["name"]) and len(r2.list()) == len(lst) - 1)
    r2.close()

    shutil.rmtree(d, ignore_errors=True)
    print(f"\n  {len(PASS)} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
