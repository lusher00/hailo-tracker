"""Target following: turn confirmed tracks into a drive command for the Bone.

The Pi only proposes. Commands go to robot-linkd's local socket, which sends
them to the Bone as DRIVE_COMMAND. balance_bot keeps balancing regardless,
applies them only while its Pi-drive gate is open and the SBUS stick is
centred, and treats an expired command as a centred stick. So you can drive
up to something by hand, let go of the stick, and the Pi carries on; and this
module can stop, crash or restart at any time without leaving the robot moving.

Conventions (shared with robot-link and balance_bot):
    x  steer, -1..1, positive turns right
    y  drive, -1..1, positive is forward

Target choice follows a ranked class list (default: cat, then dog, then any
other animal). A higher-ranked class takes over from a lower one the moment it
appears; within the same rank the locked track is kept while it lasts, and a
new one is the largest (nearest) box. Following is off until enabled.

Bone awareness: robot-linkd is asked for its status once a second. While it
has no live session to the Bone, no drive commands are published at all.
"""

import json
import math
import os
import socket
import threading
import time
from dataclasses import asdict, dataclass, fields

# "animal" in the class list matches any of these (the COCO animal classes).
CLASS_GROUPS = {
    "animal": frozenset({"bird", "cat", "dog", "horse", "sheep", "cow",
                         "elephant", "bear", "zebra", "giraffe"}),
}

# Everything except "enabled" survives a restart: the robot never starts
# following on its own after a reboot.
PERSISTED = ("classes", "camera", "target_size", "steer_gain", "drive_gain",
             "max_steer", "max_drive", "deadband", "ttl_ms", "lost_s")


@dataclass
class FollowConfig:
    enabled: bool = False
    classes: tuple = ("cat", "dog", "animal")   # ranked; empty = any class
    camera: int = 0
    target_size: float = 0.10     # box area / frame area to hold station at
    steer_gain: float = 1.0
    drive_gain: float = 1.0
    max_steer: float = 0.5
    max_drive: float = 0.3
    deadband: float = 0.05
    rate_hz: float = 10.0
    ttl_ms: int = 300
    lost_s: float = 0.5           # no fresh detections for this long = no target
    socket_path: str = "/run/robot-link/pi.sock"
    state_file: str = ""          # where UI changes are saved ("" = don't)

    @classmethod
    def from_env(cls, env, default_state_file=""):
        c = cls()
        c.enabled = env("FOLLOW_ENABLED", c.enabled, bool)
        raw = env("FOLLOW_CLASSES", None)
        if raw is not None:
            c.classes = _classes(raw)
        c.camera = env("FOLLOW_CAMERA", c.camera, int)
        c.target_size = env("FOLLOW_TARGET_SIZE", c.target_size, float)
        c.steer_gain = env("FOLLOW_STEER_GAIN", c.steer_gain, float)
        c.drive_gain = env("FOLLOW_DRIVE_GAIN", c.drive_gain, float)
        c.max_steer = env("FOLLOW_MAX_STEER", c.max_steer, float)
        c.max_drive = env("FOLLOW_MAX_DRIVE", c.max_drive, float)
        c.deadband = env("FOLLOW_DEADBAND", c.deadband, float)
        c.rate_hz = env("FOLLOW_RATE_HZ", c.rate_hz, float)
        c.ttl_ms = env("FOLLOW_TTL_MS", c.ttl_ms, int)
        c.lost_s = env("FOLLOW_LOST_S", c.lost_s, float)
        c.socket_path = env("ROBOT_LINK_SOCKET", c.socket_path)
        c.state_file = env("FOLLOW_STATE_FILE", default_state_file)
        c.load_saved()
        c.validate()
        return c

    def load_saved(self):
        """Settings last saved from the UI win over the env file's."""
        if not self.state_file or not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file) as fh:
                saved = json.load(fh)
        except (OSError, ValueError):
            return
        for key in PERSISTED:
            if key in saved:
                setattr(self, key, _classes(saved[key]) if key == "classes" else saved[key])

    def save(self):
        if not self.state_file:
            return
        data = {k: (list(v) if k == "classes" else v)
                for k, v in asdict(self).items() if k in PERSISTED}
        tmp = self.state_file + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, self.state_file)

    def validate(self):
        self.camera = int(self.camera)
        self.target_size = min(max(float(self.target_size), 0.001), 1.0)
        self.max_steer = min(max(float(self.max_steer), 0.0), 1.0)
        self.max_drive = min(max(float(self.max_drive), 0.0), 1.0)
        self.deadband = min(max(float(self.deadband), 0.0), 0.5)
        self.rate_hz = min(max(float(self.rate_hz), 1.0), 50.0)
        self.ttl_ms = min(max(int(self.ttl_ms), 50), 1000)
        self.lost_s = min(max(float(self.lost_s), 0.1), 5.0)
        self.steer_gain = float(self.steer_gain)
        self.drive_gain = float(self.drive_gain)

    def rank(self, class_name):
        """Position of a class in the ranked list (0 = best), None = not followed."""
        if not self.classes:
            return 0
        name = class_name.lower()
        for i, entry in enumerate(self.classes):
            if name == entry or name in CLASS_GROUPS.get(entry, ()):
                return i
        return None

    def public(self):
        d = asdict(self)
        d["classes"] = list(self.classes)
        return d


def _classes(value):
    if isinstance(value, str):
        value = value.split(",")
    return tuple(c.strip().lower() for c in value if str(c).strip())


def _clamp(v, lim):
    return max(-lim, min(lim, v))


def _deadband(v, band):
    return 0.0 if abs(v) < band else v


def _area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def compute_command(box, frame_w, frame_h, cfg):
    """Normalised (x, y) for one target box (pixels, x1 y1 x2 y2)."""
    x1, y1, x2, y2 = box
    # Horizontal offset of the box centre: -1 at the left edge, +1 at the right.
    err_x = ((x1 + x2) / 2.0) / frame_w * 2.0 - 1.0
    # Apparent size falls off as 1/distance, so compare linear size (sqrt of
    # area): 0 at the target size, +1 when tiny/far, negative when too close.
    area = max(0.0, _area(box)) / float(frame_w * frame_h)
    err_d = 1.0 - math.sqrt(area / cfg.target_size)
    steer = _clamp(cfg.steer_gain * _deadband(err_x, cfg.deadband), cfg.max_steer)
    drive = _clamp(cfg.drive_gain * _deadband(err_d, cfg.deadband), cfg.max_drive)
    # Turn toward it before driving at it: full drive when centred, none at the edge.
    drive *= max(0.0, 1.0 - abs(err_x))
    return round(steer, 4), round(drive, 4), err_x, area


class LinkClient:
    """Talks to robot-linkd's local socket.

    Drive commands go over one kept-open connection and are never answered,
    so a slow or partial write drops the connection (keeping line framing
    intact) and reconnects are limited to one attempt a second. Status queries
    use their own short-lived connection so a reply never has to be fished out
    from between drive commands.
    """

    def __init__(self, path, timeout_s=0.05, retry_s=1.0):
        self.path = path
        self.timeout_s = timeout_s
        self.retry_s = retry_s
        self.sock = None
        self.next_try = 0.0

    @property
    def connected(self):
        return self.sock is not None

    def send(self, obj):
        if self.sock is None:
            now = time.monotonic()
            if now < self.next_try:
                return False
            self.next_try = now + self.retry_s
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(self.timeout_s)
            try:
                s.connect(self.path)
            except OSError:
                s.close()
                return False
            self.sock = s
        try:
            self.sock.sendall(json.dumps(obj, separators=(",", ":")).encode() + b"\n")
            return True
        except OSError:
            self.close()
            return False

    def query_status(self, timeout_s=0.3):
        """robot-linkd's status dict, or None if it is not there."""
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout_s)
        try:
            s.connect(self.path)
            s.sendall(b'{"op":"status"}\n')
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
            return json.loads(buf.split(b"\n", 1)[0])
        except (OSError, ValueError):
            return None
        finally:
            s.close()

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            finally:
                self.sock = None


class Follower:
    def __init__(self, cfg, client=None, clock=time.monotonic, log=print,
                 link_poll_s=1.0):
        self.cfg = cfg
        self.client = client or LinkClient(cfg.socket_path)
        self.clock = clock
        self.log = log
        self.link_poll_s = link_poll_s
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.locked_id = None
        self.target = None          # dict describing the current target
        self.command = (0.0, 0.0)
        self.updated_at = None      # clock() of the last detection update
        self.sent = 0
        self.dropped = 0
        self.link = None            # last robot-linkd status, None = no answer
        self.link_polled_at = None
        self.sending = False        # were commands going out at the last tick?
        self._was_enabled = False

    # -- called from the camera render loop, once per processed frame --------
    def update(self, camera, tracks, frame_w, frame_h):
        cfg = self.cfg
        if camera != cfg.camera or not cfg.enabled:
            return
        ranked = [(cfg.rank(t.class_name), t) for t in tracks if t.confirmed]
        ranked = [(r, t) for r, t in ranked if r is not None]
        with self._lock:
            chosen = None
            if ranked:
                best = min(r for r, _ in ranked)
                locked = next(((r, t) for r, t in ranked if t.id == self.locked_id), None)
                if locked and locked[0] <= best:
                    chosen = locked[1]
                else:
                    # Nothing locked, lock lost, or a higher-ranked class
                    # appeared: take the largest (nearest) of the best rank.
                    chosen = max((t for r, t in ranked if r == best), key=lambda t: _area(t.box))
            if chosen is not None and chosen.id != self.locked_id:
                self.log(f"[follow] locked on {chosen.class_name} #{chosen.id}")
                self.locked_id = chosen.id
            if chosen is None:
                self.target = None
                self.command = (0.0, 0.0)
            else:
                x, y, err_x, area = compute_command(chosen.box, frame_w, frame_h, cfg)
                self.target = {"id": chosen.id, "class": chosen.class_name,
                               "offset": round(err_x, 3), "size": round(area, 4)}
                self.command = (x, y)
            self.updated_at = self.clock()

    # -- Bone awareness --------------------------------------------------------
    @property
    def bone_up(self):
        return bool(self.link and self.link.get("connected"))

    def poll_link(self, force=False):
        now = self.clock()
        if not force and self.link_polled_at is not None and now - self.link_polled_at < self.link_poll_s:
            return
        self.link_polled_at = now
        status = self.client.query_status()
        with self._lock:
            was = self.bone_up
            self.link = status
            if self.bone_up != was:
                self.log("[follow] Bone link " + ("up" if self.bone_up else "DOWN - not driving"))

    # -- what to send right now ------------------------------------------------
    def current(self):
        """(x, y) to send now, or None to send nothing."""
        with self._lock:
            if not self.cfg.enabled:
                if self._was_enabled:
                    self._was_enabled = False
                    return (0.0, 0.0)       # one explicit stop when switched off
                return None
            self._was_enabled = True
            fresh = self.updated_at is not None and self.clock() - self.updated_at <= self.cfg.lost_s
            if not fresh:
                self.target = None
                self.locked_id = None
                return (0.0, 0.0)           # camera stalled or detection off: hold
            return self.command

    def tick(self):
        self.poll_link()
        cmd = self.current()
        if cmd is None or not self.bone_up:
            # No Bone session: publish nothing. The Bone is not listening, and a
            # queue of stale commands must not be waiting when it comes back.
            self.sending = False
            return
        ok = self.client.send({"op": "drive", "x": cmd[0], "y": cmd[1], "ttl_ms": self.cfg.ttl_ms})
        with self._lock:
            self.sending = ok and self.cfg.enabled
            if ok:
                self.sent += 1
            else:
                self.dropped += 1

    def _run(self):
        while not self._stop.wait(1.0 / self.cfg.rate_hz):
            try:
                self.tick()
            except Exception as e:      # never let the sender thread die
                self.log(f"[follow] {e}")

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="follow", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1)
        if self.cfg.enabled and self.bone_up:
            self.client.send({"op": "drive", "x": 0.0, "y": 0.0, "ttl_ms": self.cfg.ttl_ms})
        self.client.close()

    # -- web API and overlay ---------------------------------------------------
    def apply(self, data):
        """Update config from a dict (POST /api/follow). Returns changed keys."""
        changed = []
        with self._lock:
            names = {f.name for f in fields(FollowConfig)} - {"socket_path", "state_file", "rate_hz"}
            for key, value in (data or {}).items():
                if key not in names:
                    continue
                if key == "classes":
                    value = _classes(value)
                elif key == "enabled":
                    value = value in (True, 1, "1", "true", "on", "yes")
                if getattr(self.cfg, key) != value:
                    setattr(self.cfg, key, value)
                    changed.append(key)
            self.cfg.validate()
            if {"classes", "camera", "enabled"} & set(changed):
                self.locked_id = None
            if set(changed) & set(PERSISTED):
                try:
                    self.cfg.save()
                except OSError as e:
                    self.log(f"[follow] could not save settings: {e}")
        return changed

    def overlay(self):
        """What the video overlay needs, as one consistent snapshot."""
        with self._lock:
            return {"enabled": self.cfg.enabled, "camera": self.cfg.camera,
                    "locked_id": self.locked_id if self.target else None,
                    "command": self.command if self.target else (0.0, 0.0),
                    "bone_up": self.bone_up, "sending": self.sending}

    def status(self):
        with self._lock:
            age = None if self.updated_at is None else round(self.clock() - self.updated_at, 3)
            link = self.link or {}
            bone = {"link_up": self.bone_up,
                    "robot_linkd": self.link is not None,
                    "voltage": link.get("voltage"),
                    # Filled in once balance_bot reports whether it is applying
                    # Pi commands (armed, gate open, stick centred).
                    "control": link.get("bone_control")}
            return {"enabled": self.cfg.enabled, "sending": self.sending, "bone": bone,
                    "target": self.target,
                    "command": {"x": self.command[0], "y": self.command[1]},
                    "detection_age_s": age, "sent": self.sent, "dropped": self.dropped,
                    "config": self.cfg.public()}
