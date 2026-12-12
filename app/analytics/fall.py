"""Per-track fall and lying-still state machine (design doc, Feature 1).

Input is pose keypoints per tracked person per frame; output is events. Raw video never enters here and nothing in
this module recognises anyone: tracks are per camera and anonymous.

Pose per frame: UPRIGHT, SITTING (sitting, kneeling, crouching: folded legs), DOWN (torso near horizontal and hips
near the ankles) or CARRIED (horizontal but moving fast, or raised above neighbours: crowd surfing).

Events:
  possible_fall      rapid UPRIGHT -> DOWN drop, then still down for `confirm_s`
  person_down_still  down and still for the zone's T seconds (lying-normal zones also need a rapid drop and
                     bystanders who stop or crouch)
  cleared            the person got up or was carried away after an alert was raised
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np

# COCO-17 keypoint order
L_SHOULDER, R_SHOULDER, L_HIP, R_HIP, L_ANKLE, R_ANKLE = 5, 6, 11, 12, 15, 16

UPRIGHT, SITTING, DOWN = "upright", "sitting", "down"


@dataclass(frozen=True)
class Obs:
    track_id: int
    t: float                                  # seconds
    bbox: tuple[float, float, float, float]   # x, y, w, h in pixels
    kp: np.ndarray                            # (17, 3): x, y, confidence


@dataclass
class Features:
    pose: str            # raw label: upright / sitting / down
    angle: float         # torso angle from vertical, degrees (0 upright, 90 horizontal)
    torso: float         # shoulder-mid to hip-mid distance in pixels (the body-size unit)
    centre: tuple[float, float]
    kp_conf: float
    horizontal: bool


def _mid(kp: np.ndarray, idx: tuple[int, int], min_conf: float):
    pts = [kp[i, :2] for i in idx if kp[i, 2] >= min_conf]
    return np.mean(pts, axis=0) if pts else None


def features(obs: Obs, cfg: dict) -> Features | None:
    """Pose label and measurements, or None when the torso keypoints are not visible enough."""
    mc = cfg["min_keypoint_conf"]
    s, h = _mid(obs.kp, (L_SHOULDER, R_SHOULDER), mc), _mid(obs.kp, (L_HIP, R_HIP), mc)
    if s is None or h is None:
        return None
    torso = float(np.linalg.norm(s - h))
    if torso < 1e-3:
        return None
    angle = math.degrees(math.atan2(abs(s[0] - h[0]), abs(s[1] - h[1])))
    a = _mid(obs.kp, (L_ANKLE, R_ANKLE), mc)
    ankle_y = a[1] if a is not None else obs.bbox[1] + obs.bbox[3]
    leg = (ankle_y - h[1]) / torso                      # hip-to-ankle height in torso lengths
    horizontal = angle >= cfg["horizontal_torso_deg"]
    if horizontal and leg < cfg["down_max_leg_ratio"]:
        pose = DOWN
    elif not horizontal and leg < cfg["sitting_leg_ratio"]:
        pose = SITTING
    else:
        pose = UPRIGHT                                  # includes bending over to pick something up
    conf = float(np.mean([obs.kp[i, 2] for i in (L_SHOULDER, R_SHOULDER, L_HIP, R_HIP)]))
    return Features(pose, angle, torso, tuple((s + h) / 2), conf, horizontal)


@dataclass
class _Track:
    hist: deque = field(default_factory=deque)      # (t, Features)
    state: str = UPRIGHT                            # smoothed state, or "carried"
    last_upright_t: float = -1e9
    last_moving_t: float = -1e9
    down_since: float | None = None
    rapid: bool = False
    still_since: float | None = None
    recovering_since: float | None = None
    possible_sent: bool = False
    alert_sent: bool = False
    emitted: list = field(default_factory=list)     # ids of events raised for the current descent
    suppressed: bool = False                        # this descent repeats an event raised less than dedupe_s ago
    last_seen: float = 0.0
    last_event_t: float = -1e9
    last_obs: Obs | None = None
    heights: deque = field(default_factory=deque)   # (t, box height) while upright: the standing-height reference
    last_fe: Features | None = None
    speed: float = 0.0
    snap_conf: float = 0.0


class FallDetector:
    """One instance per camera. Call update() once per analysed frame with every tracked person in it."""

    def __init__(self, cfg: dict, camera_id: str):
        self.cfg, self.f, self.camera_id = cfg, cfg["fall"], camera_id
        self._tracks: dict[int, _Track] = {}
        self._n = 0

    # -- helpers -----------------------------------------------------------------------------------------
    def _smoothed(self, tr: _Track, t: float) -> str:
        votes = [f.pose for ts, f in tr.hist if t - ts <= self.f["smoothing_s"]]
        return max(set(votes), key=votes.count) if votes else UPRIGHT

    def _speed(self, tr: _Track, t: float) -> float:
        """Torso lengths per second over the smoothing window."""
        pts = [(ts, f) for ts, f in tr.hist if t - ts <= self.f["smoothing_s"]]
        if len(pts) < 2 or pts[-1][0] - pts[0][0] < 1e-6:
            return 0.0
        (t0, f0), (t1, f1) = pts[0], pts[-1]
        d = math.dist(f0.centre, f1.centre) / max(f1.torso, 1e-6)
        return d / (t1 - t0)

    def _neighbours(self, obs: Obs, others: list[Obs]) -> list[Obs]:
        cx, cy = obs.bbox[0] + obs.bbox[2] / 2, obs.bbox[1] + obs.bbox[3] / 2
        r = self.f["bystander_radius"] * max(obs.bbox[2], obs.bbox[3])
        return [o for o in others if o.track_id != obs.track_id
                and math.dist((cx, cy), (o.bbox[0] + o.bbox[2] / 2, o.bbox[1] + o.bbox[3] / 2)) <= r]

    def _carried(self, obs: Obs, fe: Features, tr: _Track, near: list[Obs]) -> bool:
        if not fe.horizontal:
            return False
        if tr.speed > self.f["carried_speed"]:
            return True
        # raised above at least two neighbours that are at a similar distance from the camera (similar torso size)
        raised = 0
        for o in near:
            of = features(o, self.f)
            if of is None or abs(of.torso - fe.torso) > 0.25 * max(of.torso, fe.torso):
                continue
            if obs.bbox[1] + obs.bbox[3] <= o.bbox[1] + o.bbox[3] - self.f["carried_above_ratio"] * o.bbox[3]:
                raised += 1
        return raised >= 2

    def _bystanders_react(self, near: list[Obs], tr: _Track) -> bool:
        n = 0
        for o in near:
            ot = self._tracks.get(o.track_id)
            if ot is None:
                continue
            crouching = ot.state == SITTING
            stopped = ot.speed <= self.f["still_speed"] and tr.down_since is not None \
                and tr.down_since - 2.0 <= ot.last_moving_t <= tr.down_since + 1.0
            n += crouching or stopped
        return n >= self.f["bystander_min"]

    def _event(self, kind: str, tr: _Track, obs: Obs, t: float, zone: str, zone_type: str, fe: Features) -> dict:
        self._n += 1
        horiz = min(1.0, fe.angle / 90.0)
        still = 1.0 - min(1.0, tr.speed / max(self.f["still_speed"], 1e-6))
        conf = 0.4 * fe.kp_conf + 0.3 * horiz + 0.2 * still + 0.1 * (1.0 if tr.rapid else 0.5)
        start = tr.still_since if kind == "person_down_still" and tr.still_since is not None else tr.down_since
        tr.last_event_t = t
        x, y, w, h = obs.bbox
        return {"event_id": f"evt-{self.camera_id}-{self._n:06d}", "type": kind, "camera_id": self.camera_id,
                "zone": zone, "zone_type": zone_type, "ts_start": round(start, 3), "ts_alert": round(t, 3),
                "duration_s": round(t - start, 2), "confidence": round(max(0.0, min(1.0, conf)), 2),
                "track_id": obs.track_id, "bbox": [round(x), round(y), round(w), round(h)]}

    # -- main entry ------------------------------------------------------------------------------------------
    def update(self, t: float, observations: list[Obs], zone_of) -> list[dict]:
        """zone_of(obs) -> (zone_name, zone_type, rule) where rule is a configs zone_types entry, or None to skip."""
        out: list[dict] = []
        seen = set()
        feats: dict[int, Features] = {}
        f_ = self.f
        for obs in observations:
            fe = features(obs, self.f)
            if fe is None:
                continue
            tr = self._tracks.setdefault(obs.track_id, _Track(last_seen=t))
            # a person whose box has collapsed to a wide, flat shape is down even if the torso angle in the image says
            # otherwise (falls seen end-on); the reference height is kept while the person is down
            if tr.state != DOWN:
                while tr.heights and t - tr.heights[0][0] > f_["ref_height_window_s"]:
                    tr.heights.popleft()
            ref = max((h for _, h in tr.heights), default=0.0)
            bw, bh = obs.bbox[2], obs.bbox[3]
            if ref and fe.pose != DOWN and bh < f_["collapse_ratio"] * ref and bw >= f_["collapse_aspect"] * bh:
                fe.pose, fe.horizontal = DOWN, True
            elif fe.pose == UPRIGHT:
                tr.heights.append((t, bh))
            tr.hist.append((t, fe)); tr.last_seen, tr.last_obs, tr.last_fe = t, obs, fe
            while tr.hist and t - tr.hist[0][0] > max(self.f["smoothing_s"], self.f["fall_window_s"]) + 1.0:
                tr.hist.popleft()
            tr.speed = self._speed(tr, t)
            if tr.speed > self.f["still_speed"]:
                tr.last_moving_t = t
            feats[obs.track_id] = fe
            seen.add(obs.track_id)
        for obs in observations:
            if obs.track_id not in seen:
                continue
            tr, fe = self._tracks[obs.track_id], feats[obs.track_id]
            zone = zone_of(obs)
            if zone is None or not zone[2]["analysed"]:
                tr.down_since = None
                continue
            zname, ztype, rule = zone
            near = self._neighbours(obs, observations)
            sm = self._smoothed(tr, t)
            if sm == DOWN and self._carried(obs, fe, tr, near):
                sm = "carried"
            out += self._advance(tr, obs, fe, sm, t, zname, ztype, rule, near)
        for tid in [k for k, v in self._tracks.items()
                    if t - v.last_seen > (self.f["down_hold_s"] if v.state == DOWN else self.f["lost_track_s"])]:
            del self._tracks[tid]
        # a person who was down and is no longer detected stays down for a while (lying low at the frame edge, occluded)
        for tid, tr in self._tracks.items():
            if tid in seen or tr.state != DOWN or tr.last_obs is None or tr.last_fe is None:
                continue
            zone = zone_of(tr.last_obs)
            if zone is None or not zone[2]["analysed"]:
                continue
            out += self._advance(tr, tr.last_obs, tr.last_fe, DOWN, t, zone[0], zone[1], zone[2], [])
        return out

    def _advance(self, tr: _Track, obs: Obs, fe: Features, sm: str, t: float, zname: str, ztype: str,
                 rule: dict, near: list[Obs]) -> list[dict]:
        out: list[dict] = []
        f = self.f
        if sm == UPRIGHT:
            tr.last_upright_t = t
        if sm == DOWN:
            tr.recovering_since = None
            if tr.state != DOWN:                                    # a new descent
                tr.down_since, tr.still_since = t, None
                tr.rapid = t - tr.last_upright_t <= f["fall_window_s"] + f["smoothing_s"]
                tr.possible_sent = tr.alert_sent = False
                tr.suppressed = t - tr.last_event_t < f["dedupe_s"]   # a repeat fall of the same track inside dedupe_s
            tr.state = DOWN
            if tr.speed <= f["still_speed"]:
                tr.still_since = tr.still_since if tr.still_since is not None else t
            else:
                tr.still_since = None
            if tr.suppressed:
                return out
            lying_ok = (not rule["lying_normal"]) or (tr.rapid and self._bystanders_react(near, tr))
            if (tr.rapid and not tr.possible_sent and t - tr.down_since >= rule.get("confirm_s", f["confirm_s"])
                    and tr.still_since is not None and lying_ok):
                tr.possible_sent = True
                ev = self._event("possible_fall", tr, obs, t, zname, ztype, fe)
                tr.emitted.append(ev["event_id"])
                out.append(ev)
            if (not tr.alert_sent and tr.still_since is not None and t - tr.still_since >= rule["down_still_s"]
                    and lying_ok):
                tr.alert_sent = True
                ev = self._event("person_down_still", tr, obs, t, zname, ztype, fe)
                tr.emitted.append(ev["event_id"])
                out.append(ev)
            return out
        # not down: upright, sitting or carried
        if tr.state == DOWN or tr.state == "carried":
            if sm == "carried":
                tr.state = "carried"
                out += self._cleared(tr, obs, t, zname, ztype, "carried away")
                tr.down_since = tr.still_since = None
                return out
            tr.recovering_since = tr.recovering_since if tr.recovering_since is not None else t
            if t - tr.recovering_since >= f["recover_s"]:
                out += self._cleared(tr, obs, t, zname, ztype, "got up")
                tr.state, tr.down_since, tr.still_since = sm, None, None
                tr.recovering_since = None
                tr.possible_sent = tr.alert_sent = False
        else:
            tr.state = sm
        return out

    def _cleared(self, tr: _Track, obs: Obs, t: float, zname: str, ztype: str, why: str) -> list[dict]:
        """One 'cleared' per event that was raised for this descent, so the operator's queue closes them."""
        ids, tr.emitted = tr.emitted, []
        return [{"event_id": f"{eid}-cleared", "type": "cleared", "camera_id": self.camera_id, "zone": zname,
                 "zone_type": ztype, "ts_start": round(t, 3), "ts_alert": round(t, 3), "duration_s": 0.0,
                 "confidence": 1.0, "track_id": obs.track_id, "bbox": [round(v) for v in obs.bbox],
                 "clears": eid, "reason": why} for eid in ids]
