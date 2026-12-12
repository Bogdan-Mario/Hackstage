"""Pose backend (RTMPose + YOLOX person detector via rtmlib, Apache-2.0 models) and a per-camera IoU tracker.

Output is body keypoints (COCO-17) and boxes only: no identity, no face model. Tracks live inside one camera and are
dropped after `lost_track_s`; nothing is matched across cameras.
"""
from __future__ import annotations

import os
import threading

import numpy as np

from app import accel
from app.analytics.fall import Obs


def iou(a, b) -> float:
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw, ih = min(ax2, bx2) - max(a[0], b[0]), min(ay2, by2) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    return inter / (a[2] * a[3] + b[2] * b[3] - inter)


class IouTracker:
    """Greedy IoU association with a short memory, so a person keeps an id while briefly hidden."""

    def __init__(self, min_iou: float = 0.3, max_age_s: float = 2.0):
        self.min_iou, self.max_age = min_iou, max_age_s
        self._tracks: dict[int, tuple[tuple, float]] = {}   # id -> (last bbox, last seen t)
        self._next = 1

    def assign(self, t: float, boxes: list[tuple]) -> list[int]:
        self._tracks = {i: v for i, v in self._tracks.items() if t - v[1] <= self.max_age}
        pairs = sorted(((iou(b, tb), i, j) for j, b in enumerate(boxes) for i, (tb, _) in self._tracks.items()),
                       reverse=True)
        ids: list[int | None] = [None] * len(boxes)
        taken: set[int] = set()
        for score, i, j in pairs:
            if score < self.min_iou:
                break
            if ids[j] is None and i not in taken:
                ids[j] = i; taken.add(i)
        for j, b in enumerate(boxes):
            if ids[j] is None:
                ids[j] = self._next; self._next += 1
            self._tracks[ids[j]] = (b, t)
        return ids  # type: ignore[return-value]


class PoseBackend:
    """Detect people and their keypoints in a frame. Models download on first use (see docs/LICENCES.md)."""

    def __init__(self, mode: str = "lightweight", device: str | None = None, min_person_score: float = 0.3):
        from rtmlib import Body
        # rtmlib downloads the models and does the pre/post-processing; its sessions are then replaced by ones on the
        # device app/accel.py picks for each part (the person detector and the keypoint model like different devices).
        self._body = Body(mode=mode, backend="onnxruntime", device="cpu")
        if device and device != "cpu":   # explicit request (scripts): same meaning as HS_DEVICE_POSE(_DET)
            os.environ["HS_DEVICE_POSE"] = os.environ["HS_DEVICE_POSE_DET"] = device
        if device != "cpu":
            for tool, role in ((self._body.det_model, "pose_det"), (self._body.pose_model, "pose")):
                tool.session = accel.make_session(tool.onnx_model, role)
        else:
            accel.note("pose_det", "cpu"); accel.note("pose", "cpu")
        self.min_person_score = min_person_score
        self._lock = threading.Lock()   # the fall and density watchers share one model

    def detect(self, frame, t: float, tracker: IouTracker) -> list[Obs]:
        with self._lock:
            kps, scores = self._body(frame)
        boxes, kept = [], []
        for k, s in zip(kps, scores):
            ok = s > 0.2
            if ok.sum() < 5 or float(np.mean(s[ok])) < self.min_person_score:
                continue
            xy = k[ok]
            x0, y0 = xy.min(axis=0); x1, y1 = xy.max(axis=0)
            boxes.append((float(x0), float(y0), float(max(x1 - x0, 1)), float(max(y1 - y0, 1))))
            kept.append(np.concatenate([k, s[:, None]], axis=1))
        return [Obs(i, t, b, kp) for i, b, kp in zip(tracker.assign(t, boxes), boxes, kept)]
