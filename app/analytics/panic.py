"""Sudden-dispersal watcher (priority 4 of the security extension): a crowd that suddenly starts running.

Dense optical flow on a small grey picture gives how fast the scene is moving. A quick average of that speed
(~1 s) is compared with a slow baseline (~20 s). When the quick speed is several times the baseline, moves far above a
floor, and enough of the picture is in motion, for `confirm_s`, it raises `crowd_panic`: "something made people run".
It is a signal, not a diagnosis (a fire alarm drill or a sudden sprint looks the same). No people detection, no faces.

It only watches scenes that normally have a crowd moving through them (`min_calm_share`): a lone person walking into an
empty hall is not a stampede. Hard cuts (a camera feed switching scene) are detected from the frame difference and reset the baseline.
"""
from __future__ import annotations

import cv2
import numpy as np


class PanicWatch:
    needs_detection = False

    def __init__(self, cfg: dict, camera_id: str):
        self.c = cfg["panic"]
        self.camera_id, self.fps = camera_id, self.c["analysis_fps"]
        self._prev: np.ndarray | None = None
        self._fast: float | None = None
        self._slow: float | None = None
        self._base_share = 0.0          # how much of the picture is normally moving here (slow average, calm scenes only)
        self._cand_since: float | None = None
        self._calm_since: float | None = None
        self._event_id: str | None = None
        self._last_t = 0.0
        self._n = 0

    @staticmethod
    def _small(frame, width: int) -> np.ndarray:
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        h, w = g.shape
        return cv2.resize(g, (width, max(int(width * h / w), 1)), interpolation=cv2.INTER_AREA)

    def _speed(self, g: np.ndarray, dt: float) -> tuple[float, float]:
        """(speed of the moving parts in picture-widths per second, share of the picture that is moving)."""
        flow = cv2.calcOpticalFlowFarneback(self._prev, g, None, 0.5, 2, 9, 2, 5, 1.1, 0)
        mag = np.hypot(flow[..., 0], flow[..., 1])
        moving = mag > self.c["pixel_motion_px"]
        share = float(moving.mean())
        if share < 0.005:
            return 0.0, share
        return float(mag[moving].mean()) / g.shape[1] / max(dt, 1e-3), share

    def update(self, t: float, people=None, bags=None, frame_wh=None, now=None, frame=None) -> list[dict]:
        if frame is None:
            return []
        g = self._small(frame, self.c["work_width"])
        if self._prev is None:
            self._prev, self._last_t = g, t
            return []
        if float(np.abs(g.astype(np.int16) - self._prev.astype(np.int16)).mean()) > self.c["cut_diff"]:
            self._prev, self._last_t = g, t                  # the feed jumped to another scene: start over
            self._fast = self._slow = self._cand_since = self._calm_since = None
            self._base_share = 0.0
            return []
        speed, share = self._speed(g, t - self._last_t)
        self._prev, self._last_t = g, t
        a_fast = 1 - np.exp(-(1.0 / self.fps) / self.c["fast_s"])
        a_slow = 1 - np.exp(-(1.0 / self.fps) / self.c["slow_s"])
        self._fast = speed if self._fast is None else self._fast + a_fast * (speed - self._fast)
        if self._slow is None:
            self._slow = max(speed, self.c["speed_floor"] / self.c["ratio"])
        base = max(self._slow, self.c["speed_floor"] / self.c["ratio"])
        surge = (self._fast >= self.c["ratio"] * base and self._fast >= self.c["speed_floor"]
                 and share >= self.c["min_moving_share"] and self._base_share >= self.c["min_calm_share"])
        events: list[dict] = []
        if surge:
            self._calm_since = None
            self._cand_since = self._cand_since if self._cand_since is not None else t
            if self._event_id is None and t - self._cand_since >= self.c["confirm_s"]:
                events.append(self._event(t, self._fast / base, share))
        else:
            self._cand_since = None
            if self._fast < self.c["calm_ratio"] * base or self._fast < self.c["speed_floor"] * 0.5:
                self._slow += a_slow * (self._fast - self._slow)     # only learn the baseline from calm scenes
                self._base_share += a_slow * (share - self._base_share)
            if self._event_id and self._fast < self.c["calm_ratio"] * base:
                self._calm_since = self._calm_since if self._calm_since is not None else t
                if t - self._calm_since >= self.c["recover_s"]:
                    events.append(self._cleared(t))
        return events

    def _event(self, t: float, ratio: float, share: float) -> dict:
        self._n += 1
        self._event_id = f"evt-{self.camera_id}-panic-{self._n:06d}"
        dur = t - self._cand_since
        return {"event_id": self._event_id, "type": "crowd_panic", "camera_id": self.camera_id, "zone": self.camera_id,
                "zone_type": "camera", "ts_start": round(t - dur, 3), "ts_alert": round(t, 3), "duration_s": round(dur, 2),
                "confidence": round(min(1.0, 0.4 + 0.1 * ratio + 0.5 * min(share * 4, 1.0)) * 0.9, 2), "track_id": 0, "bbox": None,
                "moving_share": round(share, 3), "speed_ratio": round(ratio, 2),
                "calm_share": round(self._base_share, 3)}

    def _cleared(self, t: float) -> dict:
        eid, self._event_id, self._calm_since = self._event_id, None, None
        return {"event_id": f"{eid}-cleared", "type": "cleared", "clears": eid, "camera_id": self.camera_id,
                "zone": self.camera_id, "ts_alert": round(t, 3), "reason": "movement back to normal", "track_id": 0}
