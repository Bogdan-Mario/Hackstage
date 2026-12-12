"""Camera-tamper watcher (priority 3 of the security extension): covered, defocused or moved cameras.

Works on the picture itself (no people, no faces): sharpness, brightness and contrast against a slowly updated baseline,
and an ORB feature match against a reference frame to notice that the camera now looks somewhere else. A state must
hold for `confirm_s` before it alerts; the baseline is frozen while a tamper state is suspected, so a covered lens does
not become the new normal. Lighting changes are slow and move all three measures together, so they do not alert.
"""
from __future__ import annotations

import cv2
import numpy as np

KINDS = ("covered", "defocused", "moved")
MIN_FEATURES = 60            # fewer ORB features than this and the view cannot be compared reliably


class TamperWatch:
    needs_detection = False

    def __init__(self, cfg: dict, camera_id: str):
        self.c = cfg["tamper"]
        self.camera_id, self.fps = camera_id, self.c["analysis_fps"]
        self._orb = cv2.ORB_create(1500)
        self._bf = cv2.BFMatcher(cv2.NORM_HAMMING)
        self._ref = None            # (keypoints, descriptors) of the last normal view
        self._base: dict | None = None
        self._cand: tuple[str, float] | None = None     # suspected kind and when it started
        self._ok_since: float | None = None
        self._none_since: float | None = None
        self._event_id: str | None = None
        self._kind: str | None = None
        self._last_ref_t = -1e9
        self._n = 0

    # -- measures ---------------------------------------------------------------------------------------------
    @staticmethod
    def _small(frame) -> np.ndarray:
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        h, w = g.shape
        return cv2.resize(g, (480, max(int(480 * h / w), 1)), interpolation=cv2.INTER_AREA)

    @staticmethod
    def _measures(g: np.ndarray) -> dict:
        lap, std = float(cv2.Laplacian(g, cv2.CV_64F).var()), float(g.std())
        # `rel` is sharpness per unit of contrast, so a dimmer or brighter scene is not mistaken for a blurry one
        return {"lap": lap, "rel": lap / (std * std + 1.0), "mean": float(g.mean()), "std": std}

    def _moved(self, g: np.ndarray) -> bool:
        """True when the current view no longer lines up with the reference view."""
        if self._ref is None:
            return False
        kp, des = self._orb.detectAndCompute(g, None)
        rk, rd = self._ref
        if des is None or rd is None or len(kp) < MIN_FEATURES or len(rk) < MIN_FEATURES:
            return False                                   # too featureless to say: covered/defocused handle that
        good = [m for m, n in (p for p in self._bf.knnMatch(rd, des, k=2) if len(p) == 2) if m.distance < 0.75 * n.distance]
        if len(good) < 8:
            return True                                    # plenty of features, almost none in the old places
        src = np.float32([rk[m.queryIdx].pt for m in good])
        dst = np.float32([kp[m.trainIdx].pt for m in good])
        M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0)
        if M is None or inl is None or inl.sum() < 6:
            return True
        w = g.shape[1]
        shift = float(np.hypot(M[0, 2], M[1, 2])) / w
        angle = abs(float(np.degrees(np.arctan2(M[1, 0], M[0, 0]))))
        return shift > self.c["moved_shift_ratio"] or angle > self.c["moved_angle_deg"]

    def _classify(self, g: np.ndarray, m: dict) -> str | None:
        b = self._base
        if b is None:
            return None
        if m["lap"] < self.c["covered_lap_ratio"] * b["lap"] and (
                m["std"] < self.c["covered_std_ratio"] * b["std"] or m["mean"] < self.c["covered_dark_ratio"] * b["mean"]):
            return "covered"
        if m["rel"] < self.c["defocused_rel_ratio"] * b["rel"]:
            return "defocused"
        if self._moved(g):
            return "moved"
        return None

    # -- main entry -------------------------------------------------------------------------------------------
    def update(self, t: float, people=None, bags=None, frame_wh=None, now=None, frame=None) -> list[dict]:
        if frame is None:
            return []
        g = self._small(frame)
        m = self._measures(g)
        if self._base is None:                                  # first frame: learn the view
            self._base, self._ref, self._last_ref_t = dict(m), self._orb.detectAndCompute(g, None), t
            return []
        kind = self._classify(g, m)
        events: list[dict] = []
        if kind is None:
            if self._cand is not None:
                self._none_since = self._none_since if self._none_since is not None else t
                if t - self._none_since > self.c["candidate_gap_s"]:      # a brief normal frame must not reset the timer
                    self._cand, self._none_since = None, None
            a = self.c["baseline_alpha"]
            self._base = {k: (1 - a) * self._base[k] + a * m[k] for k in m}
            if t - self._last_ref_t >= self.c["ref_refresh_s"]:
                cand = self._orb.detectAndCompute(g, None)
                if len(cand[0]) >= MIN_FEATURES:
                    self._ref, self._last_ref_t = cand, t
            if self._event_id:
                self._ok_since = self._ok_since if self._ok_since is not None else t
                if t - self._ok_since >= self.c["recover_s"]:
                    events.append(self._cleared(t, "view is back to normal"))
            return events
        self._ok_since = self._none_since = None
        if self._cand is None or self._cand[0] != kind:
            self._cand = (kind, t)
        if self._event_id is None and t - self._cand[1] >= self.c["confirm_s"]:
            events.append(self._event(kind, t, m))
        return events

    def _event(self, kind: str, t: float, m: dict) -> dict:
        self._n += 1
        self._event_id, self._kind = f"evt-{self.camera_id}-tamper-{self._n:06d}", kind
        dur = t - self._cand[1]
        return {"event_id": self._event_id, "type": "camera_tamper", "camera_id": self.camera_id, "zone": self.camera_id,
                "zone_type": "camera", "ts_start": round(t - dur, 3), "ts_alert": round(t, 3), "duration_s": round(dur, 2),
                "confidence": 0.9 if kind == "covered" else 0.8, "track_id": 0, "bbox": None, "kind": kind}

    def _cleared(self, t: float, why: str) -> dict:
        eid, self._event_id, self._ok_since, self._cand = self._event_id, None, None, None
        return {"event_id": f"{eid}-cleared", "type": "cleared", "clears": eid, "camera_id": self.camera_id,
                "zone": self.camera_id, "ts_alert": round(t, 3), "reason": why, "track_id": 0}
