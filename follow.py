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
from collections import deque
from dataclasses import asdict, dataclass, fields

# "animal" in the class list matches any of these (the COCO animal classes).
CLASS_GROUPS = {
    "animal": frozenset({"bird", "cat", "dog", "horse", "sheep", "cow",
                         "elephant", "bear", "zebra", "giraffe"}),
}

# Everything, "enabled" included, survives a restart. The Bone still gates
# Pi drive on its own side (armed, Pi-drive gate open, stick centred), so a
# restart with following enabled does not move the robot by itself.
PERSISTED = ("enabled", "classes", "camera", "target_size", "steer_gain", "drive_gain",
             "max_steer", "max_drive", "deadband", "ttl_ms", "lost_s", "lock_hold_s",
             "announce", "announce_volume", "rear_cameras", "invert_steer")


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
    lock_hold_s: float = 1.5      # keep the locked target this long before a same-rank switch
    announce: bool = True         # say the class name on the Pi speaker when a new target is locked
    announce_volume: int = 100    # percent, 0..100, applied by robot-linkd per clip
    # Cameras that look backward. A target seen by one of these is behind the
    # robot, so drive is negated: "toward it" is reverse. Steer is NOT: the
    # robot yawing right pans every camera's picture the same way, whichever
    # way the camera faces, so centring the target in a rear camera needs the
    # same turn sign as in a front one.
    rear_cameras: tuple = ()
    # The Bone's turn sign, independent of any camera: on the balance bot a
    # positive turn command yaws the robot the opposite way to "target right
    # of frame", while the drive sign already agrees. Applied after
    # rear_cameras.
    invert_steer: bool = False
    sound_dir: str = "/usr/local/share/robot-link/sounds"   # <class>.wav here is played instead of TTS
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
        c.lock_hold_s = env("FOLLOW_LOCK_HOLD_S", c.lock_hold_s, float)
        c.announce = env("FOLLOW_ANNOUNCE", c.announce, bool)
        c.announce_volume = env("FOLLOW_ANNOUNCE_VOLUME", c.announce_volume, int)
        raw = env("FOLLOW_REAR_CAMERAS", None)
        if raw is not None:
            c.rear_cameras = _cameras(raw)
        c.invert_steer = env("FOLLOW_INVERT_STEER", c.invert_steer, bool)
        c.sound_dir = env("FOLLOW_SOUND_DIR", c.sound_dir)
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
                v = saved[key]
                if key == "classes":
                    v = _classes(v)
                elif key == "rear_cameras":
                    v = _cameras(v)
                setattr(self, key, v)

    def save(self):
        if not self.state_file:
            return
        data = {k: (list(v) if k in ("classes", "rear_cameras") else v)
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
        self.lock_hold_s = min(max(float(self.lock_hold_s), 0.0), 10.0)
        self.announce = bool(self.announce)
        self.invert_steer = bool(self.invert_steer)
        self.announce_volume = min(max(int(round(float(self.announce_volume))), 0), 100)
        self.rear_cameras = _cameras(self.rear_cameras)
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
        d["rear_cameras"] = list(self.rear_cameras)
        return d


def _classes(value):
    if isinstance(value, str):
        value = value.split(",")
    return tuple(c.strip().lower() for c in value if str(c).strip())


def _cameras(value):
    """Camera indices from "1" / "0, 1" / [1] / (1,); blanks and junk dropped."""
    if value is None:
        return ()
    if isinstance(value, str):
        value = value.split(",")
    out = []
    for v in value:
        try:
            out.append(int(str(v).strip()))
        except ValueError:
            continue
    return tuple(sorted(set(out)))


def _clamp(v, lim):
    return max(-lim, min(lim, v))


def _deadband(v, band):
    return 0.0 if abs(v) < band else v


def _center_x(box, frame_w):
    """Box centre as a fraction of frame width, 0..1."""
    return ((box[0] + box[2]) / 2.0) / float(frame_w)


def _area_of(t):
    return _area(t.box)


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
        # Drive commands, keepalives and announcements come from different
        # threads; interleaved writes would corrupt the line framing.
        self._lock = threading.Lock()

    @property
    def connected(self):
        return self.sock is not None

    def send(self, obj):
        with self._lock:
            return self._send(obj)

    def _send(self, obj):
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
                 link_poll_s=1.0, push=False):
        self.cfg = cfg
        # push: send the new command the moment a detection produces it,
        # instead of waiting up to 1/rate_hz for the next tick. The tick then
        # only re-sends (keepalive) when nothing has gone out for 1/rate_hz.
        self.push = push
        self._send_lock = threading.Lock()
        self.last_sent_at = None    # clock() of the last drive command sent
        # Capture -> command-sent latency, seconds, for the commands pushed
        # straight from a detection.
        self.latency = deque(maxlen=90)
        self.client = client or LinkClient(cfg.socket_path)
        self.clock = clock
        self.log = log
        self.link_poll_s = link_poll_s
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.locked_id = None
        self.locked_rank = None     # class rank of the locked track
        self.locked_at = None       # clock() when the lock was last switched
        self.last_cx = None         # frame-normalised x of the target's box centre, last seen
        self.last_seen = None       # clock() of that sighting
        self.target = None          # dict describing the current target
        self.command = (0.0, 0.0)
        self.updated_at = None      # clock() of the last detection update
        self.sent = 0
        self.dropped = 0
        self.link = None            # last robot-linkd status, None = no answer
        self.link_polled_at = None
        self.sending = False        # were commands going out at the last tick?
        # Why there is (or is not) a target: what the last update saw, per camera.
        self.seen = {}              # camera -> {"at", "tracks", "confirmed", "matching", "classes"}
        self._was_enabled = False

    # -- called from the camera render loop, once per processed frame --------
    def update(self, camera, tracks, frame_w, frame_h, captured_at=None):
        """captured_at: time.monotonic() when the frame these tracks came from
        was read off the camera, for the latency figure. None = unknown."""
        self._update(camera, tracks, frame_w, frame_h)
        if self.push and camera == self.cfg.camera and self.cfg.enabled:
            if self._send_current() and captured_at is not None:
                with self._lock:
                    self.latency.append(time.monotonic() - captured_at)

    def _update(self, camera, tracks, frame_w, frame_h):
        cfg = self.cfg
        confirmed = [t for t in tracks if t.confirmed]
        ranked = [(cfg.rank(t.class_name), t) for t in confirmed]
        ranked = [(r, t) for r, t in ranked if r is not None]
        with self._lock:
            self.seen[camera] = {"at": self.clock(), "tracks": len(tracks),
                                 "confirmed": len(confirmed), "matching": len(ranked),
                                 "classes": sorted({t.class_name for t in confirmed})}
        if camera != cfg.camera or not cfg.enabled:
            return
        with self._lock:
            now = self.clock()
            chosen = None
            if ranked:
                best = min(r for r, _ in ranked)
                locked = next(((r, t) for r, t in ranked if t.id == self.locked_id), None)
                if locked and locked[0] <= best:
                    chosen = locked[1]
                else:
                    # Nothing locked, lock lost, or a higher-ranked class
                    # appeared. With two cats in frame the tracker renumbers
                    # them whenever they cross or one is missed for a frame,
                    # and "take the largest" then flipped between them several
                    # times a second (bbot_ring_1791763034633, 2026-10-11),
                    # each flip a full-scale heading reversal. Continuity
                    # first: the same-rank track nearest to where the target
                    # was last seen is the same animal; the largest box is
                    # only the choice when there is no recent sighting.
                    # And a same-rank switch away from a live target is
                    # held off for lock_hold_s; a better rank (cat over dog)
                    # still takes over at once.
                    cands = [t for r, t in ranked if r == best]
                    recent = (self.last_cx is not None and self.last_seen is not None
                              and now - self.last_seen <= cfg.lost_s)
                    if recent:
                        chosen = min(cands, key=lambda t: abs(_center_x(t.box, frame_w) - self.last_cx))
                    else:
                        chosen = max(cands, key=_area_of)
                    if (locked is not None and self.locked_rank is not None and best >= self.locked_rank
                            and self.locked_at is not None and now - self.locked_at < cfg.lock_hold_s):
                        chosen = locked[1]     # same rank, too soon: keep what we have
            if chosen is not None and chosen.id != self.locked_id:
                self.log(f"[follow] locked on {chosen.class_name} #{chosen.id}")
                self.locked_id = chosen.id
                self.locked_rank = cfg.rank(chosen.class_name)
                self.locked_at = now
                if cfg.announce:
                    # robot-linkd's local socket plays on the Pi's own speaker.
                    # A recorded clip <class>.wav in its sound dir is preferred
                    # (tools/make_words.sh in robot-link makes them); TTS only
                    # when there is none. The reply line is left unread on
                    # purpose, same as drive commands; a down link drops it.
                    clip = chosen.class_name.lower() + ".wav"
                    vol = cfg.announce_volume
                    if os.path.isfile(os.path.join(cfg.sound_dir, clip)):
                        self.client.send({"op": "sound", "name": clip, "volume": vol})
                    else:
                        self.client.send({"op": "speak", "text": chosen.class_name, "volume": vol})
            if chosen is None:
                self.target = None
                self.command = (0.0, 0.0)
            else:
                x, y, err_x, area = compute_command(chosen.box, frame_w, frame_h, cfg)
                if cfg.camera in cfg.rear_cameras:
                    y = -y
                if cfg.invert_steer:
                    x = -x
                self.target = {"id": chosen.id, "class": chosen.class_name,
                               "offset": round(err_x, 3), "size": round(area, 4)}
                self.command = (x, y)
                self.last_cx = _center_x(chosen.box, frame_w)
                self.last_seen = now
            self.updated_at = now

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

    def _send_current(self):
        """Send what current() says, now. True if a drive command went out."""
        with self._send_lock:
            cmd = self.current()
            if cmd is None or not self.bone_up:
                # No Bone session: publish nothing. The Bone is not listening, and a
                # queue of stale commands must not be waiting when it comes back.
                self.sending = False
                return False
            ok = self.client.send({"op": "drive", "x": cmd[0], "y": cmd[1], "ttl_ms": self.cfg.ttl_ms})
            with self._lock:
                self.sending = ok and self.cfg.enabled
                if ok:
                    self.sent += 1
                    self.last_sent_at = self.clock()
                else:
                    self.dropped += 1
            return ok

    def tick(self, poll=True):
        if poll:
            self.poll_link()
        if self.push and self.cfg.enabled and self.last_sent_at is not None and \
                self.clock() - self.last_sent_at < 0.9 / self.cfg.rate_hz:
            return      # a pushed command went out recently; this is only a keepalive
        self._send_current()

    def _run(self):
        while not self._stop.wait(1.0 / self.cfg.rate_hz):
            try:
                self.tick(poll=False)
            except Exception as e:      # never let the sender thread die
                self.log(f"[follow] {e}")

    def _run_link(self):
        # The status query can take up to its 0.3 s timeout. On the sender
        # thread that held every drive command behind it once a second.
        while not self._stop.wait(0.1):
            try:
                self.poll_link()
            except Exception as e:
                self.log(f"[follow] {e}")

    def start(self):
        if self._thread is None:
            self.poll_link(force=True)
            self._thread = threading.Thread(target=self._run, name="follow", daemon=True)
            self._thread.start()
            threading.Thread(target=self._run_link, name="follow-link", daemon=True).start()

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
                elif key == "rear_cameras":
                    value = _cameras(value)
                elif key in ("enabled", "announce", "invert_steer"):
                    value = value in (True, 1, "1", "true", "on", "yes")
                if getattr(self.cfg, key) != value:
                    setattr(self.cfg, key, value)
                    changed.append(key)
            self.cfg.validate()
            if {"classes", "camera", "enabled"} & set(changed):
                self.locked_id = None
                self.locked_rank = None
                self.locked_at = None
                self.last_cx = None
                self.last_seen = None
            if set(changed) & set(PERSISTED):
                try:
                    self.cfg.save()
                except OSError as e:
                    self.log(f"[follow] could not save settings: {e}")
        return changed

    def overlay(self):
        """What the video overlay needs, as one consistent snapshot."""
        with self._lock:
            cmd = self.command if self.target else (0.0, 0.0)
            # The same command in the picture's terms: arrow toward the
            # target, bar up = closer. invert_steer and rear_cameras only
            # convert it to the Bone's signs, so undo them for drawing.
            vx = -cmd[0] if self.cfg.invert_steer else cmd[0]
            vy = -cmd[1] if self.cfg.camera in self.cfg.rear_cameras else cmd[1]
            return {"enabled": self.cfg.enabled, "camera": self.cfg.camera,
                    "locked_id": self.locked_id if self.target else None,
                    "command": cmd, "view": (vx, vy),
                    "bone_up": self.bone_up, "sending": self.sending}

    def _why(self):
        """One line on why there is no target (caller holds the lock)."""
        if self.target:
            return None
        cam = self.cfg.camera
        seen = self.seen.get(cam)
        now = self.clock()
        if seen is None or now - seen["at"] > 1.0:
            elsewhere = [c for c, s in self.seen.items() if c != cam and now - s["at"] <= 1.0 and s["matching"]]
            hint = f"; cam{elsewhere[0]} sees one -- switch Follow camera?" if elsewhere else ""
            return f"no detections from cam{cam} (is detect on for it?){hint}"
        if not seen["tracks"]:
            return f"cam{cam}: nothing detected"
        if not seen["confirmed"]:
            return f"cam{cam}: {seen['tracks']} track(s), none confirmed yet"
        if not seen["matching"]:
            return (f"cam{cam}: sees {', '.join(seen['classes'])}; "
                    f"none in {', '.join(self.cfg.classes) or 'any'}")
        return f"cam{cam}: waiting for next frame"

    def status(self):
        with self._lock:
            age = None if self.updated_at is None else round(self.clock() - self.updated_at, 3)
            link = self.link or {}
            bone = {"link_up": self.bone_up,
                    "robot_linkd": self.link is not None,
                    "voltage": link.get("voltage"),
                    # balance_bot's own verdict, relayed by robot-link:
                    # {"state": applying | no command | stick |
                    #  gate closed | disarmed | balance_bot down | no telemetry,
                    #  "gate": bool, "applying": bool}; None = not reporting.
                    "control": link.get("bone_control")}
            return {"enabled": self.cfg.enabled, "sending": self.sending, "bone": bone,
                    "target": self.target, "why": self._why(),
                    "command": {"x": self.command[0], "y": self.command[1]},
                    "detection_age_s": age, "sent": self.sent, "dropped": self.dropped,
                    "latency_ms": (round(sum(self.latency) / len(self.latency) * 1000.0, 1)
                                   if self.latency else None),
                    "config": self.cfg.public()}
