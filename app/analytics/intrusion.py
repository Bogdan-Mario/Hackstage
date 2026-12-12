"""Restricted-area watcher (priority 2 of the security extension).

A person whose feet stay inside a drawn restricted polygon for `dwell_s` raises `restricted_area_entry`. When they leave
(or are lost for `lost_s`) a `cleared` event closes it if nobody has acted yet. Inputs are person boxes only.

What it cannot know: whether the person is allowed there. The system has no identity, so it cannot tell staff from an
intruder; it asks a human to look. Areas can carry opening `hours` so that a stage-side zone only alerts after close.
"""
from __future__ import annotations

from datetime import datetime

from app.analytics.density import point_in_polygon
from app.analytics.objects import Det
from app.analytics.pose import IouTracker


def active_now(hours: str | None, now: datetime | None) -> bool:
    """`hours` is 'HH:MM-HH:MM' (may wrap past midnight) during which the area is restricted; None means always."""
    if not hours or now is None:
        return True
    a, b = (tuple(int(x) for x in part.split(":")) for part in hours.split("-"))
    cur, lo, hi = now.hour * 60 + now.minute, a[0] * 60 + a[1], b[0] * 60 + b[1]
    return lo <= cur < hi if lo <= hi else (cur >= lo or cur < hi)


class _Visit:
    def __init__(self, t: float):
        self.inside_since: float | None = t
        self.last_t = t
        self.event_id: str | None = None
        self.outside_since: float | None = None


class IntrusionWatch:
    needs_detection = True

    def __init__(self, cfg: dict, camera_id: str, areas: list[dict]):
        self.c = cfg["intrusion"]
        self.camera_id, self.areas = camera_id, areas
        self.fps = self.c["analysis_fps"]
        self.tracker = IouTracker(min_iou=0.3, max_age_s=self.c["lost_s"])
        self._visits: dict[tuple[int, str], _Visit] = {}
        self._scores: dict[int, float] = {}
        self._n = 0

    def update(self, t: float, people: list[Det], bags=None, frame_wh=None, now: datetime | None = None,
               frame=None) -> list[dict]:
        events: list[dict] = []
        if not frame_wh:
            return events
        w, h = frame_wh
        people = [p for p in people if p.score >= self.c["min_score"]]
        ids = self.tracker.assign(t, [p.bbox for p in people])
        seen = set(ids)
        for tid, p in zip(ids, people):
            self._scores[tid] = p.score
            foot = (p.bbox[0] + p.bbox[2] / 2, p.bbox[1] + p.bbox[3])
            for area in self.areas:
                if not active_now(area.get("hours"), now):
                    continue
                poly = [(x * w, y * h) for x, y in area["polygon"]]
                key = (tid, area["name"])
                v = self._visits.get(key)
                if point_in_polygon(foot, poly):
                    if v is None:
                        v = self._visits[key] = _Visit(t)
                    v.last_t, v.outside_since = t, None
                    if v.event_id is None and t - v.inside_since >= self.c["dwell_s"]:
                        events.append(self._event(v, tid, area["name"], p, t))
                elif v is not None:
                    v.last_t = t
                    v.outside_since = v.outside_since if v.outside_since is not None else t
                    if v.event_id and t - v.outside_since >= self.c["leave_s"]:
                        events.append(self._cleared(v, tid, area["name"], t, "person left the area"))
                    if not v.event_id and t - v.outside_since >= self.c["leave_s"]:
                        del self._visits[key]
        for key in [k for k, v in self._visits.items() if k[0] not in seen and t - v.last_t > self.c["lost_s"]]:
            v = self._visits.pop(key)
            if v.event_id:
                events.append(self._cleared(v, key[0], key[1], t, "person left the camera view"))
        return events

    def _event(self, v: _Visit, tid: int, area: str, p: Det, t: float) -> dict:
        self._n += 1
        v.event_id = f"evt-{self.camera_id}-intr-{self._n:06d}"
        x, y, bw, bh = p.bbox
        return {"event_id": v.event_id, "type": "restricted_area_entry", "camera_id": self.camera_id, "zone": area,
                "zone_type": "restricted", "ts_start": round(v.inside_since, 3), "ts_alert": round(t, 3),
                "duration_s": round(t - v.inside_since, 2), "confidence": round(min(1.0, p.score), 2),
                "track_id": tid, "bbox": [round(x), round(y), round(bw), round(bh)]}

    def _cleared(self, v: _Visit, tid: int, area: str, t: float, why: str) -> dict:
        eid, v.event_id = v.event_id, None
        return {"event_id": f"{eid}-cleared", "type": "cleared", "clears": eid, "camera_id": self.camera_id,
                "zone": area, "ts_alert": round(t, 3), "reason": why, "track_id": tid}
