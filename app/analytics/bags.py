"""Unattended-bag watcher (priority 1 of the security extension).

A bag that has stayed in the same place with nobody near it for `unattended_s` raises `unattended_bag`. The alert is
a question for a human ("someone check this bag"), never a claim that it is dangerous. When a person comes back to it,
or it is picked up, a `cleared` event closes the alert. Inputs are boxes only (people and bags from the object
detector): no faces, no identity, nothing carried between cameras.

Known limits, on purpose: any person standing close counts as "attended", so a bag in a dense crowd can stay quiet;
a bag the detector never sees (small, dark, far away) is never reported.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.analytics.objects import Det
from app.analytics.pose import IouTracker


@dataclass
class _Bag:
    id: int
    label: str
    bbox: tuple
    first_t: float
    last_t: float
    anchor: tuple[float, float]
    still_since: float
    scores: list = field(default_factory=list)
    unattended_since: float | None = None
    attended_since: float | None = None
    last_near: float = 0.0
    event_id: str | None = None


def _centre(b) -> tuple[float, float]:
    return b[0] + b[2] / 2, b[1] + b[3] / 2


class BagWatch:
    needs_detection = True

    def __init__(self, cfg: dict, camera_id: str, unattended_s: float | None = None):
        self.c = cfg["bags"]
        self.unattended_s = unattended_s if unattended_s is not None else self.c["unattended_s"]
        self.camera_id = camera_id
        self.fps = self.c["analysis_fps"]
        self.tracker = IouTracker(min_iou=0.3, max_age_s=self.c["lost_s"])
        self._bags: dict[int, _Bag] = {}
        self._n = 0

    def _attended(self, bag: _Bag, people: list[Det]) -> bool:
        bx, by = _centre(bag.bbox)
        by = bag.bbox[1] + bag.bbox[3]                      # the bag's contact point with the floor
        for p in people:
            px, py, pw, ph = p.bbox
            d = math.hypot(bx - (px + pw / 2), by - (py + ph))   # distance to the person's feet
            if d <= self.c["attended_radius_heights"] * ph:
                return True
        return False

    def update(self, t: float, people: list[Det], bags: list[Det], frame_wh=None, now=None, frame=None) -> list[dict]:
        events: list[dict] = []
        bags = [b for b in bags if b.score >= self.c["min_score"]]
        ids = self.tracker.assign(t, [b.bbox for b in bags])
        seen = set()
        for tid, det in zip(ids, bags):
            seen.add(tid)
            bag = self._bags.get(tid)
            if bag is None:
                bag = self._bags[tid] = _Bag(tid, det.label, det.bbox, t, t, _centre(det.bbox), t)
            cx, cy = _centre(det.bbox)
            if math.hypot(cx - bag.anchor[0], cy - bag.anchor[1]) > self.c["still_ratio"] * max(det.bbox[2], det.bbox[3]):
                bag.anchor, bag.still_since, bag.unattended_since = (cx, cy), t, None   # it moved: start over
            bag.bbox, bag.last_t, bag.label = det.bbox, t, det.label
            bag.scores = (bag.scores + [det.score])[-30:]
            near = self._attended(bag, people)
            if near:
                bag.last_near = t
            elif bag.attended_since is not None and t - bag.last_near > self.c["near_gap_s"]:
                bag.attended_since = None                   # one missed detection must not end a visit
            if near:
                bag.attended_since = bag.attended_since if bag.attended_since is not None else t
                if t - bag.attended_since >= self.c["attend_grace_s"]:   # only someone who stays counts, not a passer-by
                    bag.unattended_since = None
                    if bag.event_id and t - bag.attended_since >= self.c["return_s"]:
                        events.append(self._cleared(bag, t, "owner came back"))
            else:
                if bag.unattended_since is None:
                    bag.unattended_since = max(t, bag.still_since)
                alone_s = t - max(bag.unattended_since, bag.still_since)
                if alone_s >= self.unattended_s and bag.event_id is None:
                    events.append(self._event(bag, t, alone_s))
        for tid in [i for i, b in self._bags.items() if i not in seen and t - b.last_t > self.c["lost_s"]]:
            bag = self._bags.pop(tid)
            if bag.event_id:
                events.append(self._cleared(bag, t, "bag was picked up"))
        return events

    def _event(self, bag: _Bag, t: float, alone_s: float) -> dict:
        self._n += 1
        bag.event_id = f"evt-{self.camera_id}-bag-{self._n:06d}"
        avg = sum(bag.scores) / len(bag.scores)
        conf = 0.6 * avg + 0.4 * min(1.0, alone_s / (2 * self.unattended_s))
        x, y, w, h = bag.bbox
        return {"event_id": bag.event_id, "type": "unattended_bag", "camera_id": self.camera_id, "zone": self.camera_id,
                "zone_type": "bags", "ts_start": round(t - alone_s, 3), "ts_alert": round(t, 3),
                "duration_s": round(alone_s, 2), "confidence": round(max(0.0, min(1.0, conf)), 2),
                "track_id": bag.id, "bbox": [round(x), round(y), round(w), round(h)], "object": bag.label}

    def _cleared(self, bag: _Bag, t: float, why: str) -> dict:
        eid, bag.event_id = bag.event_id, None
        return {"event_id": f"{eid}-cleared", "type": "cleared", "clears": eid, "camera_id": self.camera_id,
                "zone": self.camera_id, "ts_alert": round(t, 3), "reason": why, "track_id": bag.id}
