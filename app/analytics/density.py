"""Crowd density and counting per zone (design doc, Feature 2).

Zones are polygons on the image. A homography from four or more known ground points maps pixels to metres, which turns
a count into people per square metre. Without that mapping a count is only a relative number, so status stays
"uncalibrated". Readings are smoothed with a median and the status only changes after several consistent readings, with
hysteresis on the way down, so the display does not flicker. Nothing here identifies anyone: only foot points are used.
"""
from __future__ import annotations

import statistics
from collections import deque

import cv2
import numpy as np

GREEN, AMBER, RED, UNCAL = "green", "amber", "red", "uncalibrated"
_RANK = {GREEN: 0, AMBER: 1, RED: 2}


class Calibration:
    """Pixel to ground-plane (metres) mapping from >= 4 point pairs."""

    def __init__(self, image_pts: list[tuple[float, float]], ground_pts_m: list[tuple[float, float]]):
        if len(image_pts) < 4 or len(image_pts) != len(ground_pts_m):
            raise ValueError("calibration needs four or more matching image and ground points")
        src, dst = np.float32(image_pts), np.float32(ground_pts_m)
        flat = any(cv2.contourArea(cv2.convexHull(p)) < 1e-6 for p in (src, dst))   # all points on one line
        self.H, _ = (None, None) if flat else cv2.findHomography(src, dst, 0)
        if self.H is None:
            raise ValueError("the calibration points do not define a valid mapping (are they in a line?)")
        proj = self.to_ground_many(src)
        self.rms_error_m = float(np.sqrt(np.mean(np.sum((proj - dst) ** 2, axis=1))))

    def to_ground_many(self, pts_px) -> np.ndarray:
        p = np.float32(pts_px).reshape(-1, 1, 2)
        return cv2.perspectiveTransform(p, self.H).reshape(-1, 2)

    def area_m2(self, polygon_px) -> float:
        g = self.to_ground_many(polygon_px)
        x, y = g[:, 0], g[:, 1]
        return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2.0)


def point_in_polygon(pt, polygon) -> bool:
    return cv2.pointPolygonTest(np.float32(polygon).reshape(-1, 1, 2), (float(pt[0]), float(pt[1])), False) >= 0


class StatusTracker:
    """Median-smoothed density with a debounced green/amber/red status."""

    def __init__(self, cfg: dict, area_m2: float | None):
        self.c, self.area = cfg, area_m2
        self.counts: deque = deque()        # (t, count) inside the smoothing window
        self.smoothed: deque = deque()      # (t, smoothed count) for the trend
        self.status = GREEN if area_m2 else UNCAL
        self._pending: str | None = None
        self._pending_n = 0

    def _target(self, density: float) -> str:
        c, cur = self.c, self.status
        hys = c["hysteresis_per_m2"]
        up = RED if density >= c["red_per_m2"] else AMBER if density >= c["amber_per_m2"] else GREEN
        if _RANK[up] >= _RANK[cur]:
            return up
        # moving down: only once the density is clearly below the threshold of the current status
        floor = c["red_per_m2"] if cur == RED else c["amber_per_m2"]
        return up if density < floor - hys else cur

    def add(self, t: float, count: int) -> dict:
        c = self.c
        self.counts.append((t, count))
        while self.counts and t - self.counts[0][0] > c["smooth_s"]:
            self.counts.popleft()
        med = statistics.median(n for _, n in self.counts)
        self.smoothed.append((t, med))
        while self.smoothed and t - self.smoothed[0][0] > c["trend_window_s"]:
            self.smoothed.popleft()
        t0, m0 = self.smoothed[0]
        trend = (med - m0) / ((t - t0) / 60.0) if t - t0 >= 5.0 else 0.0
        density = med / self.area if self.area else None
        if density is not None:
            tgt = self._target(density)
            if tgt == self.status:
                self._pending, self._pending_n = None, 0
            else:
                self._pending_n = self._pending_n + 1 if tgt == self._pending else 1
                self._pending = tgt
                if self._pending_n >= c["confirm_readings"]:
                    self.status, self._pending, self._pending_n = tgt, None, 0
        return {"count": int(round(med)), "raw_count": count, "density_per_m2": None if density is None else round(density, 2),
                "trend_per_min": round(trend, 1), "status": self.status, "calibrated": self.area is not None}


class ZoneCounter:
    """One zone of one camera: counts foot points inside the polygon and emits a reading every update_s."""

    def __init__(self, name: str, polygon_px: list, cfg: dict, calibration: Calibration | None = None,
                 area_m2: float | None = None):
        self.name, self.polygon, self.cfg = name, polygon_px, cfg
        if area_m2 is None and calibration is not None:
            area_m2 = calibration.area_m2(polygon_px)
        self.area_m2 = area_m2
        self.tracker = StatusTracker(cfg, area_m2)
        self._last = -1e9

    def count(self, foot_points) -> int:
        return sum(point_in_polygon(p, self.polygon) for p in foot_points)

    def update(self, t: float, foot_points) -> dict | None:
        """A reading dict every update_s seconds, otherwise None."""
        if t - self._last < self.cfg["update_s"]:
            return None
        self._last = t
        r = self.tracker.add(t, self.count(foot_points))
        r.update({"zone": self.name, "t": round(t, 2), "area_m2": None if self.area_m2 is None else round(self.area_m2, 1)})
        return r
