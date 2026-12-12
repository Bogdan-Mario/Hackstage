"""Tailgating watcher (priority 5 of the security extension): two people through a controlled door on one pass.

A virtual line is drawn across the door. A person whose feet cross it from the outside to the inside is one "entry".
Two modes, because we may or may not have the door's access-control feed:
  * pass feed connected (`register_pass()` is called each time the reader accepts a pass; no identity is passed):
    more entries than accepted passes inside `pass_window_s` raises `tailgating_suspected`.
  * no feed: two or more entries within `window_s` raise it, worded as a group entering together, since the camera alone
    cannot know whether each person had a pass.
People are boxes only: no faces, no identity, nothing about who held the door.
"""
from __future__ import annotations

import math

from app.analytics.objects import Det
from app.analytics.pose import IouTracker


def _side(p, a, b) -> float:
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


class TailgateWatch:
    needs_detection = True

    def __init__(self, cfg: dict, camera_id: str, door: dict):
        self.c = cfg["tailgate"]
        self.camera_id, self.door, self.fps = camera_id, door, self.c["analysis_fps"]
        self.tracker = IouTracker(min_iou=0.3, max_age_s=self.c["lost_s"])
        self._last_side: dict[int, float] = {}
        self._entries: list[tuple[float, int]] = []      # (time, track id) of people who came in
        self._passes: list[float] = []
        self._last_alert = -1e9
        self._n = 0
        self.feed_connected = False

    def register_pass(self, t: float) -> None:
        """The door reader accepted a pass at time t (same clock as update). Carries no identity."""
        self.feed_connected = True
        self._passes.append(t)

    def update(self, t: float, people: list[Det], bags=None, frame_wh=None, now=None, frame=None) -> list[dict]:
        if not frame_wh:
            return []
        w, h = frame_wh
        a = (self.door["line"][0][0] * w, self.door["line"][0][1] * h)
        b = (self.door["line"][1][0] * w, self.door["line"][1][1] * h)
        inside = (self.door["inside"][0] * w, self.door["inside"][1] * h)
        inside_sign = math.copysign(1.0, _side(inside, a, b))
        people = [p for p in people if p.score >= self.c["min_score"]]
        ids = self.tracker.assign(t, [p.bbox for p in people])
        events: list[dict] = []
        for tid, p in zip(ids, people):
            foot = (p.bbox[0] + p.bbox[2] / 2, p.bbox[1] + p.bbox[3])
            side = _side(foot, a, b) * inside_sign
            prev = self._last_side.get(tid)
            self._last_side[tid] = side
            if prev is not None and prev < 0 <= side and self._within_segment(foot, a, b):
                self._entries.append((t, tid))
                events += self._check(t, p)
        keep = t - max(self.c["window_s"], self.c["pass_window_s"]) - 1
        self._entries = [e for e in self._entries if e[0] >= keep]
        self._passes = [x for x in self._passes if x >= keep]
        return events

    @staticmethod
    def _within_segment(p, a, b) -> bool:
        dx, dy = b[0] - a[0], b[1] - a[1]
        u = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / max(dx * dx + dy * dy, 1e-9)
        return -0.05 <= u <= 1.05

    def _check(self, t: float, p: Det) -> list[dict]:
        if t - self._last_alert < self.c["cooldown_s"]:
            return []
        if self.feed_connected:
            entries = [e for e in self._entries if e[0] >= t - self.c["pass_window_s"]]
            passes = [x for x in self._passes if x >= t - self.c["pass_window_s"]]
            suspicious, note = len(entries) > len(passes), f"{len(entries)} people in, {len(passes)} pass(es) accepted"
        else:
            entries = [e for e in self._entries if e[0] >= t - self.c["window_s"]]
            suspicious, note = len(entries) >= 2, f"{len(entries)} people came in together (no pass data connected)"
        if not suspicious:
            return []
        self._last_alert, self._n = t, self._n + 1
        x, y, bw, bh = p.bbox
        return [{"event_id": f"evt-{self.camera_id}-door-{self._n:06d}", "type": "tailgating_suspected",
                 "camera_id": self.camera_id, "zone": self.door["name"], "zone_type": "door", "ts_start": round(entries[0][0], 3),
                 "ts_alert": round(t, 3), "duration_s": round(t - entries[0][0], 2),
                 "confidence": 0.7 if self.feed_connected else 0.5, "track_id": entries[-1][1],
                 "bbox": [round(x), round(y), round(bw), round(bh)], "note": note}]
