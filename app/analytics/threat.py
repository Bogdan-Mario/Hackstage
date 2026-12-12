"""Two watchers that decide when a camera should start recording evidence. Neither identifies anyone.

ViolenceWatch (body pose): two people close together, one of them moving a wrist fast TOWARD the other, several times
in a short window. Dancing, hugging and slow pushing do not repeat that pattern as often, but a mosh pit or a
playfight can still trigger it, which is why an operator reviews every alert.

WeaponWatch (object boxes): a knife, bat or scissors that stays in the picture next to a person for a few seconds.
The detector is the general COCO YOLOX model, so small blades are missed often and kitchen scenes can trigger it.
It does not detect firearms (COCO has no gun class). Treat it as a prompt to look, never as proof.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque

import numpy as np

WRISTS = (9, 10)
SHOULDERS = (5, 6)
HIPS = (11, 12)
THREAT_CLASSES = {34: "baseball bat", 43: "knife", 76: "scissors"}   # COCO ids


def _scale(o) -> float:
    """Body-size unit in pixels: shoulder-to-hip distance, else a fraction of the box height."""
    kp = o.kp
    if min(kp[list(SHOULDERS) + list(HIPS), 2]) > 0.3:
        sh = kp[list(SHOULDERS), :2].mean(axis=0)
        hp = kp[list(HIPS), :2].mean(axis=0)
        d = float(np.linalg.norm(sh - hp))
        if d > 5:
            return d
    return max(o.bbox[3] * 0.3, 10.0)


def _torso(o) -> np.ndarray:
    """Where the upper body is: shoulder midpoint, else the box centre. Used to separate arm motion from walking."""
    s = o.kp[list(SHOULDERS)]
    if min(s[:, 2]) > 0.3:
        return s[:, :2].mean(axis=0)
    return np.array(_centre(o))


def _centre(o) -> tuple[float, float]:
    return o.bbox[0] + o.bbox[2] / 2, o.bbox[1] + o.bbox[3] / 2


class ViolenceWatch:
    needs_pose = True

    def __init__(self, cfg: dict, camera_id: str):
        c = cfg["violence"]
        self.cfg, self.camera_id = c, camera_id
        self.fps = c["analysis_fps"]
        self._body: dict[int, deque] = defaultdict(lambda: deque(maxlen=6))     # track -> recent (t, keypoints, torso)
        self._hits: dict[tuple, deque] = defaultdict(deque)                      # (a, b) -> times a wrist struck toward the other
        self._vigor: dict[tuple, deque] = defaultdict(deque)                     # (a, b) -> times both moved their bodies hard
        self._last_alert = -1e9
        self._n = 0

    def _track(self, o, t: float) -> None:
        self._body[o.track_id].append((t, o.kp.copy(), _torso(o)))

    def _older(self, tid: int, t1: float, max_dt: float) -> list:
        return [h for h in list(self._body[tid])[:-1] if 0 < t1 - h[0] <= max_dt]

    def _energy(self, o) -> float:
        """How hard this person is moving their limbs: mean keypoint speed relative to the body, in torso lengths per second."""
        hist = self._body[o.track_id]
        t1, kp, tor1 = hist[-1]
        older = self._older(o.track_id, t1, self.cfg["energy_window_s"])
        if not older:
            return 0.0
        t0, pk, tor0 = older[-1]                                  # the most recent earlier sample
        ok = (kp[:, 2] > self.cfg["min_keypoint_conf"]) & (pk[:, 2] > self.cfg["min_keypoint_conf"])
        if ok.sum() < 5:
            return 0.0
        v = np.linalg.norm(kp[:, :2] - pk[:, :2] - (tor1 - tor0), axis=1)[ok] / (t1 - t0)
        return float(v.mean()) / _scale(o)

    def _strike(self, o, other) -> bool:
        """Is one of o's wrists moving fast and toward `other`? (history already holds the current frame)"""
        hist = self._body[o.track_id]
        if len(hist) < 2:
            return False
        t1, cur_kp, torso1 = hist[-1]
        older = self._older(o.track_id, t1, self.cfg["speed_window_s"])
        if not older:
            return False
        cur, ok = cur_kp[list(WRISTS), :2], cur_kp[list(WRISTS), 2] > self.cfg["min_keypoint_conf"]
        scale = _scale(o)
        bx, by, bw, bh = other.bbox
        for t0, pk, torso0 in older:                    # any recent sample: the wrist may have swung out and be coming back
            dt = t1 - t0
            prev, prev_ok = pk[list(WRISTS), :2], pk[list(WRISTS), 2] > self.cfg["min_keypoint_conf"]
            for i in range(2):
                if not (ok[i] and prev_ok[i]):
                    continue
                v = ((cur[i] - prev[i]) - (torso1 - torso0)) / dt      # arm speed relative to the body, so walking is not a punch
                sp = float(np.linalg.norm(v))
                if sp / scale < self.cfg["strike_speed"]:
                    continue
                to_other = np.array([min(max(cur[i][0], bx), bx + bw), min(max(cur[i][1], by), by + bh)]) - cur[i]   # nearest point of the other body
                n = float(np.linalg.norm(to_other))
                if n < 1e-6 or float(np.dot(v, to_other)) / (sp * n + 1e-9) >= self.cfg["toward_cos"]:
                    return True
        return False

    def update(self, t: float, obs: list, **_) -> list[dict]:
        events: list[dict] = []
        alive = {o.track_id for o in obs}
        for k in [k for k in self._body if k not in alive]:
            del self._body[k]
        for o in obs:
            self._track(o, t)
        energy = {o.track_id: self._energy(o) for o in obs}
        strikes: set[tuple] = set()
        vigorous: set[tuple] = set()
        for i, a in enumerate(obs):
            for b in obs[i + 1:]:
                ca, cb = _centre(a), _centre(b)
                gap = math.hypot(ca[0] - cb[0], ca[1] - cb[1]) / max((a.bbox[3] + b.bbox[3]) / 2, 1.0)
                pair = (min(a.track_id, b.track_id), max(a.track_id, b.track_id))
                if gap <= self.cfg["near_ratio"] and (self._strike(a, b) or self._strike(b, a)):
                    strikes.add(pair)
                if gap <= self.cfg["vigor_near_ratio"] and min(energy[a.track_id], energy[b.track_id]) >= self.cfg["energy_speed"]:
                    vigorous.add(pair)
        for store, now in ((self._hits, strikes), (self._vigor, vigorous)):
            for pair in now:
                store[pair].append(t)
        by_id = {o.track_id: o for o in obs}
        for store, need, why in ((self._hits, self.cfg["min_hits"], "fast arm movements toward another person"),
                                 (self._vigor, self.cfg["energy_hits"], "moments of both people moving vigorously close together")):
            for pair in list(store):
                q = store[pair]
                while q and t - q[0] > self.cfg["window_s"]:
                    q.popleft()
                if not q:
                    del store[pair]
                    continue
                if len(q) >= need and t - self._last_alert >= self.cfg["cooldown_s"]:
                    a, b = by_id.get(pair[0]), by_id.get(pair[1])
                    if not a or not b:
                        continue
                    self._last_alert = t
                    self._n += 1
                    x0, y0 = min(a.bbox[0], b.bbox[0]), min(a.bbox[1], b.bbox[1])
                    x1 = max(a.bbox[0] + a.bbox[2], b.bbox[0] + b.bbox[2])
                    y1 = max(a.bbox[1] + a.bbox[3], b.bbox[1] + b.bbox[3])
                    events.append({
                        "event_id": f"evt-{self.camera_id}-fight-{self._n:06d}", "type": "violence_suspected",
                        "camera_id": self.camera_id, "zone": self.camera_id, "track_id": pair[0],
                        "duration_s": float(q[-1] - q[0]), "confidence": round(min(0.9, 0.45 + 0.07 * len(q)), 2),
                        "bbox": [int(x0), int(y0), int(x1 - x0), int(y1 - y0)],
                        "note": f"{len(q)} {why} within {self.cfg['window_s']:.0f} s."})
        return events


class WeaponWatch:
    needs_detection = True

    def __init__(self, cfg: dict, camera_id: str):
        c = cfg["weapon"]
        self.cfg, self.camera_id = c, camera_id
        self.fps = c["analysis_fps"]
        self._first: dict[str, float] = {}
        self._seen: dict[str, float] = {}
        self._alerted: dict[str, float] = {}
        self._n = 0

    def update(self, t: float, dets: list, people: list, **_) -> list[dict]:
        c = self.cfg
        events: list[dict] = []
        for d in dets:
            if d.cls not in THREAT_CLASSES or d.score < c["min_score"]:
                continue
            if c["need_person"] and not any(self._near(d, p) for p in people):
                continue
            key = f"{THREAT_CLASSES[d.cls]}-{int(d.bbox[0] // 160)}-{int(d.bbox[1] // 160)}"   # coarse location bucket
            self._first.setdefault(key, t)
            self._seen[key] = t
            if t - self._first[key] >= c["confirm_s"] and t - self._alerted.get(key, -1e9) >= c["cooldown_s"]:
                self._alerted[key] = t
                self._n += 1
                events.append({
                    "event_id": f"evt-{self.camera_id}-obj-{self._n:06d}", "type": "dangerous_object",
                    "camera_id": self.camera_id, "zone": self.camera_id, "track_id": self._n,
                    "duration_s": float(t - self._first[key]), "confidence": round(float(d.score), 2),
                    "bbox": [int(v) for v in d.bbox], "object": THREAT_CLASSES[d.cls]})
        for k in [k for k, ts in self._seen.items() if t - ts > c["lost_s"]]:
            self._first.pop(k, None)
            self._seen.pop(k, None)
        return events

    @staticmethod
    def _near(d, p) -> bool:
        px, py, pw, ph = p.bbox
        m = 0.25 * pw
        x, y, w, h = d.bbox
        cx, cy = x + w / 2, y + h / 2
        return px - m <= cx <= px + pw + m and py - m <= cy <= py + ph + m
