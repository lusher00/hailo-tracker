"""NPU scheduling across cameras: which camera gets the next inference.

There is one NPU and one or more detecting cameras. A single NPU thread asks
pick() which camera to run next, out of the cameras that have a new frame
waiting. The split is set by shares:

    scan    no hits anywhere: every detecting camera gets an equal share
            (50/50 with two).
    focus   a camera holds the highest-priority confirmed track: that camera
            gets focus_share (default 0.8) and the others split the rest, so
            they are still scanned.

Priority is the Follow class ranking (follow.FollowConfig.rank): a lower rank
wins, a class that is not in the ranked list is not a hit, and an empty list
makes every class a hit. Between hits of equal rank the camera already in
focus keeps it, then the larger box wins. Focus stays for as long as the track
lives in the tracker, which includes the frames it coasts through after the
last detection (TRACK_MAX_MISSES), so one missed detection does not bounce
the split back to scanning.

Picking is stride scheduling: each camera carries a pass value that advances
by 1/share every time it is served, and the lowest pass among the ready
cameras goes next. It is work-conserving: when the favoured camera has no new
frame yet, the NPU serves another camera rather than idling. A camera that was
not ready has its pass brought up to the current virtual time when it comes
back, so it cannot claim a burst of back-to-back inferences for the time it
sat out.
"""

import threading
from collections import defaultdict

SCAN = "scan"
FOCUS = "focus"


class NpuScheduler:
    def __init__(self, focus_share=0.8, rank=None, log=print):
        self.focus_share = min(max(float(focus_share), 0.0), 1.0)
        # class_name -> rank (0 = best) or None for "not a hit".
        self.rank = rank or (lambda name: 0)
        self.log = log
        self._lock = threading.Lock()
        self.focus = None           # camera index in focus, None = scanning
        self.target = None          # {"camera", "class", "id", "rank"}
        self._pass = {}
        self._vtime = 0.0
        self.served = defaultdict(int)

    # -- policy ----------------------------------------------------------------
    def shares(self, detecting):
        """{camera: fraction of NPU time} for the detecting cameras."""
        detecting = sorted(detecting)
        if not detecting:
            return {}
        if self.focus in detecting and len(detecting) > 1:
            rest = (1.0 - self.focus_share) / (len(detecting) - 1)
            return {c: (self.focus_share if c == self.focus else rest) for c in detecting}
        return {c: 1.0 / len(detecting) for c in detecting}

    def update_focus(self, hits):
        """hits: {camera: [(class_name, track_id, box_area), ...]} of confirmed
        tracks on each detecting camera. Returns True if the focus moved."""
        with self._lock:
            best = None
            for cam, tracks in hits.items():
                for name, tid, area in tracks:
                    r = self.rank(name)
                    if r is None:
                        continue
                    key = (r, 0 if cam == self.focus else 1, -area)
                    if best is None or key < best[0]:
                        best = (key, cam, name, tid, r)

            new_focus = best[1] if best else None
            self.target = (None if best is None else
                           {"camera": best[1], "class": best[2], "id": best[3], "rank": best[4]})
            if new_focus == self.focus:
                return False
            self.focus = new_focus
            # New split: start every camera level at the current virtual time.
            self._pass = {}
            if best is None:
                self.log("[npu] no hits -- scanning all detecting cameras evenly")
            else:
                self.log(f"[npu] focus cam{best[1]} ({best[2]} #{best[3]}) -- "
                         f"{self.focus_share:.0%} of detections")
            return True

    def pick(self, ready, detecting):
        """Camera index to run next out of `ready`, or None."""
        with self._lock:
            shares = self.shares(detecting)
            cands = [c for c in ready if shares.get(c, 0) > 0]
            if not cands:
                # focus_share of 1.0 leaves the others nothing; a camera with
                # no share still gets served if nothing else wants the NPU.
                cands = [c for c in ready if c in shares]
                if not cands:
                    return None
                c = cands[0]
                self.served[c] += 1
                return c
            for c in cands:
                self._pass[c] = max(self._pass.get(c, self._vtime), self._vtime)
            c = min(cands, key=lambda c: (self._pass[c], 0 if c == self.focus else 1, c))
            self._vtime = self._pass[c]
            self._pass[c] += 1.0 / shares[c]
            self.served[c] += 1
            return c

    # -- reporting -------------------------------------------------------------
    def status(self, detecting=()):
        with self._lock:
            return {"mode": FOCUS if self.focus is not None else SCAN,
                    "focus_camera": self.focus,
                    "target": dict(self.target) if self.target else None,
                    "focus_share": self.focus_share,
                    "shares": {str(c): round(s, 3) for c, s in self.shares(detecting).items()},
                    "served": {str(c): n for c, n in sorted(self.served.items())}}
