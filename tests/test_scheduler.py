#!/usr/bin/env python3
"""NPU scheduler policy: the scan/focus split and stride picking.

Run from the project root:  python3 tests/test_scheduler.py
"""

import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scheduler import NpuScheduler      # noqa: E402
from follow import FollowConfig         # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def run(s, n, ready=(0, 1), detecting=(0, 1)):
    return Counter(s.pick(list(ready), list(detecting)) for _ in range(n))


def main():
    rank = FollowConfig().rank          # cat, dog, animal
    quiet = lambda *_: None             # noqa: E731

    print("Scan")
    s = NpuScheduler(0.8, rank=rank, log=quiet)
    s.update_focus({0: [], 1: []})
    c = run(s, 100)
    check("no hits: two cameras split 50/50", c[0] == 50 and c[1] == 50, str(dict(c)))
    s3 = NpuScheduler(0.8, rank=rank, log=quiet)
    c = run(s3, 99, ready=(0, 1, 2), detecting=(0, 1, 2))
    check("no hits: three cameras split evenly", set(c.values()) == {33}, str(dict(c)))
    c = run(s, 10, ready=(0,), detecting=(0, 1))
    check("only one camera ready: it gets the NPU (never idle)", c[0] == 10, str(dict(c)))
    c = run(s, 100)
    check("a camera that sat out gets no burst afterwards", abs(c[0] - c[1]) <= 2, str(dict(c)))
    c = run(s, 20, detecting=(0,))
    check("a camera with detection off is never picked", c[1] == 0, str(dict(c)))

    print("\nFocus")
    s = NpuScheduler(0.8, rank=rank, log=quiet)
    moved = s.update_focus({0: [], 1: [("cat", 7, 5000.0)]})
    check("a hit moves focus to its camera", moved and s.focus == 1, str(s.focus))
    c = run(s, 100)
    check("focus camera gets 80%", c[1] == 80 and c[0] == 20, str(dict(c)))
    check("status reports focus mode",
          s.status([0, 1])["mode"] == "focus" and s.status([0, 1])["target"]["class"] == "cat")

    s.update_focus({0: [("dog", 3, 90000.0)], 1: [("cat", 7, 5000.0)]})
    check("higher-ranked class keeps focus over a bigger lower-ranked one", s.focus == 1)
    s.update_focus({0: [("cat", 3, 90000.0)], 1: [("cat", 7, 5000.0)]})
    check("equal rank: the camera already in focus keeps it", s.focus == 1)
    s.update_focus({0: [("cat", 3, 90000.0)], 1: [("dog", 7, 5000.0)]})
    check("a higher-ranked class on the other camera takes focus", s.focus == 0)
    s.update_focus({0: [("person", 3, 90000.0)], 1: []})
    check("a class outside the ranked list is not a hit", s.focus is None)
    c = run(s, 100)
    check("back to 50/50 when the hits are gone", c[0] == 50 and c[1] == 50, str(dict(c)))

    s = NpuScheduler(0.8, rank=FollowConfig(classes=()).rank, log=quiet)
    s.update_focus({0: [("person", 1, 100.0)], 1: []})
    check("empty class list: any confirmed track is a hit", s.focus == 0)

    s = NpuScheduler(0.8, rank=rank, log=quiet)
    s.update_focus({0: [("cat", 1, 100.0)]})
    c = run(s, 50, ready=(1,))
    check("focus camera with no frame waiting does not stall the other", c[1] == 50, str(dict(c)))

    s = NpuScheduler(1.0, rank=rank, log=quiet)
    s.update_focus({0: [("cat", 1, 100.0)], 1: []})
    c = run(s, 20)
    check("focus_share 1.0 gives the focus camera everything it can take", c[0] == 20, str(dict(c)))
    c = run(s, 5, ready=(1,))
    check("...but the NPU still serves the other camera when idle", c[1] == 5, str(dict(c)))

    print(f"\n  {len(PASS)} passed, {len(FAIL)} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
